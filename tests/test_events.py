import asyncio
import json

import pytest

from business_graph import (
    ActionUnavailable, Actor, Field, FieldRef, Graph, InvalidInput, MemorySessionStore,
    Node, NodeResult, RevisionConflict, Session,
)
from examples.combined_insurance import BIRTH_DATE, ROSTER
from examples.presentation.demo import ACTOR, start_demo


def test_correction_records_real_execution_and_pages_a_stable_history():
    async def scenario():
        session = await start_demo(MemorySessionStore())
        original = await session.observe(actor=ACTOR)
        quote = await session.provide_data(
            actor=ACTOR, values={BIRTH_DATE: "1985-06-07"}, expected_revision=original.revision
        )
        revised = await session.provide_data(
            actor=ACTOR, values={BIRTH_DATE: "1955-06-07"}, expected_revision=quote.revision
        )
        before = (await session.events(limit=100))["events"]
        change = [event for event in before if event["revision"] == revised.revision]
        assert [event["position"] for event in change] == list(range(len(change)))
        assert len({event["timestamp"] for event in change}) == 1
        assert {event["actor"] for event in change} == {ACTOR.id}
        assert change[0]["type"] == "field_updated"
        assert change[0]["field"]["key"] == BIRTH_DATE.key
        home = [event for event in change if event["instanceId"] == ["home"]]
        assert [event["type"] for event in home] == [
            "node_invalidated", "node_completed", "transition_taken",
        ]
        assert home[0]["reason"] == "input_changed"
        assert home[-1]["target"] == "confirm"
        assert any(event["type"] == "validation_rejected" and event["instanceId"] == ["life"]
                   for event in change)
        assert not any(event["instanceId"] == ["policy"] for event in change)
        serialized = json.dumps(before)
        assert "1985-06-07" not in serialized and "1955-06-07" not in serialized

        first = await session.events(limit=2)
        assert first["nextCursor"] is not None
        for position in range(len(first["events"]) - 1):
            assert first["events"][position]["revision"] == first["events"][position + 1]["revision"]
        reduced = await session.provide_data(
            actor=ACTOR, values={ROSTER: ["Eva", "Ana"]}, expected_revision=revised.revision
        )
        pages = list(first["events"])
        cursor = first["nextCursor"]
        while cursor:
            page = await session.events(
                after=(cursor["revision"], cursor["position"]), through=first["throughRevision"],
                limit=2,
            )
            pages.extend(page["events"])
            cursor = page["nextCursor"]
        assert pages == before
        events = (await session.events(limit=100))["events"]
        assert any(event["type"] == "instance_removed" and event["revision"] == reduced.revision
                   and event["instanceId"] == ["policy", "insured", "Luis"] for event in events)
        with pytest.raises(InvalidInput):
            await session.events(through=reduced.revision + 1)

    asyncio.run(scenario())


def test_rejection_noop_cancellation_and_losing_cas_do_not_publish_history():
    async def scenario():
        ref = FieldRef("sample", "test", "scope")
        reached = {value: asyncio.Event() for value in ("winner", "loser", "cancelled")}
        release = {value: asyncio.Event() for value in reached}

        async def handler(context):
            value = context.inputs[ref]
            reached[value].set()
            await release[value].wait()
            return NodeResult()

        async def confirm(context):
            return NodeResult()

        from business_graph import Transition

        graph = Graph(
            initial="read", fields=(Field(ref.key, str),), input_fields=(ref,),
            nodes=(Node("read", handler, (ref,), safe_to_recompute=True),
                   Node("confirm", confirm, action="confirm")),
            transitions=(Transition("read", "confirm"),),
        )
        actor = Actor("tester", {"confirm"}, {ref}, {ref})
        session = await Session.start(graph, actor=actor, store=MemorySessionStore())
        initial = await session.events()
        with pytest.raises(ActionUnavailable):
            await session.perform_action(actor=actor, action="confirm", expected_revision=0)
        assert await session.events() == initial

        async def update(value):
            return await session.provide_data(actor=actor, values={ref: value}, expected_revision=0)

        async def losing_update():
            with pytest.raises(RevisionConflict):
                await update("loser")

        async with asyncio.timeout(3):
            async with asyncio.TaskGroup() as group:
                cancelled = group.create_task(update("cancelled"))
                await reached["cancelled"].wait()
                cancelled.cancel()
                with pytest.raises(asyncio.CancelledError):
                    await cancelled
                assert await session.events() == initial

                winner = group.create_task(update("winner"))
                loser = group.create_task(losing_update())
                await reached["winner"].wait()
                await reached["loser"].wait()
                release["winner"].set()
                committed = await winner
                release["loser"].set()
                await loser

        committed_history = await session.events()
        changes = [event for event in committed_history["events"] if event["revision"] == 1]
        assert [event["type"] for event in changes] == [
            "field_provided", "node_completed", "transition_taken",
        ]
        assert {"winner", "loser", "cancelled"}.isdisjoint(
            {value for event in changes for value in event.values() if isinstance(value, str)}
        )
        unchanged = await session.provide_data(actor=actor, values={ref: "winner"}, expected_revision=1)
        assert unchanged == committed
        assert await session.events() == committed_history

    asyncio.run(scenario())


def test_committed_node_failure_records_public_reason_not_exception():
    async def fail(context):
        raise RuntimeError("private diagnostic")

    async def scenario():
        session = await Session.start(
            Graph(initial="fail", nodes=(Node("fail", fail),)), actor=Actor("tester"),
            store=MemorySessionStore(),
        )
        history = await session.events()
        failure = history["events"][-1]
        assert failure["revision"] == 0
        assert failure["type"] == "node_failed"
        assert failure["reason"] == "node_execution_failed"
        assert "private diagnostic" not in json.dumps(history)

    asyncio.run(scenario())
