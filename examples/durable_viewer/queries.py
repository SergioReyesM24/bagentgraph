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
