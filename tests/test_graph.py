import asyncio

import pytest

from business_graph import (
    Actor, Graph, GraphBuilder, MemorySessionStore, Node, NodeResult, Session, Status, Transition,
)


async def finish(context):
    return NodeResult({"branch": context.node_id})


async def accept(context):
    return NodeResult()


def test_decorators_and_declarative_definition_follow_the_same_guards():
    builder = GraphBuilder()
    builder.node("input", inputs=("score",))(accept)
    builder.node("high")(finish)
    builder.node("low")(finish)

    @builder.transition("input", "high")
    def high(data):
        return data["score"] >= 10

    @builder.transition("input", "low")
    def low(data):
        return data["score"] < 10

    declared = Graph(
        initial="input",
        nodes=(Node("input", accept, ("score",)), Node("high", finish), Node("low", finish)),
        transitions=(Transition("input", "high", high), Transition("input", "low", low)),
    )

    async def scenario():
        actor, store = Actor("tester"), MemorySessionStore()
        for graph in (declared, builder.build(initial="input")):
            for score, expected in ((10, "high"), (9, "low")):
                session = await Session.start(graph, actor=actor, store=store)
                view = await session.observe(actor=actor)
                result = await session.provide_data(
                    actor=actor, values={"score": score}, expected_revision=view.revision
                )
                assert result.status is Status.COMPLETED
                assert result.data == {"score": score, "branch": expected}

    asyncio.run(scenario())


def test_graph_rejects_duplicate_and_unknown_nodes():
    node = Node("entry", accept)
    with pytest.raises(ValueError, match="Duplicate node"):
        Graph(initial="entry", nodes=(node, node))
    with pytest.raises(ValueError, match="Unknown initial node"):
        Graph(initial="missing", nodes=(node,))
    with pytest.raises(ValueError, match="Unknown node in transition"):
        Graph(initial="entry", nodes=(node,), transitions=(Transition("entry", "missing"),))


@pytest.mark.parametrize(
    ("transitions", "diagnostic"),
    [
        ((Transition("entry", "end"), Transition("entry", "entry")), "ambiguous_transition"),
        ((Transition("entry", "entry"),), "automatic_step_limit"),
        ((Transition("entry", "end", lambda data: False),), "no_eligible_transition"),
    ],
)
def test_invalid_automatic_progression_fails_explicitly(transitions, diagnostic):
    graph = Graph(
        initial="entry", nodes=(Node("entry", accept), Node("end", finish)), transitions=transitions
    )

    async def scenario():
        actor = Actor("tester")
        session = await Session.start(graph, actor=actor, store=MemorySessionStore())
        view = await session.observe(actor=actor)
        assert view.status is Status.FAILED
        assert view.diagnostic == diagnostic
        assert view.actions == ()

    asyncio.run(scenario())
