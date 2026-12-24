import asyncio

import pytest

from business_graph import ActionUnavailable, Node, NodeResult, RevisionConflict, Session
from business_graph.agent_tools import Execution, ExecutionTools
from business_graph.graph import Graph
from business_graph.persistence import GraphRef
from business_graph.presentation import Presentation
from examples.agent_executions import AGENT, AMOUNT, HUMAN, QUOTE, REVIEW, definitions
from storage_contract import SerializedStore


class Access:
    def __init__(self, store=None, graphs=None):
        definitions_by_id = definitions() if graphs is None else graphs
        self.refs = {key: GraphRef(*key.rsplit("@", 1)) for key in definitions_by_id}
        self.registry = {self.refs[key]: graph for key, graph in definitions_by_id.items()}
        self.store = store if store is not None else SerializedStore()
        self.denied = False

    async def start(self, graph_id, *, actor):
        if self.denied or graph_id not in self.refs:
            return None
        return Execution(await Session.start_durable(
            self.refs[graph_id], registry=self.registry, actor=actor, store=self.store,
        ), Presentation())

    async def resolve(self, execution_id, *, actor):
        if self.denied:
            return None
        try:
            session = await Session.reopen(execution_id, registry=self.registry, store=self.store)
        except KeyError:
            return None
        return Execution(session, Presentation())


def test_edit_correlates_with_committed_events():
    async def run():
        access = Access()
        stored = []
        original = ExecutionTools(access, AGENT)
        tracked = ExecutionTools(access, AGENT, activity_sink=stored.append)
        execution_id = (await original.start(QUOTE))["sessionId"]
        session = (await access.resolve(execution_id, actor=AGENT)).session
        original_events = (await session.events(through=0))["events"]
        assert original_events and "operationId" not in original_events[0]

        updated = await tracked.provide_data(execution_id, {AMOUNT: 120}, expected_revision=0)
        [trace] = stored
        assert (trace.outcome, trace.published_revision, trace.fields) == ("committed", updated["revision"], (AMOUNT,))
        history = (await session.events())["events"]
        assert history[:len(original_events)] == original_events
        assert {event["operationId"] for event in history[len(original_events):]} == {trace.operation_id}

    asyncio.run(run())


def test_start_attributes_revision_zero_and_concurrent_operations_stay_separate():
    async def run():
        access = Access()
        traces = []
        tracked = ExecutionTools(access, AGENT, activity_sink=traces.append)
        starts = await asyncio.gather(tracked.start(QUOTE), tracked.start(REVIEW))
        ids = [row["sessionId"] for row in starts]
        await asyncio.gather(*(
            tracked.provide_data(execution_id, {AMOUNT: 50 + index}, expected_revision=0)
            for index, execution_id in enumerate(ids)
        ))
        assert len({trace.operation_id for trace in traces}) == 4
        for execution_id in ids:
            session = (await access.resolve(execution_id, actor=AGENT)).session
            history = (await session.events())["events"]
            matching = {trace.published_revision: trace.operation_id for trace in traces
                        if trace.execution_id == execution_id}
            assert matching.keys() == {0, 1}
            assert all(event["operationId"] == matching[event["revision"]] for event in history)

    asyncio.run(run())


def test_nested_sessions_do_not_inherit_start_attribution():
    async def run():
        access = Access()
        traces = []
        nested_ids = []
        child = Graph(initial="child", nodes=(Node("child", child_node),))

        async def open_nested(context):
            for on_current_task in (True, False):
                opening = Session.start_durable(
                    child_ref, registry=access.registry, actor=AGENT, store=access.store,
                )
                session = await opening if on_current_task else await asyncio.create_task(opening)
                nested_ids.append(session.id)
            return NodeResult({})

        child_ref = GraphRef("child", "1")
        parent_ref = GraphRef("parent", "1")
        access.refs["parent@1"] = parent_ref
        access.registry.update({
            child_ref: child,
            parent_ref: Graph(initial="parent", nodes=(Node("parent", open_nested),)),
        })
        tracked = ExecutionTools(access, AGENT, activity_sink=traces.append)
        parent_id = (await tracked.start("parent@1"))["sessionId"]
        [parent_trace] = traces
        for execution_id in nested_ids:
            session = (await access.resolve(execution_id, actor=AGENT)).session
            assert all("operationId" not in event for event in (await session.events())["events"])
        parent = (await access.resolve(parent_id, actor=AGENT)).session
        assert all(event["operationId"] == parent_trace.operation_id for event in (await parent.events())["events"])

    async def child_node(context):
        return NodeResult({})

    asyncio.run(run())


