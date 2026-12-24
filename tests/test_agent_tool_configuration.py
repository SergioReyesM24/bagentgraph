import asyncio

import pytest

from business_graph import ActionUnavailable, InvalidInput, MemorySessionStore, RevisionConflict
from business_graph.agent_tools import AgentToolSet
from business_graph.fields import field_identity
from examples.agent_executions import AGENT, AMOUNT, HUMAN, QUOTE, REVIEW, DemoAccess
from examples.combined_insurance import BIRTH_DATE
from examples.presentation.demo import ACTOR, AREA, CONFIG, start_demo


@pytest.mark.parametrize("explicit", [False, True])
def test_discover_obeys_the_configured_destination_contract(explicit):
    async def scenario():
        access = DemoAccess()
        target = await access.start(QUOTE, actor=AGENT)
        tools = (
            AgentToolSet.for_executions(access, actor=AGENT) if explicit else
            AgentToolSet.for_session(target.session, actor=AGENT, presentation=target.presentation)
        )
        definitions = {item["name"]: item["parameters"] for item in tools.definitions()}
        assert set(definitions) == {"discover", "provide_data", "perform_action"}
        for parameters in definitions.values():
            assert ("execution_id" in parameters["properties"]) is explicit
            assert ("execution_id" in parameters["required"]) is explicit
        arguments = {"execution_id": target.session.id} if explicit else {}
        assert (await tools.invoke("discover", arguments))["sessionId"] == target.session.id
        with pytest.raises(InvalidInput):
            await tools.invoke("discover", {} if explicit else {"execution_id": target.session.id})

    asyncio.run(scenario())


def test_explicit_calls_isolate_writes_and_preserve_actor_revision_and_traces():
    async def scenario():
        access = DemoAccess()
        quote = (await access.start(QUOTE, actor=AGENT)).session
        review = (await access.start(REVIEW, actor=AGENT)).session
        traces = []
        tools = AgentToolSet.for_executions(access, actor=AGENT, activity_sink=traces.append)
        human = AgentToolSet.for_executions(access, actor=HUMAN)
        updated = await tools.invoke("provide_data", {
            "execution_id": quote.id, "expectedRevision": 0,
            "changes": [{"ref": field_identity(AMOUNT), "value": 120}],
        })
        assert updated["revision"] == 1
        assert (await review.observe(actor=AGENT)).revision == 0
        with pytest.raises(RevisionConflict):
            await tools.invoke("provide_data", {
                "execution_id": quote.id, "expectedRevision": 0,
                "changes": [{"ref": field_identity(AMOUNT), "value": 130}],
            })
        with pytest.raises(ActionUnavailable):
            await tools.invoke("perform_action", {
                "execution_id": quote.id, "expectedRevision": 1, "name": "confirm_quote",
            })
        with pytest.raises(ActionUnavailable):
            await human.invoke("discover", {"execution_id": review.id})
        assert (await tools.invoke("discover", {"execution_id": quote.id}))["revision"] == 1
        assert [trace.outcome for trace in traces] == ["committed", "conflict", "rejected", "read"]
        confirmed = await human.invoke("perform_action", {
            "execution_id": quote.id, "expectedRevision": 1, "name": "confirm_quote",
        })
        assert confirmed["status"] == "COMPLETED"
        assert confirmed["revision"] == 2
        assert (await review.observe(actor=AGENT)).revision == 0

    asyncio.run(scenario())


@pytest.mark.parametrize("name,arguments", [
    ("discover", {"execution_id": " "}),
    ("provide_data", {"expectedRevision": 0, "changes": [{"ref": field_identity(AMOUNT), "value": 120}]}),
    ("perform_action", {"execution_id": None, "name": "triage", "expectedRevision": 1}),
    ("perform_action", {"execution_id": "target", "name": "triage", "expectedRevision": True}),
    ("discover", {"execution_id": "target", "actor": "customer"}),
    ("start", {"execution_id": "target"}),
])
def test_invalid_calls_are_rejected_before_target_resolution(name, arguments):
    class UnusedAccess(DemoAccess):
        async def resolve(self, execution_id, *, actor):
            pytest.fail("Invalid arguments must be rejected before resolution")

    tools = AgentToolSet.for_executions(UnusedAccess(), actor=AGENT)
    with pytest.raises(InvalidInput):
        asyncio.run(tools.invoke(name, arguments))


def test_fixed_composed_session_preserves_instance_selection():
    async def scenario():
        session = await start_demo(MemorySessionStore())
        tools = AgentToolSet.for_session(session, actor=ACTOR, presentation=CONFIG)
        definition = next(tool for tool in tools.definitions() if tool["name"] == "perform_action")
        assert "instanceId" in definition["parameters"]["required"]
        definition["parameters"]["properties"].clear()
        catalog = await tools.invoke("discover", {})
        updated = await tools.invoke("provide_data", {
            "expectedRevision": catalog["revision"], "changes": [
                {"ref": field_identity(BIRTH_DATE), "value": "1945-05-01"},
                {"ref": field_identity(AREA), "value": 140},
            ],
        })
        confirmed = await tools.invoke("perform_action", {
            "expectedRevision": updated["revision"], "name": "confirm_quote", "instanceId": ["home"],
        })
        assert confirmed["revision"] == updated["revision"] + 1
        assert next(item for item in confirmed["instances"] if item["id"] == ["home"])["status"] == "COMPLETED"

    asyncio.run(scenario())
