"""Turn orchestration shared by the local demo and the Azure adapter."""

from __future__ import annotations

import json
import re
from typing import Protocol

from business_graph import ActionUnavailable, InvalidInput, RevisionConflict
from business_graph.agent_tools import AgentTools, AgentToolSet


class ChatUnavailable(Exception):
    """The selected model backend could not complete its turn."""


class ChatRunner(Protocol):
    async def reply(self, message: str, turn: ChatTurn) -> str: ...


class ChatTurn:
    def __init__(self, tools: AgentTools, expected_revision: int) -> None:
        self._tools = AgentToolSet(tools)
        self._revision = expected_revision

    def definitions(self) -> list[dict]:
        return self._tools.definitions()

    async def check_current(self) -> dict:
        return self._checked_discovery(await self._tools.invoke("discover", {}))

    async def call(self, name: str, arguments: str) -> dict:
        try:
            data = json.loads(arguments)
            if name in {"provide_data", "perform_action"} and isinstance(data, dict):
                self._require_turn_revision(data.get("expectedRevision"))
            result = await self._tools.invoke(name, data)
        except ActionUnavailable:
            return {"error": "operation_unavailable"}
        except (InvalidInput, json.JSONDecodeError):
            return {"error": "invalid_command"}
        if name == "discover":
            return self._checked_discovery(result)
        # A conflict propagates out of the turn, so later calls cannot write.
        self._revision = result["revision"]
        return result

    def _checked_discovery(self, result: dict) -> dict:
        if result["revision"] != self._revision:
            raise RevisionConflict(self._revision, result["revision"])
        return result

    def _require_turn_revision(self, revision: object) -> None:
        if revision != self._revision:
            raise InvalidInput("Use the revision returned by the latest tool")


class DemoChat:
    """Small deterministic interpreter for the scripted insurance example."""

    async def reply(self, message: str, turn: ChatTurn) -> str:
        current = await turn.call("discover", "{}")
        fields = current["fields"]
        date = re.search(r"\b\d{4}-\d{2}-\d{2}\b", message)
        if "confirm" in message.casefold():
            return "Confirma la cotización desde el formulario."
        area = re.search(r"\b(\d+)\s*(?:m²|m2|metros cuadrados)(?!\w)", message, re.IGNORECASE)
        if date or area:
            selected = "date" if date else "number"
            matches = [field for field in fields if field["type"] == selected]
            if len(matches) != 1:
                return "¿A qué dato del formulario te refieres?"
            result = await turn.call("provide_data", json.dumps({
                "expectedRevision": current["revision"],
                "changes": [{"ref": matches[0]["ref"], "value": date.group() if date else int(area.group(1))}],
            }))
            if "error" in result:
                return "No pude guardar el dato. Revisa su formato."
            return "He guardado el dato en el formulario."
        birth = next((field for field in fields if field["type"] == "date"), None)
        if birth and birth.get("value"):
            return f"La fecha guardada en el formulario es {birth['value']}."
        return "Puedes indicarme una superficie en m² o la fecha de nacimiento con el formato AAAA-MM-DD."
