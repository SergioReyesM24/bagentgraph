import asyncio
import json

from business_graph import Actor, Field, FieldRef, Graph, MemorySessionStore, Node, NodeResult, Session, Transition
from business_graph.fields import field_identity
from business_graph.inspection import describe_graph, to_mermaid
from examples.combined_insurance import BIRTH_DATE, ROSTER
from examples.presentation.demo import ACTOR, start_demo


def test_definition_and_mermaid_share_identifiers_and_escape_labels():
    async def noop(context):
        return NodeResult()

    source = 'start"\nend; #<b>&'
    target = "final"
    definition = Graph(
        initial=source, nodes=(Node(source, noop, ("entrada",)), Node(target, noop)),
        transitions=(Transition(source, target, lambda data: True, ("entrada",)),),
    )
    doc = describe_graph(definition)
    instance, = doc["instances"]
    first, last = instance["nodes"]
    assert doc == json.loads(json.dumps(doc))
    assert first["initial"] and first["reads"] == ["entrada"]
    assert "state" not in first
    assert instance["transitions"] == [{
        "source": first["diagramId"], "target": last["diagramId"],
        "conditional": True, "reads": ["entrada"],
    }]
    diagram = to_mermaid(doc)
    assert '["start#34;#10;end#59; #35;#60;b#62;#38;"]' in diagram
    assert f'{first["diagramId"]} -.-> {last["diagramId"]}' in diagram
    assert len(diagram.splitlines()) == 4


def test_definition_projects_declared_inputs_and_guard_dependencies_with_read_permissions():
    public = FieldRef("public", "request", "input")
    private = FieldRef("private", "request", "input")

    async def unexpected_node(_):
        raise AssertionError("The definition must not run any nodes")

    def unexpected_guard(_):
        raise AssertionError("The definition must not evaluate any conditions")

    graph = Graph(
        initial="start",
        nodes=(Node("start", unexpected_node, (public, private)), Node("end", unexpected_node)),
        fields=(Field(public.key, str), Field(private.key, str)),
        input_fields=(public, private),
        transitions=(Transition("start", "end", unexpected_guard, (private, public)),),
    )
    complete, = describe_graph(graph)["instances"]
    assert complete["inputFields"] == [field_identity(private), field_identity(public)]
    visible, = describe_graph(graph, read_fields={public})["instances"]
    assert visible["inputFields"] == visible["nodes"][0]["reads"] == [field_identity(public)]
    assert visible["transitions"][0]["conditional"]
    assert visible["transitions"][0]["reads"] == [field_identity(public)]
    assert private.key not in json.dumps(visible)


def test_runtime_distinguishes_products_and_changes_active_topology():
    async def scenario():
        session = await start_demo(MemorySessionStore())
        original = await session.observe(actor=ACTOR)
        before = await session.inspect()
        named = {tuple(instance["path"]): instance for instance in before["instances"]}
        assert ("policy", "insured", "Luis") in named
        assert len(before["expansionLinks"]) == 3
        assert named[("home",)]["waitingFor"] == "DATA"

        supplied = await session.provide_data(
            actor=ACTOR, values={BIRTH_DATE: "1955-05-01"}, expected_revision=original.revision
        )
        projected = await session.inspect()
        assert projected["revision"] == supplied.revision
        assert "1955-05-01" not in json.dumps(projected)
        home, life = [
            next(instance for instance in projected["instances"] if instance["path"] == [product])
            for product in ("home", "life")
        ]
        assert (home["currentNode"], home["waitingFor"]) == ("confirm", "ACTION")
        assert (life["currentNode"], life["waitingFor"]) == ("quote", "DATA")
        assert {node["id"]: node["state"] for node in home["nodes"]} == {
            "quote": "COMPLETED", "property": "NOT_VISITED", "confirm": "CURRENT",
        }
        definition = await session.inspect(definition=True)
        assert definition["revision"] == projected["revision"]
        assert "state" not in definition["instances"][0]["nodes"][0]

        reduced = await session.provide_data(
            actor=ACTOR, values={ROSTER: ["Eva", "Ana"]}, expected_revision=supplied.revision
        )
        after = await session.inspect()
        assert after["revision"] == reduced.revision
        assert len(after["expansionLinks"]) == 2
        surviving = next(i for i in after["instances"] if i["path"] == ["policy", "insured", "Eva"])
        assert surviving["diagramId"] == named[("policy", "insured", "Eva")]["diagramId"]
        assert "Luis" not in to_mermaid(after)

    asyncio.run(scenario())


def test_simple_inspection_keeps_value_free_legacy_execution_state():
    async def noop(context):
        return NodeResult()

    async def scenario():
        actor = Actor("local")
        graph = Graph(
            initial="start", nodes=(Node("start", noop, ("input",)), Node("end", noop)),
            transitions=(Transition("start", "end"),),
        )
        session = await Session.start(graph, actor=actor, store=MemorySessionStore())
        assert (await session.inspect())["instances"][0]["route"] == ["start"]
        await session.provide_data(actor=actor, values={"input": "secret test value"}, expected_revision=0)
        doc = await session.inspect()
        assert doc["revision"] == 1
        assert all(node["state"] == "COMPLETED" for node in doc["instances"][0]["nodes"])
        assert doc["instances"][0]["route"] == ["start", "end"]
        assert "secret test value" not in json.dumps(doc)

    asyncio.run(scenario())
