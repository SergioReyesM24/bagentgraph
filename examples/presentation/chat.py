"""Turn orchestration shared by the local demo and the Azure adapter."""

from __future__ import annotations

import json
import re
from typing import Protocol

from pydantic import ValidationError

from business_graph import ActionUnavailable, InvalidInput, RevisionConflict
from business_graph.agent_tools import AgentTools

from .commands import ActionCommand, DataCommand


class ChatUnavailable(Exception):
    """The selected model backend could not complete its turn."""


class ChatRunner(Protocol):
    async def reply(self, message: str, turn: ChatTurn) -> str: ...


class ChatTurn:
    def __init__(self, tools: AgentTools, expected_revision: int) -> None:
        self._tools = tools
        self._revision = expected_revision

    async def check_current(self) -> dict:
        current = await self._tools.discover()
        if current["revision"] != self._revision:
            raise RevisionConflict(self._revision, current["revision"])
        return current

    async def call(self, name: str, arguments: str) -> dict:
        try:
            if name == "discover":
                if json.loads(arguments) != {}:
                    raise InvalidInput("discover takes no arguments")
                return await self.check_current()
            if name == "provide_data":
                command = DataCommand.model_validate_json(arguments)
                self._require_turn_revision(command.expectedRevision)
                result = await self._tools.provide_data(
                    command.values(), expected_revision=command.expectedRevision
                )
            elif name == "perform_action":
                command = ActionCommand.model_validate_json(arguments)
                self._require_turn_revision(command.expectedRevision)
                result = await self._tools.perform_action(
                    tuple(command.instanceId), command.name, expected_revision=command.expectedRevision
                )
            else:
                raise InvalidInput("Unknown tool")
        except ActionUnavailable:
            return {"error": "operation_unavailable"}
        except (InvalidInput, ValidationError, json.JSONDecodeError):
            return {"error": "invalid_command"}
        # A conflict propagates out of the turn, so later calls cannot write.
        self._revision = result["revision"]
        return result

    def _require_turn_revision(self, revision: int) -> None:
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
