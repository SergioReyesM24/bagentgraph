import asyncio
from dataclasses import replace

import pytest

from business_graph import (
    Actor, Field, FieldRef, Graph, MemorySessionStore, Node, NodeResult, RetryableNodeError,
    RevisionConflict, Session, Status, Transition, WaitReason,
)
from business_graph.persistence import GraphRef, GraphVersionUnavailable, InvalidExecutionRecord
from storage_contract import SerializedStore


V1 = GraphRef("quotation", "1")
V2 = GraphRef("quotation", "2")
ACTOR = Actor("person", {"confirm", "retry"})


def quote_graph(calls, version):
    async def quote(context):
        calls.append(("quote", version))
        return NodeResult({"price": context.inputs["amount"] * version})

    async def confirm(context):
        calls.append(("confirm", version))
        return NodeResult()

    return Graph(
        initial="quote",
        nodes=(Node("quote", quote, ("amount",)), Node("confirm", confirm, action="confirm")),
        transitions=(Transition("quote", "confirm"),),
    )


def test_reopen_waiting_execution():
    async def run():
        calls = []
        registry = {V1: quote_graph(calls, 1), V2: quote_graph(calls, 2)}
        writer = SerializedStore()
        reader = SerializedStore(writer.shared)
        session = await Session.start_durable(V1, registry=registry, actor=ACTOR, store=writer)
        entered = await session.provide_data(actor=ACTOR, expected_revision=0, values={"amount": 12})
        restored = await Session.reopen(session.id, registry=registry, store=reader)
        assert restored.graph_ref == V1
        assert await restored.observe(actor=ACTOR) == entered
        assert await restored.events() == await session.events()
        assert await restored.inspect() == await session.inspect()
        assert calls == [("quote", 1)]
        completed = await restored.perform_action(actor=ACTOR, action="confirm", expected_revision=1)
        assert completed.status is Status.COMPLETED
        assert completed.data["price"] == 12
        assert calls == [("quote", 1), ("confirm", 1)]
        assert await session.observe(actor=ACTOR) == completed

    asyncio.run(run())


def test_graph_projection_matches_memory_and_reads_events_only_for_legacy_snapshots():
    class CountingStore(SerializedStore):
        event_reads = 0

        async def read_events(self, *args, **kwargs):
            self.event_reads += 1
            return await super().read_events(*args, **kwargs)

    async def run():
        route = FieldRef("route", "quote", "test")

        async def noop(context):
            return NodeResult()

        graph = Graph(
            initial="route",
            nodes=(
                Node("route", noop, (route,), safe_to_recompute=True),
                Node("left", noop),
                Node("confirm", noop, action="confirm"),
                Node("right", noop, action="confirm"),
            ),
            transitions=(
                Transition("route", "left", lambda data: data[route] == "left", reads=(route,)),
                Transition("route", "right", lambda data: data[route] == "right", reads=(route,)),
                Transition("left", "confirm"),
            ),
            fields=(Field("route", str),),
            input_fields=(route,),
        )
        actor = Actor("person", {"confirm"}, read_fields={route}, write_fields={route})
        registry = {V1: graph}
        store = CountingStore()
        durable = await Session.start_durable(V1, actor=actor, registry=registry, store=store)
        memory = await Session.start(graph, actor=actor, store=MemorySessionStore())

        async def project(session):
            view, diagram = await session.observe_with_graph(actor=actor)
            inspection = await session.inspect()
            assert view.revision == diagram["revision"] == inspection["revision"]
            assert diagram["instances"] == inspection["instances"]
            return {node["id"]: node["state"] for node in diagram["instances"][0]["nodes"]}

        for session in (durable, memory):
            await session.provide_data(actor=actor, values={route: "left"}, expected_revision=0)
            await session.provide_data(actor=actor, values={route: "right"}, expected_revision=1)

        expected = await project(memory)
        assert expected["left"] == "INVALIDATED"
        assert await project(durable) == expected
        assert store.event_reads == 0

        record = await store.read(durable.id)
        legacy = dict(record.snapshot)
        del legacy["node_facts"]
        store.shared.records[durable.id] = replace(record, snapshot=legacy)
        reopened = await Session.reopen(durable.id, registry=registry, store=store)
        assert await project(reopened) == expected
        assert store.event_reads > 0

        await reopened.perform_action(actor=actor, action="confirm", expected_revision=2)
        assert "node_facts" in (await store.read(durable.id)).snapshot
        reads_after_commit = store.event_reads
        assert (await project(reopened))["left"] == "INVALIDATED"
        assert store.event_reads == reads_after_commit

    asyncio.run(run())


