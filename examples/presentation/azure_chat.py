"""Azure OpenAI Responses adapter, confined to the reference application."""

from __future__ import annotations

import asyncio
import json
import os

from openai import APIError, AsyncOpenAI

from .chat import ChatTurn, ChatUnavailable

_INSTRUCTIONS = (
    "Ayuda con la solicitud ficticia y responde en español. Descubre primero la sesión. "
    "Usa solo referencias exactas del catálogo y la revisión que devuelva la herramienta. "
    "Guarda únicamente datos que haya indicado la persona. Aclara cualquier ambigüedad. "
    "Las confirmaciones se realizan exclusivamente en el formulario. "
    "No digas que guardaste datos si la herramienta devuelve un error."
)

_REF = {
    "type": "object", "properties": {key: {"type": "string"} for key in ("key", "entity", "scope")},
    "required": ["key", "entity", "scope"], "additionalProperties": False,
}
_REVISION = {"type": "integer", "minimum": 0}
_TOOLS = [
    {
        "type": "function", "name": "discover", "strict": False,
        "description": "Consulta campos disponibles, datos requeridos, acciones y revisión.",
        "parameters": {"type": "object", "properties": {}, "additionalProperties": False},
    },
    {
        "type": "function", "name": "provide_data", "strict": False,
        "description": "Aporta en un lote valores comunicados por la persona.",
        "parameters": {
            "type": "object", "additionalProperties": False,
            "required": ["expectedRevision", "changes"],
            "properties": {
                "expectedRevision": _REVISION,
                "changes": {"type": "array", "minItems": 1, "items": {
                    "type": "object", "additionalProperties": False,
                    "required": ["ref", "value"], "properties": {"ref": _REF, "value": {}},
                }},
            },
        },
    },
    {
        "type": "function", "name": "perform_action", "strict": False,
        "description": "Solicita una acción solo si aparece habilitada en el catálogo.",
        "parameters": {
            "type": "object", "additionalProperties": False,
            "required": ["expectedRevision", "instanceId", "name"],
            "properties": {
                "expectedRevision": _REVISION,
                "instanceId": {"type": "array", "items": {"type": "string"}},
                "name": {"type": "string"},
            },
        },
    },
]


class AzureChat:
    def __init__(
        self, client: AsyncOpenAI, deployment: str, *, deadline: float = 30, max_calls: int = 6,
    ) -> None:
        self._client = client
        self._deployment = deployment
        self._deadline = deadline
        self._max_calls = max_calls

    @classmethod
    def from_environment(cls) -> AzureChat:
        required = ("AZURE_OPENAI_ENDPOINT", "AZURE_OPENAI_DEPLOYMENT", "AZURE_OPENAI_API_KEY")
        settings = {name: os.environ.get(name, "").strip() for name in required}
        missing = [name for name, value in settings.items() if not value]
        if missing:
            raise RuntimeError("Missing Azure settings: " + ", ".join(missing))
        endpoint = settings["AZURE_OPENAI_ENDPOINT"].rstrip("/")
        if not endpoint.endswith("/openai/v1"):
            endpoint += "/openai/v1"
        return cls(
            AsyncOpenAI(
                base_url=endpoint + "/", api_key=settings["AZURE_OPENAI_API_KEY"],
                max_retries=0, timeout=20,
            ),
            settings["AZURE_OPENAI_DEPLOYMENT"],
        )

    async def close(self) -> None:
        await self._client.close()

    async def reply(self, message: str, turn: ChatTurn) -> str:
        items = [{"role": "user", "content": message}]
        remaining = self._max_calls
        try:
            async with asyncio.timeout(self._deadline):
                for _ in range(self._max_calls + 1):
                    response = await self._client.responses.create(
                        model=self._deployment, instructions=_INSTRUCTIONS, input=items,
                        tools=_TOOLS, parallel_tool_calls=False, max_output_tokens=1024,
                        store=False, include=["reasoning.encrypted_content"],
                    )
                    if response.status != "completed":
                        raise ChatUnavailable("Model response did not complete")
                    calls = [item for item in response.output if item.type == "function_call"]
                    if not calls:
                        if response.output_text:
                            return response.output_text
                        raise ChatUnavailable("Empty model response")
                    if len(calls) > remaining:
                        break
                    remaining -= len(calls)
                    items.extend(response.output)
                    for call in calls:
                        result = await turn.call(call.name, call.arguments)
                        items.append({
                            "type": "function_call_output", "call_id": call.call_id,
                            "output": json.dumps(result, ensure_ascii=False),
                        })
        except (APIError, TimeoutError) as error:
            raise ChatUnavailable("Azure could not complete the turn") from error
        raise ChatUnavailable("Tool call limit reached")
