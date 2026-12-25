import asyncio
from itertools import product

import pytest

from business_graph import Actor, MemorySessionStore, Session, Status, WaitReason
from examples.durable_pods.graph_examples import EXAMPLE_FIELDS, EXAMPLE_GRAPHS


@pytest.mark.parametrize("name", EXAMPLE_GRAPHS)
def test_every_route_in_the_example_can_be_executed(name):
    graph = EXAMPLE_GRAPHS[name]
    actions = {node.action for node in graph.nodes.values() if node.action is not None}
    actor = Actor("demo", actions, read_fields=EXAMPLE_FIELDS, write_fields=graph.input_fields)
    inputs = tuple(graph.input_fields)
    samples = [(0, 15, 30, 250) if graph.fields[ref.key].normalize is int else (False, True) for ref in inputs]

    async def run():
        visited = set()
        for values in product(*samples):
            session = await Session.start(graph, actor=actor, store=MemorySessionStore())
            view = await session.observe(actor=actor)
            view = await session.provide_data(
                actor=actor, values=dict(zip(inputs, values, strict=True)), expected_revision=view.revision,
            )
            if view.waiting_for is WaitReason.ACTION:
                action, = view.actions
                view = await session.perform_action(actor=actor, action=action, expected_revision=view.revision)
            assert view.status is Status.COMPLETED
            events = (await session.events())["events"]
            visited.update((event["node"], event["target"]) for event in events if event["type"] == "transition_taken")
        assert visited == {(edge.source, edge.target) for node in graph.nodes for edge in graph.outgoing(node)}

    asyncio.run(run())
