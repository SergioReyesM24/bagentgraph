"""Replay the batched write shown in the README with an in-memory demo session."""

import asyncio
import json

from business_graph import MemorySessionStore
from business_graph.agent_tools import AgentToolSet
from business_graph.fields import field_identity
from examples.presentation.demo import AREA, BIRTH_DATE, CHAT_ACTOR, CONFIG, start_demo


async def main():
    session = await start_demo(MemorySessionStore())
    tools = AgentToolSet.for_session(session, actor=CHAT_ACTOR, presentation=CONFIG)
    before = await tools.invoke("discover", {})
    changes = [
        {"ref": field_identity(BIRTH_DATE), "value": "1945-05-01"},
        {"ref": field_identity(AREA), "value": 140},
    ]
    arguments = {"expectedRevision": before["revision"], "changes": changes}
    after = await tools.invoke("provide_data", arguments)
    assert before["revision"] == 3 and after["revision"] == 4
    assert all(
        any(field["ref"] == change["ref"] and field.get("value") == change["value"]
            for field in after["fields"])
        for change in changes
    )
    print(json.dumps({"provide_data": arguments, "revision": after["revision"]}, indent=2))


if __name__ == "__main__":
    asyncio.run(main())
