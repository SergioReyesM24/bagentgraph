import asyncio

import pytest

from business_graph import (
    ActionUnavailable, Actor, Graph, MemorySessionStore, Node, NodeResult, RetryableNodeError,
    RevisionConflict, Session, Status, Transition, WaitReason,
)


def test_nodes_receive_only_declared_immutable_inputs():
    async def collect(context):
        return NodeResult()

    async def inspect(context):
        assert tuple(context.inputs) == ("nested",)
        with pytest.raises(TypeError):
            context.inputs["other"] = 1
        with pytest.raises(TypeError):
            context.inputs["nested"]["items"][0]["value"] = -1
        return NodeResult({"seen": context.inputs["nested"]["items"][0]["value"]})

    graph = Graph(
        initial="collect",
        nodes=(Node("collect", collect, ("nested", "private")), Node("inspect", inspect, ("nested",))),
        transitions=(Transition("collect", "inspect"),),
    )

    async def scenario():
        actor = Actor("tester")
        session = await Session.start(graph, actor=actor, store=MemorySessionStore())
        payload = {"nested": {"items": [{"value": 7}]}, "private": "not passed to inspect"}
        initial = await session.observe(actor=actor)
        partial = await session.provide_data(
            actor=actor, values={"private": payload["private"]}, expected_revision=initial.revision
        )
        assert partial.missing_inputs == ("nested",)
        result = await session.provide_data(
            actor=actor, values={"nested": payload["nested"]}, expected_revision=partial.revision
        )
        payload["nested"]["items"][0]["value"] = -1
        assert result.status is Status.COMPLETED
        assert result.data["seen"] == 7
        assert (await session.observe(actor=actor)).data["nested"]["items"][0]["value"] == 7

    asyncio.run(scenario())


def test_two_operations_on_same_revision_publish_only_one_result():
    async def scenario():
        entered = {value: asyncio.Event() for value in (1, 2)}
        release = {value: asyncio.Event() for value in (1, 2)}

        async def handler(context):
            value = context.inputs["value"]
            entered[value].set()
            await release[value].wait()
            return NodeResult({"stored": value})

        actor = Actor("tester")
        graph = Graph(initial="read", nodes=(Node("read", handler, ("value",)),))
        store = MemorySessionStore()
        session = await Session.start(graph, actor=actor, store=store)
        view = await session.observe(actor=actor)
        second_handle = Session(graph, view.id, store)
        async with asyncio.timeout(3):
            async with asyncio.TaskGroup() as tasks:
                async def apply(handle, value):
                    try:
                        return await handle.provide_data(
                            actor=actor, values={"value": value}, expected_revision=view.revision
                        )
                    except RevisionConflict as error:
                        return error

                winner = tasks.create_task(apply(session, 1))
                loser = tasks.create_task(apply(second_handle, 2))
                await entered[1].wait()
                await entered[2].wait()
                release[1].set()
                committed = await winner
                release[2].set()
                conflict = await loser

        assert committed.revision == view.revision + 1
        assert committed.data == {"value": 1, "stored": 1}
        assert isinstance(conflict, RevisionConflict)
        assert (conflict.expected, conflict.actual) == (view.revision, committed.revision)
        assert await second_handle.observe(actor=actor) == committed

    asyncio.run(scenario())


