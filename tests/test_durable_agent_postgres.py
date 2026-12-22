import asyncio

import pytest

from business_graph import ActionUnavailable, Actor
from business_graph.agent_tools import ExecutionTools
from examples.agent_executions import AGENT, AMOUNT, QUOTE
from test_postgres_store import isolated_dsn, run_db


async def counts(store):
    async with store.transaction() as connection:
        result = await connection.execute("""
            SELECT (SELECT count(*) FROM bagentgraph_execution),
                   (SELECT count(*) FROM bagentgraph_event),
                   (SELECT count(*) FROM bagentgraph_demo_owner)
            """)
        return await result.fetchone()


def test_postgres_demo_restarts_and_checks_owner_on_catalog_and_resolution():
    async def run():
        from business_graph.postgres import PostgresExecutionStore
        from examples.durable_agent_postgres import DurableDemoAccess, migrate_owners

        async with isolated_dsn() as dsn:
            async with PostgresExecutionStore(dsn) as first:
                await first.migrate()
                await migrate_owners(first)
                initial = ExecutionTools(DurableDemoAccess(first), AGENT)
                started = await initial.start(QUOTE)
                execution_id = started["sessionId"]
                await initial.provide_data(execution_id, {AMOUNT: 120}, expected_revision=0)

            async with PostgresExecutionStore(dsn) as second:
                access = DurableDemoAccess(second)
                restored = ExecutionTools(access, AGENT)
                assert (await restored.list_targets())["executions"] == [{"id": execution_id, "graphId": QUOTE}]
                assert (await restored.discover(execution_id))["revision"] == 1
                assert (
                    await restored.provide_data(execution_id, {AMOUNT: 125}, expected_revision=1)
                )["revision"] == 2

                stranger = Actor("different-owner", write_fields={AMOUNT})
                access.principals[stranger.id] = "account-b"
                access.grants[stranger.id] = {QUOTE}
                forbidden = ExecutionTools(access, stranger)
                assert (await forbidden.list_targets())["executions"] == []
                with pytest.raises(ActionUnavailable):
                    await forbidden.discover(execution_id)
                with pytest.raises(ActionUnavailable):
                    await forbidden.provide_data(execution_id, {AMOUNT: 5}, expected_revision=2)

    run_db(run())


def test_postgres_demo_owner_failure_rolls_back_state_and_initial_events():
    async def run():
        from psycopg.errors import RaiseException
        from business_graph.postgres import PostgresExecutionStore
        from examples.durable_agent_postgres import DurableDemoAccess, migrate_owners

        async with isolated_dsn() as dsn, PostgresExecutionStore(dsn) as writer, PostgresExecutionStore(dsn) as reader:
            await writer.migrate()
            await migrate_owners(writer)
            async with writer.transaction() as connection:
                await connection.execute("""
                    CREATE FUNCTION reject_owner() RETURNS trigger LANGUAGE plpgsql AS $$
                    BEGIN
                        IF NOT EXISTS (
                            SELECT 1 FROM bagentgraph_execution WHERE id = NEW.execution_id
                        ) OR NOT EXISTS (
                            SELECT 1 FROM bagentgraph_event WHERE execution_id = NEW.execution_id
                        ) THEN
                            RAISE EXCEPTION 'test did not stage state and events';
                        END IF;
                        RAISE EXCEPTION 'injected owner failure after state and events';
                    END;
                    $$;
                    CREATE TRIGGER reject_owner BEFORE INSERT ON bagentgraph_demo_owner
                    FOR EACH ROW EXECUTE FUNCTION reject_owner();
                    """, prepare=False)
            with pytest.raises(RaiseException, match="injected owner failure after state and events"):
                await ExecutionTools(DurableDemoAccess(writer), AGENT).start(QUOTE)
            assert await counts(reader) == (0, 0, 0)

    run_db(run())


def test_postgres_demo_creation_is_invisible_to_another_pool_until_commit(monkeypatch):
    async def run():
        from business_graph.postgres import PostgresExecutionStore
        from examples.durable_agent_postgres import DurableDemoAccess, migrate_owners

        async with isolated_dsn() as dsn, PostgresExecutionStore(dsn) as writer, PostgresExecutionStore(dsn) as reader:
            await writer.migrate()
            await migrate_owners(writer)
            ready = asyncio.Event()
            release = asyncio.Event()
            create_with = writer.create_with

            async def delay_commit(record, events, *, on_created=None):
                async def pause(connection):
                    await on_created(connection)
                    ready.set()
                    await release.wait()

                await create_with(record, events, on_created=pause)

            monkeypatch.setattr(writer, "create_with", delay_commit)
            task = asyncio.create_task(ExecutionTools(DurableDemoAccess(writer), AGENT).start(QUOTE))
            try:
                await asyncio.wait_for(ready.wait(), timeout=5)
                assert await counts(reader) == (0, 0, 0)
            finally:
                release.set()
                await asyncio.wait_for(task, timeout=5)
            executions, events, owners = await counts(reader)
            assert executions == owners == 1
            assert events > 0

    run_db(run())