def test_activity_distinguishes_observation_no_change_conflict_and_rejection():
    async def run():
        access = Access()
        traces = []
        tracked = ExecutionTools(access, AGENT, activity_sink=traces.append)
        execution_id = (await tracked.start(QUOTE))["sessionId"]
        await tracked.provide_data(execution_id, {AMOUNT: 120}, expected_revision=0)
        assert (await tracked.discover(execution_id))["revision"] == 1
        assert (await tracked.provide_data(execution_id, {AMOUNT: 120}, expected_revision=1))["revision"] == 1
        with pytest.raises(RevisionConflict):
            await tracked.provide_data(execution_id, {AMOUNT: "must-not-be-recorded"}, expected_revision=0)
        with pytest.raises(ActionUnavailable):
            await tracked.perform_action(execution_id, "confirm_quote", expected_revision=1)
        access.denied = True
        with pytest.raises(ActionUnavailable):
            await tracked.discover(execution_id)
        with pytest.raises(ActionUnavailable):
            await tracked.start(REVIEW)

        assert [trace.outcome for trace in traces] == [
            "committed", "committed", "read", "no_change", "conflict", "rejected",
        ]
        assert traces[4].actual_revision == 1
        assert all(trace.published_revision is None for trace in traces[2:])
        assert traces[4].fields == (AMOUNT,)
        assert "must-not-be-recorded" not in repr(traces)
        assert "confirm_quote" not in repr(traces)

    asyncio.run(run())


@pytest.mark.parametrize("published", (False, True))
def test_ambiguous_write_retains_attempt_but_only_real_events_prove_commit(published):
    class AmbiguousStore(SerializedStore):
        async def commit(self, record, expected_revision, events):
            if published:
                await super().commit(record, expected_revision, events)
            raise ConnectionError("connection was interrupted")

    async def run():
        access = Access(AmbiguousStore())
        traces = []
        tracked = ExecutionTools(access, AGENT, activity_sink=traces.append)
        execution_id = (await tracked.start(QUOTE))["sessionId"]
        with pytest.raises(ConnectionError, match="interrupted"):
            await tracked.provide_data(execution_id, {AMOUNT: 120}, expected_revision=0)
        mutation = traces[-1]
        assert mutation.outcome == "uncertain" and mutation.published_revision is None
        session = (await access.resolve(execution_id, actor=HUMAN)).session
        events = (await session.events())["events"]
        assert any(event.get("operationId") == mutation.operation_id for event in events) is published

    asyncio.run(run())


def test_failed_optional_receiver_preserves_the_tool_result_and_error():
    def broken_sink(activity):
        raise RuntimeError("trace receiver unavailable")

    async def run():
        access = Access()
        tracked = ExecutionTools(access, AGENT, activity_sink=broken_sink)
        execution_id = (await tracked.start(QUOTE))["sessionId"]
        updated = await tracked.provide_data(execution_id, {AMOUNT: 120}, expected_revision=0)
        assert updated["revision"] == 1
        with pytest.raises(RevisionConflict):
            await tracked.provide_data(execution_id, {AMOUNT: 140}, expected_revision=0)

    asyncio.run(run())


def test_cancelled_execution_and_sibling_context_remain_intact():
    async def run():
        started = asyncio.Event()

        class WaitingStore(SerializedStore):
            async def commit(self, record, expected_revision, events):
                started.set()
                await asyncio.Future()

        traces = []
        access = Access(WaitingStore())
        tracked = ExecutionTools(access, AGENT, activity_sink=traces.append)
        execution_id = (await tracked.start(QUOTE))["sessionId"]
        writing = asyncio.create_task(tracked.provide_data(execution_id, {AMOUNT: 120}, expected_revision=0))
        await asyncio.wait_for(started.wait(), timeout=2)
        writing.cancel()
        with pytest.raises(asyncio.CancelledError):
            await writing
        assert traces[-1].outcome == "cancelled"
        assert traces[-1].published_revision is None
        assert (await tracked.discover(execution_id))["revision"] == 0
        assert traces[-1].outcome == "read"

    asyncio.run(run())
