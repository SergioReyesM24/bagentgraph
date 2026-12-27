"""Optional PostgreSQL execution store. Install bagentgraph[postgres] to use it."""

from __future__ import annotations

from collections.abc import AsyncIterator, Awaitable, Callable, Mapping
from contextlib import asynccontextmanager
from importlib.resources import files

from psycopg import AsyncConnection
from psycopg.types.json import Jsonb
from psycopg_pool import AsyncConnectionPool

from ._telemetry import traced
from .graph import Graph
from .inspection import describe_graph
from .persistence import EventCursor, EventRecord, ExecutionRecord, GraphRef
from .session import RevisionConflict


type CreationHook = Callable[[AsyncConnection], Awaitable[None]]


class PostgresExecutionStore:
    """Share one bounded asynchronous pool per process."""

    def __init__(self, dsn: str, *, max_size: int = 4, timeout: float = 10) -> None:
        self._pool = AsyncConnectionPool(
            dsn, min_size=1, max_size=max_size, timeout=timeout, open=False,
        )
        self._timeout = timeout

    async def __aenter__(self) -> PostgresExecutionStore:
        await self._pool.open(wait=True, timeout=self._timeout)
        return self

    async def __aexit__(self, exc_type, exc_value, traceback) -> None:
        await self._pool.close()

    @asynccontextmanager
    async def transaction(self) -> AsyncIterator[AsyncConnection]:
        """Run application-local SQL in a short transaction using this pool."""
        async with self._pool.connection() as connection, connection.transaction():
            yield connection

    async def migrate(self) -> None:
        """Apply the store schema explicitly, independently of opening the pool."""
        script = files("business_graph").joinpath("_postgres_schema.sql").read_text(encoding="utf-8")
        async with self.transaction() as connection:
            await connection.execute(script, prepare=False)

    async def publish_graph(self, ref: GraphRef, graph: Graph) -> None:
        """Publish the visual definition, raising ValueError on a version conflict."""
        projection = Jsonb(describe_graph(graph))
        async with self.transaction() as connection:
            await connection.execute("SET TRANSACTION ISOLATION LEVEL READ COMMITTED")
            await connection.execute(
                """
                INSERT INTO bagentgraph_visual_graph (graph_key, graph_version, projection)
                VALUES (%s, %s, %s) ON CONFLICT (graph_key, graph_version) DO NOTHING
                """,
                (ref.key, ref.version, projection),
            )
            # A new statement sees the winner after the unique-index check has waited.
            result = await connection.execute(
                """
                SELECT projection = %s FROM bagentgraph_visual_graph
                WHERE graph_key = %s AND graph_version = %s
                """,
                (projection, ref.key, ref.version),
            )
            if await result.fetchone() != (True,):
                raise ValueError(f"Visual definition already differs for {ref.key}@{ref.version}")

    async def publish_graphs(self, registry: Mapping[GraphRef, Graph]) -> None:
        """Backfill known definitions. Each successfully published version is retry-safe."""
        for ref, graph in registry.items():
            await self.publish_graph(ref, graph)

    async def read_graph(self, ref: GraphRef) -> dict | None:
        """Read the exact visual definition, including field identities for filtering."""
        async with self.transaction() as connection:
            result = await connection.execute(
                """
                SELECT projection FROM bagentgraph_visual_graph
                WHERE graph_key = %s AND graph_version = %s
                """,
                (ref.key, ref.version),
            )
            row = await result.fetchone()
        return row[0] if row else None

    async def create(self, record: ExecutionRecord, events: tuple[EventRecord, ...]) -> None:
        await self.create_with(record, events)

    @traced("bagentgraph.postgres.create")
    async def create_with(
        self, record: ExecutionRecord, events: tuple[EventRecord, ...], *,
        on_created: CreationHook | None = None,
    ) -> None:
        """Insert initial state, events and optional application SQL atomically."""
        if record.revision != 0:
            raise ValueError("A new execution must start at revision zero")
        async with self.transaction() as connection:
            result = await connection.execute(
                """
                INSERT INTO bagentgraph_execution
                    (id, revision, graph_key, graph_version, format_version, snapshot)
                VALUES (%s, %s, %s, %s, %s, %s)
                ON CONFLICT (id) DO NOTHING RETURNING id
                """,
                (record.id, record.revision, record.graph.key, record.graph.version,
                 record.format_version, Jsonb(record.snapshot)),
            )
            if await result.fetchone() is None:
                raise ValueError("Duplicate execution")
            await _append_events(connection, record.id, record.revision, events)
            if on_created is not None:
                await on_created(connection)

    @traced("bagentgraph.postgres.read")
    async def read(self, execution_id: str) -> ExecutionRecord:
        async with self.transaction() as connection:
            result = await connection.execute(
                """
                SELECT revision, graph_key, graph_version, format_version, snapshot
                  FROM bagentgraph_execution WHERE id = %s
                """,
                (execution_id,),
            )
            row = await result.fetchone()
        if row is None:
            raise KeyError(execution_id)
        revision, key, version, format_version, snapshot = row
        return ExecutionRecord(execution_id, revision, GraphRef(key, version), snapshot, format_version)

    @traced("bagentgraph.postgres.commit")
    async def commit(
        self, record: ExecutionRecord, expected_revision: int, events: tuple[EventRecord, ...],
    ) -> None:
        if record.revision != expected_revision + 1:
            raise ValueError("A commit must advance exactly one revision")
        async with self.transaction() as connection:
            result = await connection.execute(
                """
                UPDATE bagentgraph_execution
                   SET revision = %s, snapshot = %s
                 WHERE id = %s AND revision = %s AND graph_key = %s
                   AND graph_version = %s AND format_version = %s
                RETURNING revision
                """,
                (record.revision, Jsonb(record.snapshot), record.id, expected_revision,
                 record.graph.key, record.graph.version, record.format_version),
            )
            if await result.fetchone() is None:
                current = await connection.execute(
                    "SELECT revision FROM bagentgraph_execution WHERE id = %s", (record.id,),
                )
                row = await current.fetchone()
                if row is None:
                    raise KeyError(record.id)
                if row[0] == expected_revision:
                    raise ValueError("Cannot change an execution's graph or format version")
                raise RevisionConflict(expected_revision, row[0])
            await _append_events(connection, record.id, record.revision, events)

    @traced("bagentgraph.postgres.read_events")
    async def read_events(
        self, execution_id: str, *, after: EventCursor | None, through: int, limit: int,
    ) -> tuple[EventRecord, ...]:
        revision, position = (-1, -1) if after is None else after
        async with self.transaction() as connection:
            result = await connection.execute(
                """
                SELECT payload FROM bagentgraph_event
                 WHERE execution_id = %s AND (revision, position) > (%s, %s)
                   AND revision <= %s
                 ORDER BY revision, position LIMIT %s
                """,
                (execution_id, revision, position, through, limit),
            )
            return tuple(row[0] for row in await result.fetchall())


async def _append_events(
    connection: AsyncConnection, execution_id: str, revision: int, events: tuple[EventRecord, ...],
) -> None:
    rows = []
    for position, event in enumerate(events):
        if event.get("revision") != revision or event.get("position") != position:
            raise ValueError("Events must belong to the written revision and be ordered")
        rows.append((execution_id, revision, position, Jsonb(event)))
    if rows:
        async with connection.cursor() as cursor:
            await cursor.executemany(
                "INSERT INTO bagentgraph_event (execution_id, revision, position, payload) VALUES (%s, %s, %s, %s)",
                rows,
            )
