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
