"""Argument contracts shared by tool registration and dispatch."""

import re
from typing import Literal

from .fields import FieldRef, InvalidInput


def _object_schema(properties: dict) -> dict:
    return {"type": "object", "properties": properties, "required": list(properties), "additionalProperties": False}


_TEXT = {"type": "string", "pattern": r"\S"}
_REVISION = {"type": "integer", "minimum": 0}
_FIELD = _object_schema(dict.fromkeys(("key", "entity", "scope"), _TEXT))
_CHANGES = {"type": "array", "minItems": 1, "items": _object_schema({"ref": _FIELD, "value": {}})}


def arguments_match(value: object, schema: dict) -> bool:
    """Check the JSON Schema subset used by this module's argument definitions."""
    match schema.get("type"):
        case "object":
            properties = schema["properties"]
            return (isinstance(value, dict) and value.keys() == properties.keys()
                    and all(arguments_match(value[key], rule) for key, rule in properties.items()))
        case "array":
            return (isinstance(value, list) and len(value) >= schema.get("minItems", 0)
                    and all(arguments_match(item, schema["items"]) for item in value))
        case "string":
            return isinstance(value, str) and re.search(schema["pattern"], value) is not None
        case "integer":
            return type(value) is int and value >= schema["minimum"]
        case None:
            return True  # A field value is validated by its graph after dispatch.
        case _:
            raise ValueError("Unsupported tool argument schema")


def field_changes(items: list[dict]) -> dict[FieldRef, object]:
    try:
        changes = {FieldRef(**item["ref"]): item["value"] for item in items}
    except ValueError as error:
        raise InvalidInput("Invalid field reference") from error
    if len(changes) != len(items):
        raise InvalidInput("Duplicate field reference")
    return changes


def tool_definitions(mode: Literal["fixed", "composed", "explicit"]) -> dict[str, dict]:
    target = {"execution_id": _TEXT} if mode == "explicit" else {}
    action = {"name": _TEXT, "expectedRevision": _REVISION}
    if mode == "composed":
        action["instanceId"] = {"type": "array", "items": _TEXT}
    return {
        "discover": {
            "description": "Read editable fields, available actions, and the current revision.",
            "parameters": _object_schema(target),
        },
        "provide_data": {
            "description": "Supply a batch of field values at the expected revision.",
            "parameters": _object_schema({**target, "expectedRevision": _REVISION, "changes": _CHANGES}),
        },
        "perform_action": {
            "description": "Request an available action at the expected revision.",
            "parameters": _object_schema({**target, **action}),
        },
    }
