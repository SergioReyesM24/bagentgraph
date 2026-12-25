"""Optional PostgreSQL sink for durable execution tool activity."""

import asyncio

from psycopg.types.json import Jsonb

from .agent_tools import ToolActivity
from .fields import field_identity
from .postgres import PostgresExecutionStore


async def migrate_traces(store: PostgresExecutionStore) -> None:
    """Apply the optional trace schema after the durable store schema."""
    async with store.transaction() as connection:
        await connection.execute("""
            CREATE TABLE IF NOT EXISTS bagentgraph_tool_activity (
                execution_id text NOT NULL REFERENCES bagentgraph_execution (id) ON DELETE CASCADE,
                sequence bigint NOT NULL CHECK (sequence > 0),
                operation_id text NOT NULL,
                happened_at timestamptz NOT NULL,
                payload jsonb NOT NULL,
                PRIMARY KEY (execution_id, sequence),
                UNIQUE (execution_id, operation_id)
            );
            DO $$
            BEGIN
                IF EXISTS (
                    SELECT 1 FROM pg_constraint
                    WHERE conrelid = 'bagentgraph_tool_activity'::regclass
                      AND conname = 'bagentgraph_tool_activity_execution_id_fkey'
                      AND confrelid <> 'bagentgraph_execution'::regclass
                ) THEN
                    ALTER TABLE bagentgraph_tool_activity
                        DROP CONSTRAINT bagentgraph_tool_activity_execution_id_fkey,
                        ADD FOREIGN KEY (execution_id) REFERENCES bagentgraph_execution (id) ON DELETE CASCADE;
                END IF;
            END $$;
            CREATE INDEX IF NOT EXISTS bagentgraph_tool_activity_timeline
                ON bagentgraph_tool_activity (execution_id, happened_at DESC, sequence DESC);
            CREATE INDEX IF NOT EXISTS bagentgraph_event_operation
                ON bagentgraph_event (execution_id, (payload->>'operationId'), revision)
                WHERE payload ? 'operationId';
            """, prepare=False)


class PostgresActivitySink:
    """Offer metadata without waiting for PostgreSQL, bounded per process."""

    def __init__(
        self, store: PostgresExecutionStore, *, capacity: int = 128, timeout: float = 2,
    ) -> None:
        if capacity < 1 or timeout <= 0:
            raise ValueError("Activity capacity and timeout must be positive")
        self._store = store
        self._queue: asyncio.Queue[ToolActivity] = asyncio.Queue(maxsize=capacity)
        self._timeout = timeout
        self._worker: asyncio.Task | None = None
        self._accepting = False
        self._available = False

    @property
    def available(self) -> bool:
        return self._accepting and self._available

    async def __aenter__(self) -> "PostgresActivitySink":
        if self._worker is not None:
            raise RuntimeError("Activity receiver is already open")
        self._accepting = self._available = True
        self._worker = asyncio.create_task(self._consume())
        return self

    async def __aexit__(self, exc_type, exc_value, traceback) -> None:
        self._accepting = False
        try:
            await asyncio.wait_for(self._queue.join(), timeout=self._timeout)
        except TimeoutError:
            pass
        finally:
            worker = self._worker
            self._worker = None
            if worker is not None:
                worker.cancel()
                await asyncio.gather(worker, return_exceptions=True)
            # A bounded shutdown may discard undelivered observations.
            while not self._queue.empty():
                self._queue.get_nowait()
                self._queue.task_done()

    def __call__(self, activity: ToolActivity) -> None:
        if self._accepting:
            try:
                self._queue.put_nowait(activity)
            except asyncio.QueueFull:
                self._available = False

    async def _consume(self) -> None:
        while True:
            activity = await self._queue.get()
            try:
                async with asyncio.timeout(self._timeout):
                    await self._write(activity)
                self._available = True
            except Exception:
                self._available = False
            finally:
                self._queue.task_done()

    async def _write(self, activity: ToolActivity) -> None:
        payload = {
            "operation_id": activity.operation_id,
            "execution_id": activity.execution_id,
            "actor": activity.actor,
            "tool": activity.tool,
            "outcome": activity.outcome,
            "timestamp": activity.timestamp,
            "duration_ms": activity.duration_ms,
            "fields": [field_identity(ref) for ref in activity.fields],
            "expected_revision": activity.expected_revision,
            "published_revision": activity.published_revision,
            "actual_revision": activity.actual_revision,
        }
        async with self._store.transaction() as connection:
            # Serialize insertion for each execution so a reader's high-water mark cannot miss a late lower sequence.
            execution = await connection.execute("""
                SELECT 1 FROM bagentgraph_execution
                 WHERE id = %s
                 FOR NO KEY UPDATE
                """, (activity.execution_id,))
            if await execution.fetchone() is None:
                return
            await connection.execute("""
                INSERT INTO bagentgraph_tool_activity (execution_id, sequence, operation_id, happened_at, payload)
                SELECT %s, COALESCE(max(sequence), 0) + 1, %s, %s, %s
                  FROM bagentgraph_tool_activity WHERE execution_id = %s
                """, (activity.execution_id, activity.operation_id, activity.timestamp, Jsonb(payload),
                      activity.execution_id))
