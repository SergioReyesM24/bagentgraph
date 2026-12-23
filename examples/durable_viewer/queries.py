"""Bounded PostgreSQL reads for the application-owned viewer."""

from datetime import datetime

from psycopg.types.json import Jsonb

from business_graph.postgres import PostgresExecutionStore


async def permits_execution(
    store: PostgresExecutionStore, execution_id: str, *, owner: str, graphs: frozenset[str],
) -> bool:
    async with store.transaction() as connection:
        rows = await connection.execute("""
            SELECT 1 FROM bagentgraph_demo_owner owner
            JOIN bagentgraph_execution execution ON execution.id = owner.execution_id
             WHERE owner.execution_id = %s AND owner.owner_id = %s
               AND (execution.graph_key || '@' || execution.graph_version) = ANY(%s)
            """, (execution_id, owner, sorted(graphs)))
        return await rows.fetchone() is not None


async def list_executions(
    store: PostgresExecutionStore, *, owner: str, graphs: frozenset[str],
    graph: str | None, version: str | None, status: str | None,
    since: datetime | None, until: datetime | None,
    after: tuple[datetime, str] | None, limit: int,
) -> list[tuple]:
    async with store.transaction() as connection:
        rows = await connection.execute("""
            SELECT e.id, e.graph_key, e.graph_version, e.revision,
                   e.snapshot->>'status', latest.happened_at
              FROM bagentgraph_demo_owner o
              JOIN bagentgraph_execution e ON e.id = o.execution_id
              JOIN LATERAL (
                  SELECT (event.payload->>'timestamp')::timestamptz AS happened_at
                    FROM bagentgraph_event event
                   WHERE event.execution_id = e.id AND event.revision <= e.revision
                   ORDER BY event.revision DESC, event.position DESC LIMIT 1
              ) latest ON true
             WHERE o.owner_id = %s AND (e.graph_key || '@' || e.graph_version) = ANY(%s)
               AND (%s::text IS NULL OR e.graph_key = %s)
               AND (%s::text IS NULL OR e.graph_version = %s)
               AND (%s::text IS NULL OR e.snapshot->>'status' = %s)
               AND (%s::timestamptz IS NULL OR latest.happened_at >= %s)
               AND (%s::timestamptz IS NULL OR latest.happened_at <= %s)
               AND (%s::timestamptz IS NULL OR (latest.happened_at, e.id) < (%s, %s))
             ORDER BY latest.happened_at DESC, e.id DESC LIMIT %s
            """, (
                owner, sorted(graphs), graph, graph, version, version, status, status,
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
