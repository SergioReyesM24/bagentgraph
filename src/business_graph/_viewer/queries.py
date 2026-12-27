"""Bounded PostgreSQL reads for the viewer."""

from datetime import datetime

from psycopg import sql
from psycopg.types.json import Jsonb

from business_graph.persistence import ExecutionRecord, GraphRef
from business_graph.postgres import PostgresExecutionStore

from .policy import ViewerScope


def _graph_filter(graphs: tuple[GraphRef, ...] | None) -> tuple[sql.SQL, tuple]:
    if graphs is None:
        return sql.SQL("true"), ()
    return (
        sql.SQL("(e.graph_key, e.graph_version) IN (SELECT * FROM unnest(%s::text[], %s::text[]))"),
        ([ref.key for ref in graphs], [ref.version for ref in graphs]),
    )


def _execution_filter(scope: ViewerScope) -> tuple[sql.Composable, tuple]:
    graphs, parameters = _graph_filter(scope.graphs)
    graphs = sql.SQL("({}) AND (e.snapshot->>'kind') IS DISTINCT FROM 'composition'").format(graphs)
    if scope.ownership is None:
        return graphs, parameters
    predicate = sql.SQL("""{} AND EXISTS (
        SELECT 1 FROM {} o WHERE o.execution_id = e.id AND o.owner_id = %s
    )""").format(graphs, sql.Identifier(scope.ownership.relation))
    return predicate, (*parameters, scope.ownership.owner)


async def list_graphs(store: PostgresExecutionStore, scope: ViewerScope) -> list[tuple]:
    predicate, parameters = _graph_filter(scope.graphs)
    async with store.transaction() as connection:
        rows = await connection.execute(sql.SQL("""
            SELECT graph_key, graph_version, projection FROM bagentgraph_visual_graph e
            WHERE {} ORDER BY graph_key, graph_version
            """).format(predicate), parameters)
        return await rows.fetchall()


async def read_execution(
    store: PostgresExecutionStore, scope: ViewerScope, execution_id: str,
) -> ExecutionRecord | None:
    predicate, parameters = _execution_filter(scope)
    async with store.transaction() as connection:
        result = await connection.execute(sql.SQL("""
            SELECT revision, graph_key, graph_version, snapshot, format_version
            FROM bagentgraph_execution e WHERE e.id = %s AND {}
            """).format(predicate), (execution_id, *parameters))
        row = await result.fetchone()
    if row is None:
        return None
    revision, key, version, snapshot, format_version = row
    return ExecutionRecord(execution_id, revision, GraphRef(key, version), snapshot, format_version)


async def list_executions(
    store: PostgresExecutionStore, scope: ViewerScope, *,
    graph: str | None, version: str | None, status: str | None,
    since: datetime | None, until: datetime | None,
    after: tuple[datetime, str] | None, limit: int,
) -> list[tuple]:
    predicate, parameters = _execution_filter(scope)
    async with store.transaction() as connection:
        rows = await connection.execute(sql.SQL("""
            SELECT e.id, e.graph_key, e.graph_version, e.revision,
                   e.snapshot->>'status', latest.happened_at
              FROM bagentgraph_execution e
              JOIN LATERAL (
                  SELECT (event.payload->>'timestamp')::timestamptz AS happened_at
                    FROM bagentgraph_event event
                   WHERE event.execution_id = e.id AND event.revision <= e.revision
                   ORDER BY event.revision DESC, event.position DESC LIMIT 1
              ) latest ON true
             WHERE {}
               AND (%s::text IS NULL OR e.graph_key = %s)
               AND (%s::text IS NULL OR e.graph_version = %s)
               AND (%s::text IS NULL OR e.snapshot->>'status' = %s)
               AND (%s::timestamptz IS NULL OR latest.happened_at >= %s)
               AND (%s::timestamptz IS NULL OR latest.happened_at <= %s)
               AND (%s::timestamptz IS NULL OR (latest.happened_at, e.id) < (%s, %s))
             ORDER BY latest.happened_at DESC, e.id DESC LIMIT %s
            """).format(predicate), (
                *parameters,
                graph, graph, version, version, status, status,
                since, since, until, until, after[0] if after else None,
                *(after or (None, None)), limit,
            ))
        return await rows.fetchall()


async def trace_ceiling(store: PostgresExecutionStore, execution_id: str) -> int:
    async with store.transaction() as connection:
        rows = await connection.execute("""
            SELECT COALESCE(max(sequence), 0) FROM bagentgraph_tool_activity WHERE execution_id = %s
            """, (execution_id,))
        return (await rows.fetchone())[0]


async def committed_activity(
    store: PostgresExecutionStore, execution_id: str, *, revision: int,
    fields: list[dict], after: tuple | None, limit: int,
) -> list[tuple]:
    async with store.transaction() as connection:
        rows = await connection.execute("""
            SELECT (payload->>'timestamp')::timestamptz, revision, position, payload
              FROM bagentgraph_event
             WHERE execution_id = %s AND revision <= %s
               AND (payload->'field' IS NULL OR payload->'field' = 'null'::jsonb OR EXISTS (
                   SELECT 1 FROM jsonb_array_elements(%s::jsonb) permitted
                    WHERE permitted = payload->'field'
               ))
               AND (%s::timestamptz IS NULL OR
                   ((payload->>'timestamp')::timestamptz, 0, revision, position) < (%s, %s, %s, %s))
             ORDER BY (payload->>'timestamp')::timestamptz DESC, revision DESC, position DESC
             LIMIT %s
            """, (
                execution_id, revision, Jsonb(fields), after[0] if after else None,
                *(after or (None, None, None, None)), limit,
            ))
        return await rows.fetchall()


async def attempted_activity(
    store: PostgresExecutionStore, execution_id: str, *, revision: int, ceiling: int,
    fields: list[dict], after: tuple | None, limit: int,
) -> list[tuple]:
    async with store.transaction() as connection:
        rows = await connection.execute("""
            SELECT activity.happened_at, activity.sequence, activity.payload, confirmed.revision
              FROM bagentgraph_tool_activity activity
              LEFT JOIN LATERAL (
                  SELECT min(event.revision) AS revision FROM bagentgraph_event event
                   WHERE event.execution_id = activity.execution_id AND event.revision <= %s
                     AND event.payload->>'operationId' = activity.operation_id
                     AND (event.payload->'field' IS NULL OR event.payload->'field' = 'null'::jsonb OR EXISTS (
                         SELECT 1 FROM jsonb_array_elements(%s::jsonb) permitted
                          WHERE permitted = event.payload->'field'
                     ))
              ) confirmed ON true
             WHERE activity.execution_id = %s AND activity.sequence <= %s
               AND (%s::timestamptz IS NULL OR
                   (activity.happened_at, 1, activity.sequence, 0) < (%s, %s, %s, %s))
             ORDER BY activity.happened_at DESC, activity.sequence DESC LIMIT %s
            """, (
                revision, Jsonb(fields), execution_id, ceiling, after[0] if after else None,
                *(after or (None, None, None, None)), limit,
            ))
        return await rows.fetchall()
