import asyncio
import json
import os
from contextlib import asynccontextmanager
from pathlib import Path
import subprocess
import sys
from uuid import uuid4

import pytest

from business_graph import Actor, Field, FieldRef, Graph, Node, NodeResult, Session
from business_graph.persistence import ExecutionRecord, GraphRef
from storage_contract import exercise_store


def run_db(scenario):
    # Psycopg needs a selector loop on Windows.
    return asyncio.run(scenario, loop_factory=asyncio.SelectorEventLoop)


@asynccontextmanager
async def isolated_dsn():
    dsn = os.getenv("BAGENTGRAPH_TEST_POSTGRES_DSN")
    if not dsn:
        message = "Set BAGENTGRAPH_TEST_POSTGRES_DSN to an isolated PostgreSQL test database"
        if os.getenv("BAGENTGRAPH_REQUIRE_POSTGRES") == "1":
            pytest.fail(message)
        pytest.skip(message)
    from psycopg import AsyncConnection, sql
    from psycopg.conninfo import make_conninfo

    schema = f"bagentgraph_test_{uuid4().hex}"
    async with await AsyncConnection.connect(dsn, autocommit=True) as administration:
        await administration.execute(sql.SQL("CREATE SCHEMA {}").format(sql.Identifier(schema)))
        try:
            yield make_conninfo(dsn, options=f"-c search_path={schema}")
        finally:
            await administration.execute(sql.SQL("DROP SCHEMA {} CASCADE").format(sql.Identifier(schema)))


def test_postgres_reopens_execution():
    async def run():
        from business_graph.postgres import PostgresExecutionStore

        calls = []

        async def handler(_):
            calls.append("one")
            return NodeResult()

        ref = GraphRef("demo", "1")
        registry = {ref: Graph(initial="wait", nodes=(Node("wait", handler, action="confirm"),))}
        actor = Actor("test", {"confirm"})
        async with isolated_dsn() as dsn:
            async with PostgresExecutionStore(dsn) as first:
                await first.migrate()
                session = await Session.start_durable(ref, registry=registry, actor=actor, store=first)
                initial = await session.observe(actor=actor)
                history = await session.events()
            async with PostgresExecutionStore(dsn) as second:
                reopened = await Session.reopen(session.id, registry=registry, store=second)
                assert reopened.graph_ref == ref
                assert await reopened.observe(actor=actor) == initial
                assert await reopened.events() == history
                assert calls == []
                await reopened.perform_action(action="confirm", actor=actor, expected_revision=0)
                assert calls == ["one"]

    run_db(run())


def test_postgres_runs_storage_conformance_and_rolls_back_partial_event_batch():
    async def run():
        from psycopg.errors import RaiseException
        from business_graph.postgres import PostgresExecutionStore

        async with isolated_dsn() as dsn, PostgresExecutionStore(dsn) as writer, PostgresExecutionStore(dsn) as reader:
            await writer.migrate()

            async def fail(record, expected_revision, events):
                async with writer.transaction() as connection:
                    await connection.execute("""
                        CREATE FUNCTION reject_test_event() RETURNS trigger LANGUAGE plpgsql AS $$
                        BEGIN
                            IF NEW.position = 1 THEN
                                IF NOT EXISTS (
                                    SELECT 1 FROM bagentgraph_execution
                                    WHERE id = NEW.execution_id AND revision = NEW.revision
                                ) OR NOT EXISTS (
                                    SELECT 1 FROM bagentgraph_event WHERE execution_id = NEW.execution_id
                                    AND revision = NEW.revision AND position = 0
                                ) THEN
                                    RAISE EXCEPTION 'test did not stage state and first event';
                                END IF;
                                RAISE EXCEPTION 'injected failure after state and event';
                            END IF;
                            RETURN NEW;
                        END;
                        $$;
                        CREATE TRIGGER reject_test_event BEFORE INSERT ON bagentgraph_event
                        FOR EACH ROW EXECUTE FUNCTION reject_test_event();
                        """, prepare=False)
                with pytest.raises(RaiseException, match="injected failure after state and event"):
                    await writer.commit(record, expected_revision, (*events, {**events[0], "position": 1}))

            await exercise_store(writer, reader, fail)

    run_db(run())


def test_postgres_two_processes_compete_from_the_same_revision():
    async def run():
        from business_graph.postgres import PostgresExecutionStore

        async with isolated_dsn() as dsn, PostgresExecutionStore(dsn) as reader:
            await reader.migrate()
            await reader.create(ExecutionRecord("race", 0, GraphRef("race", "1"), {"value": 0}), ())
            processes = []
            try:
                for contender in ("first", "second"):
                    processes.append(subprocess.Popen(
                        [sys.executable, str(Path(__file__).with_name("postgres_worker.py")), contender],
                        env={**os.environ, "BAGENTGRAPH_TEST_POSTGRES_DSN": dsn},
                        stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                    ))
                ready = await asyncio.wait_for(asyncio.gather(
                    *(asyncio.to_thread(process.stdout.readline) for process in processes),
                ), timeout=20)
                assert [line.strip() for line in ready] == [b"ready", b"ready"]
                outcomes = await asyncio.wait_for(asyncio.gather(
                    *(asyncio.to_thread(process.communicate, b"go\n", timeout=15) for process in processes),
                ), timeout=20)
                assert all(process.returncode == 0 for process in processes)
                results = [json.loads(stdout) for stdout, _ in outcomes]
                assert results.count({"status": "conflict", "expected": 0, "actual": 1}) == 1
                winner, = [result["worker"] for result in results if result["status"] == "committed"]
                assert (await reader.read("race")).snapshot == {"value": winner}
                history = await reader.read_events("race", after=None, through=1, limit=2)
                assert [(event["revision"], event["actor"]) for event in history] == [(1, winner)]
            finally:
                for process in processes:
                    if process.poll() is None:
                        process.kill()
                    await asyncio.to_thread(process.wait, 5)
                    for stream in (process.stdin, process.stdout, process.stderr):
                        stream.close()

    run_db(run())


def test_postgres_pending_node_releases_the_only_connection():
    async def run():
        from business_graph.postgres import PostgresExecutionStore

        field = FieldRef("input", "demo", "request")
        started = asyncio.Event()
        release = asyncio.Event()

        async def handler(_):
            started.set()
            await release.wait()
            return NodeResult()

        ref = GraphRef("pending", "1")
        graph = Graph(
            initial="wait", fields=(Field(field.key, int),), input_fields=(field,),
            nodes=(Node("wait", handler, (field,)),),
        )
        actor = Actor("writer", write_fields={field})
        async with isolated_dsn() as dsn, PostgresExecutionStore(dsn, max_size=1) as store:
            await store.migrate()
            session = await Session.start_durable(ref, registry={ref: graph}, actor=actor, store=store)
            task = asyncio.create_task(
                session.provide_data(values={field: 2}, actor=actor, expected_revision=0),
            )
            try:
                await asyncio.wait_for(started.wait(), timeout=5)
                current = await asyncio.wait_for(store.read(session.id), timeout=5)
                assert current.revision == 0
                assert not task.done()
            finally:
                release.set()
                await asyncio.wait_for(task, timeout=5)
            assert (await store.read(session.id)).revision == 1

    run_db(run())
