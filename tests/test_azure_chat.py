import asyncio
import json
from types import SimpleNamespace

import pytest

pytest.importorskip("openai")

from business_graph import MemorySessionStore, RevisionConflict
from business_graph.agent_tools import AgentTools
from examples.presentation.azure_chat import AzureChat
from examples.presentation.chat import ChatTurn, ChatUnavailable
from examples.presentation.demo import ACTOR, AREA, CHAT_ACTOR, CONFIG, start_demo


class ScriptedClient:
    def __init__(self, *steps):
        self.steps = iter(steps)
        self.requests = []
        self.responses = self

    async def create(self, **kwargs):
        self.requests.append({**kwargs, "input": list(kwargs["input"])})
        step = next(self.steps)
        return step if not callable(step) else await step()


def call(name, call_id, arguments):
    return SimpleNamespace(
        type="function_call", name=name, call_id=call_id, arguments=json.dumps(arguments)
    )


def response(*output, text=""):
    return SimpleNamespace(status="completed", output=output, output_text=text)


def changes(revision):
    return {
        "expectedRevision": revision,
        "changes": [{
            "ref": {"key": AREA.key, "entity": AREA.entity, "scope": AREA.scope}, "value": 140,
        }],
    }


def test_azure_reuses_tools_and_pairs_outputs_with_call_ids():
    async def scenario():
        session = await start_demo(MemorySessionStore())
        before = await session.observe(actor=ACTOR)
        client = ScriptedClient(
            response(call("discover", "discover-1", {})),
            response(call("provide_data", "data-1", changes(before.revision))),
            response(text="Superficie guardada."),
        )
        turn = ChatTurn(AgentTools(session, CHAT_ACTOR, CONFIG), before.revision)
        runner = AzureChat(client, "fictitious-deployment")
        assert await runner.reply("La vivienda ficticia tiene 140 m2.", turn) == "Superficie guardada."
        assert [request["model"] for request in client.requests] == ["fictitious-deployment"] * 3
        assert all(not request["store"] and not request["parallel_tool_calls"]
                   for request in client.requests)
        assert client.requests[1]["input"][-1]["call_id"] == "discover-1"
        assert client.requests[2]["input"][-1]["call_id"] == "data-1"
        assert json.loads(client.requests[2]["input"][-1]["output"])["revision"] == before.revision + 1
        assert (await session.observe(actor=ACTOR)).data[AREA] == 140

    asyncio.run(scenario())


def test_azure_stops_on_conflict_without_calling_the_provider_again():
    async def scenario():
        session = await start_demo(MemorySessionStore())
        original = await session.observe(actor=ACTOR)
        await session.provide_data(actor=ACTOR, values={AREA: 120}, expected_revision=original.revision)
        client = ScriptedClient(response(call("provide_data", "data-1", changes(original.revision))))
        turn = ChatTurn(AgentTools(session, CHAT_ACTOR, CONFIG), original.revision)
        with pytest.raises(RevisionConflict):
            await AzureChat(client, "fake").reply("Superficie ficticia de 140 m2", turn)
        assert len(client.requests) == 1
        assert (await session.observe(actor=ACTOR)).data[AREA] == 120

    asyncio.run(scenario())


def test_azure_tool_limit_and_deadline_fail_without_unbounded_work():
    async def scenario():
        session = await start_demo(MemorySessionStore())
        before = await session.observe(actor=ACTOR)
        turn = ChatTurn(AgentTools(session, CHAT_ACTOR, CONFIG), before.revision)
        client = ScriptedClient(response(call("discover", "1", {})), response(call("discover", "2", {})))
        with pytest.raises(ChatUnavailable, match="limit"):
            await AzureChat(client, "fake", max_calls=1).reply("Consulta", turn)
        assert len(client.requests) == 2

        async def stall():
            await asyncio.Event().wait()

        with pytest.raises(ChatUnavailable) as timeout:
            await AzureChat(ScriptedClient(stall), "fake", deadline=0.01).reply("Consulta", turn)
        assert isinstance(timeout.value.__cause__, TimeoutError)
        assert await session.observe(actor=ACTOR) == before

    asyncio.run(scenario())
