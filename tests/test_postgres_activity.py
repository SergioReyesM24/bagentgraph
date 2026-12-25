import asyncio
from datetime import UTC, datetime

from business_graph.agent_tools import ExecutionTools, ToolActivity
from examples.agent_executions import AGENT, AMOUNT, QUOTE
from test_postgres_store import isolated_dsn, run_db


async def activity_rows(store, execution_id, *, through=None):
    async with store.transaction() as connection:
        rows = await connection.execute("""
            SELECT sequence, payload FROM bagentgraph_tool_activity
             WHERE execution_id = %s AND (%s::bigint IS NULL OR sequence <= %s)
             ORDER BY sequence
            """, (execution_id, through, through))
        return await rows.fetchall()


def test_postgres_observers_share_stable_trace_sequences_and_legacy_events():
    async def run():
        from business_graph.postgres import PostgresExecutionStore
        from examples.durable_agent_postgres import DurableDemoAccess, migrate_owners
        from examples.durable_viewer.traces import PostgresActivitySink, migrate_traces

        async with isolated_dsn() as dsn, PostgresExecutionStore(dsn) as first, PostgresExecutionStore(dsn) as second:
            await first.migrate()
            await migrate_owners(first)
            original = DurableDemoAccess(first)
            opened = await ExecutionTools(original, AGENT).start(QUOTE)
            execution_id = opened["sessionId"]
            original_session = (await original.resolve(execution_id, actor=AGENT)).session
            before = await original_session.events()
            await migrate_traces(first)
            await migrate_traces(first)
            assert await original_session.events() == before

            async with PostgresActivitySink(first) as writer, PostgresActivitySink(second) as observer:
                tools = ExecutionTools(original, AGENT, activity_sink=writer)
                other = ExecutionTools(DurableDemoAccess(second), AGENT, activity_sink=observer)
                await asyncio.gather(
                    tools.provide_data(execution_id, {AMOUNT: 120}, expected_revision=0),
                    other.discover(execution_id),
                )
            previous = await activity_rows(second, execution_id)
            assert [sequence for sequence, _ in previous] == [1, 2]
            async with first.transaction() as connection:
                await connection.execute("""
                    ALTER TABLE bagentgraph_tool_activity DROP CONSTRAINT bagentgraph_tool_activity_execution_id_fkey,
                    ADD FOREIGN KEY (execution_id) REFERENCES bagentgraph_demo_owner (execution_id) ON DELETE CASCADE
                    """)
            await migrate_traces(first)
            assert await activity_rows(second, execution_id) == previous
            async with first.transaction() as connection:
                row = await connection.execute("""
                    SELECT confrelid = 'bagentgraph_execution'::regclass FROM pg_constraint
                    WHERE conrelid = 'bagentgraph_tool_activity'::regclass
                      AND conname = 'bagentgraph_tool_activity_execution_id_fkey'
                    """)
                assert await row.fetchone() == (True,)
            committed = next(trace for _, trace in previous if trace["outcome"] == "committed")
            assert committed["fields"] == [{"key": AMOUNT.key, "scope": AMOUNT.scope, "entity": AMOUNT.entity}]
            assert set(committed) == {
                "operation_id", "execution_id", "actor", "tool", "outcome", "timestamp",
                "duration_ms", "fields", "expected_revision", "published_revision", "actual_revision",
            }
            assert committed["published_revision"] == 1
            history = (await original_session.events())["events"]
            assert all(event.get("operationId") == committed["operation_id"]
                       for event in history if event["revision"] == 1)

            mark = previous[-1][0]
            async with PostgresActivitySink(first) as writer:
                await ExecutionTools(original, AGENT, activity_sink=writer).discover(execution_id)
            assert await activity_rows(second, execution_id, through=mark) == previous
            assert [sequence for sequence, _ in await activity_rows(second, execution_id)] == [1, 2, 3]

    run_db(run())


def test_saturated_or_unavailable_postgres_trace_receiver_preserves_operation():
    async def run():
        from business_graph.postgres import PostgresExecutionStore
        from examples.durable_agent_postgres import DurableDemoAccess, migrate_owners
        from examples.durable_viewer.traces import PostgresActivitySink, migrate_traces

        async with isolated_dsn() as dsn, PostgresExecutionStore(dsn) as store:
            await store.migrate()
            await migrate_owners(store)
            await migrate_traces(store)
            access = DurableDemoAccess(store)
            async with PostgresActivitySink(store, capacity=1) as sink:
                tools = ExecutionTools(access, AGENT, activity_sink=sink)
                execution_id = (await tools.start(QUOTE))["sessionId"]
                async with asyncio.timeout(2):
                    while not await activity_rows(store, execution_id):
                        await asyncio.sleep(.01)
                timestamp = datetime.now(UTC).isoformat()
                sink(ToolActivity("one", execution_id, AGENT.id, "discover", "read", timestamp, 0))
                sink(ToolActivity("dropped", execution_id, AGENT.id, "discover", "read", timestamp, 0))
                assert not sink.available
            stored = await activity_rows(store, execution_id)
            assert {trace["operation_id"] for _, trace in stored} >= {"one"}
            assert all(trace["operation_id"] != "dropped" for _, trace in stored)

            async with store.transaction() as connection:
                await connection.execute("DROP TABLE bagentgraph_tool_activity")
            async with PostgresActivitySink(store) as sink:
                tools = ExecutionTools(access, AGENT, activity_sink=sink)
                saved = await tools.provide_data(execution_id, {AMOUNT: 120}, expected_revision=0)
                assert saved["revision"] == 1
                async with asyncio.timeout(2):
                    while sink.available:
                        await asyncio.sleep(.01)
            assert (await ExecutionTools(access, AGENT).discover(execution_id))["revision"] == 1

    run_db(run())