def test_independent_session_progress_and_cancellation_before_publishing():
    async def scenario():
        entered = asyncio.Event()
        stopped = asyncio.Event()

        async def handler(context):
            if context.inputs["value"] == "slow":
                entered.set()
                try:
                    await asyncio.Event().wait()
                finally:
                    stopped.set()
            return NodeResult({"processed": True})

        actor, store = Actor("tester"), MemorySessionStore()
        graph = Graph(initial="read", nodes=(Node("read", handler, ("value",)),))
        slow = await Session.start(graph, actor=actor, store=store)
        fast = await Session.start(graph, actor=actor, store=store)
        before = await slow.observe(actor=actor)
        ready = await fast.observe(actor=actor)
        async with asyncio.timeout(3):
            async with asyncio.TaskGroup() as tasks:
                pending = tasks.create_task(slow.provide_data(
                    actor=actor, values={"value": "slow"}, expected_revision=before.revision
                ))
                await entered.wait()
                result = await fast.provide_data(
                    actor=actor, values={"value": "fast"}, expected_revision=ready.revision
                )
                assert result.status is Status.COMPLETED
                assert not pending.done()
                pending.cancel()
                with pytest.raises(asyncio.CancelledError):
                    await pending

        assert stopped.is_set()
        assert await slow.observe(actor=actor) == before

    asyncio.run(scenario())


def test_retry_requires_explicit_request_and_original_action_permission():
    async def scenario():
        attempts = 0

        async def handler(context):
            nonlocal attempts
            attempts += 1
            if attempts == 1:
                raise RetryableNodeError()
            return NodeResult({"confirmed": True})

        graph = Graph(initial="confirm", nodes=(Node("confirm", handler, action="confirm"),))
        actor = Actor("tester", frozenset({"confirm", "retry"}))
        retry_only = Actor("retry_only", frozenset({"retry"}))
        session = await Session.start(graph, actor=actor, store=MemorySessionStore())
        initial = await session.observe(actor=actor)
        waiting = await session.perform_action(
            actor=actor, action="confirm", expected_revision=initial.revision
        )
        assert waiting.status is Status.WAITING
        assert waiting.waiting_for is WaitReason.RETRY
        assert waiting.actions == ("retry",)
        assert attempts == 1
        with pytest.raises(ActionUnavailable):
            await session.perform_action(
                actor=retry_only, action="retry", expected_revision=waiting.revision
            )
        assert attempts == 1
        result = await session.perform_action(
            actor=actor, action="retry", expected_revision=waiting.revision
        )
        assert result.status is Status.COMPLETED
        assert result.data == {"confirmed": True}
        assert attempts == 2

    asyncio.run(scenario())


def test_terminal_error_hides_internal_details_and_does_not_offer_retry():
    async def fail(context):
        raise RuntimeError("private implementation details")

    async def scenario():
        actor = Actor("tester", frozenset({"retry"}))
        graph = Graph(initial="run", nodes=(Node("run", fail),))
        session = await Session.start(graph, actor=actor, store=MemorySessionStore())
        result = await session.observe(actor=actor)
        assert result.status is Status.FAILED
        assert result.diagnostic == "node_execution_failed"
        assert result.actions == ()
        with pytest.raises(ActionUnavailable):
            await session.perform_action(
                actor=actor, action="retry", expected_revision=result.revision
            )

    asyncio.run(scenario())


def test_retry_of_automatic_node_still_requires_business_confirmation():
    async def scenario():
        attempts = 0

        async def quote(context):
            nonlocal attempts
            attempts += 1
            if attempts == 1:
                raise RetryableNodeError()
            return NodeResult({"premium": 240})

        async def confirm(context):
            return NodeResult({"confirmed": True})

        graph = Graph(
            initial="quote",
            nodes=(Node("quote", quote), Node("confirm", confirm, action="confirm")),
            transitions=(Transition("quote", "confirm"),),
        )
        actor = Actor("tester", frozenset({"confirm", "retry"}))
        session = await Session.start(graph, actor=actor, store=MemorySessionStore())
        waiting = await session.observe(actor=actor)
        assert waiting.waiting_for is WaitReason.RETRY
        result = await session.perform_action(
            actor=actor, action="retry", expected_revision=waiting.revision
        )
        assert result.status is Status.WAITING
        assert result.waiting_for is WaitReason.ACTION
        assert result.actions == ("confirm",)
        assert result.data == {"premium": 240}
        assert attempts == 2

    asyncio.run(scenario())
