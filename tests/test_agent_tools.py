import asyncio
import json

import pytest

from business_graph import (
    ActionUnavailable, Actor, Field, FieldRef, Graph, InvalidInput, MemorySessionStore,
    Node, NodeResult, RevisionConflict, Session,
)
from business_graph.agent_tools import AgentTools
from business_graph.presentation import Presentation
from examples.combined_insurance import BIRTH_DATE, QUOTE, ROSTER
from examples.presentation.chat import ChatTurn
from examples.presentation.demo import ACTOR, AREA, CHAT_ACTOR, CONFIG, start_demo


def by_ref(catalog, ref):
    return next(field for field in catalog["fields"] if field["ref"] == {
        "key": ref.key, "scope": ref.scope, "entity": ref.entity,
    })


def test_agent_can_supply_future_data_but_cannot_confirm_or_write_other_fields():
    async def scenario():
        session = await start_demo(MemorySessionStore())
        tools = AgentTools(session, CHAT_ACTOR, CONFIG)
        original = await tools.discover()
        assert by_ref(original, BIRTH_DATE)["required"]
        assert not by_ref(original, AREA)["required"]
        assert original["actions"] == []
        assert ROSTER.key not in json.dumps(original)
        with pytest.raises(ActionUnavailable):
            await tools.provide_data({ROSTER: []}, expected_revision=original["revision"])
        with pytest.raises(InvalidInput):
            await tools.provide_data({AREA: 140}, expected_revision=True)

        updated = await tools.provide_data({AREA: 140}, expected_revision=original["revision"])
        assert by_ref(updated, AREA)["value"] == 140
        assert by_ref(updated, BIRTH_DATE)["required"]
        opened = await session.provide_data(
            actor=ACTOR, values={BIRTH_DATE: "1945-05-01"}, expected_revision=updated["revision"]
        )
        assert opened.instances[("home",)].actions == ("confirm_quote",)
        assert not (await tools.discover())["actions"]
        assert QUOTE.key not in json.dumps(await tools.discover())
        with pytest.raises(ActionUnavailable):
            await tools.perform_action(("home",), "confirm_quote", expected_revision=opened.revision)
        with pytest.raises(ActionUnavailable):
            await tools.perform_action(("other",), "confirm_quote", expected_revision=opened.revision)
        assert await session.observe(actor=ACTOR) == opened

    asyncio.run(scenario())


def test_simple_session_supports_permitted_nonconfirmation_action_and_write_only_grant():
    async def scenario():
        ref = FieldRef("detail", "example", "input")
        accepted_by = []

        async def handler(context):
            accepted_by.append(context.actor_id)
            return NodeResult()

        graph = Graph(
            initial="submit", fields=(Field(ref.key, str),), input_fields=(ref,),
            nodes=(Node("submit", handler, (ref,), action="validate"),),
        )
        writer = Actor("automation", {"validate"}, write_fields={ref})
        session = await Session.start(graph, actor=writer, store=MemorySessionStore())
        tools = AgentTools(session, writer, Presentation())
        result = await tools.provide_data({ref: "dato privado"}, expected_revision=0)
        assert "value" not in by_ref(result, ref)
        assert result["actions"] == [{"instanceId": [], "name": "validate", "label": "validate"}]
        with pytest.raises(InvalidInput):
            await tools.perform_action(("another",), "validate", expected_revision=1)
        completed = await tools.perform_action((), "validate", expected_revision=1)
        assert completed["status"] == "COMPLETED"
        assert accepted_by == ["automation"]

    asyncio.run(scenario())


def test_turn_rejects_bad_tools_and_propagates_a_conflict_before_more_writes():
    async def scenario():
        session = await start_demo(MemorySessionStore())
        tools = AgentTools(session, CHAT_ACTOR, CONFIG)
        initial = await tools.discover()
        turn = ChatTurn(tools, initial["revision"])
        assert await turn.call("discover", '[1]') == {"error": "invalid_command"}
        assert await turn.call("unknown", "{}") == {"error": "invalid_command"}
        assert await turn.call("provide_data", "not-json") == {"error": "invalid_command"}
        await session.provide_data(
            actor=ACTOR, values={BIRTH_DATE: "1985-01-01"}, expected_revision=initial["revision"]
        )
        with pytest.raises(RevisionConflict):
            await turn.call("provide_data", json.dumps({
                "expectedRevision": initial["revision"],
                "changes": [{"ref": by_ref(initial, AREA)["ref"], "value": 140}],
            }))
        assert "value" not in by_ref(await tools.discover(), AREA)

    asyncio.run(scenario())