def test_reopen_rejects_unavailable_version_and_corrupt_state():
    async def run():
        calls = []
        registry = {V1: quote_graph(calls, 1)}
        store = SerializedStore()
        session = await Session.start_durable(V1, registry=registry, actor=ACTOR, store=store)
        original = await store.read(session.id)
        with pytest.raises(GraphVersionUnavailable):
            await Session.reopen(session.id, registry={V2: registry[V1]}, store=store)
        variants = [
            replace(original, id="wrong"),
            replace(original, format_version=2),
            replace(original, revision=True),
            replace(original, snapshot={**original.snapshot, "node": "wrong"}),
            replace(original, snapshot={**original.snapshot, "data": [[["invalid reference"], 1]]}),
        ]
        for invalid in variants:
            store.shared.records[session.id] = invalid
            with pytest.raises(InvalidExecutionRecord):
                await Session.reopen(session.id, registry=registry, store=store)
        assert calls == []

    asyncio.run(run())


def test_ambiguous_write_reloads_confirmed_record_without_reexecution():
    class LostAcknowledgement(SerializedStore):
        async def commit(self, record, expected_revision, events):
            await super().commit(record, expected_revision, events)
            raise ConnectionError("commit result unknown")

    async def run():
        calls = []
        registry = {V1: quote_graph(calls, 1)}
        writer = LostAcknowledgement()
        session = await Session.start_durable(V1, registry=registry, actor=ACTOR, store=writer)
        with pytest.raises(ConnectionError):
            await session.provide_data(actor=ACTOR, expected_revision=0, values={"amount": 12})
        restored = await Session.reopen(session.id, registry=registry, store=SerializedStore(writer.shared))
        assert (await restored.observe(actor=ACTOR)).revision == 1
        with pytest.raises(RevisionConflict):
            await restored.provide_data(actor=ACTOR, expected_revision=0, values={"amount": 22})
        assert calls == [("quote", 1)]
        first = await restored.events(through=1, limit=1)
        await restored.perform_action(actor=ACTOR, action="confirm", expected_revision=1)
        assert await restored.events(through=1, limit=1) == first
        cursor = first["nextCursor"]
        second = await restored.events(through=1, after=(cursor["revision"], cursor["position"]))
        assert all(event["revision"] <= 1 for event in second["events"])
        assert (await restored.events())["throughRevision"] == 2

    asyncio.run(run())


def test_reopened_semantic_caches_retries_and_explicit_null():
    value = FieldRef("value", "request", "input")
    total = FieldRef("total", "request", "output")
    actor = Actor("operator", {"retry", "confirm"}, read_fields={value, total}, write_fields={value})
    calls = []

    async def calculate(context):
        calls.append(context.inputs[value])
        if len(calls) == 1:
            raise RetryableNodeError
        return NodeResult({total: len(calls)})

    async def confirm(context):
        return NodeResult()

    graph = Graph(
        initial="calculate",
        fields=(Field(value.key, lambda entry: entry), Field(total.key, int)),
        input_fields=(value,),
        nodes=(
            Node("calculate", calculate, inputs=(value,), outputs=(total,), safe_to_recompute=True),
            Node("confirm", confirm, action="confirm"),
        ),
        transitions=(Transition("calculate", "confirm"),),
    )

    async def run():
        store = SerializedStore()
        registry = {V1: graph}
        session = await Session.start_durable(V1, registry=registry, actor=actor, store=store)
        assert value not in (await session.observe(actor=actor)).data
        waiting = await session.provide_data(actor=actor, expected_revision=0, values={value: None})
        restored = await Session.reopen(session.id, registry=registry, store=store)
        assert waiting.waiting_for is WaitReason.RETRY
        assert (await restored.observe(actor=actor)).data[value] is None
        assert calls == [None]
        retried = await restored.perform_action(actor=actor, action="retry", expected_revision=1)
        assert retried.waiting_for is WaitReason.ACTION
        restored = await Session.reopen(session.id, registry=registry, store=store)
        unchanged = await restored.provide_data(actor=actor, expected_revision=2, values={value: None})
        assert unchanged == retried and calls == [None, None]
        changed = await restored.provide_data(actor=actor, expected_revision=2, values={value: 5})
        assert (changed.data[total], calls) == (3, [None, None, 5])

    asyncio.run(run())
