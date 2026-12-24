"""Provider-independent tools for authorized graph execution."""

from __future__ import annotations

from asyncio import CancelledError, current_task
from collections.abc import Callable, Iterator, Mapping
from contextlib import contextmanager
from copy import deepcopy
from dataclasses import dataclass
from datetime import datetime, timezone
import re
from time import monotonic
from typing import Protocol, TypedDict
from uuid import uuid4

from ._composition import ComposedSession, ComposedView, InstanceId
from ._engine import ActionUnavailable
from ._events import ToolOperation, tool_operation
from .fields import FieldRef, InvalidInput
from .presentation import Presentation, present
from .session import Actor, RevisionConflict, Session, SessionView


class GraphTarget(TypedDict):
    id: str
    label: str


class ExecutionTarget(TypedDict):
    id: str
    graphId: str


class ExecutionCatalog(TypedDict):
    graphs: list[GraphTarget]
    executions: list[ExecutionTarget]


@dataclass(frozen=True, slots=True)
class Execution:
    session: Session
    presentation: Presentation


@dataclass(frozen=True, slots=True)
class ToolActivity:
    """Metadata for an authorized attempt, without tool arguments or data values."""

    operation_id: str
    execution_id: str
    actor: str
    tool: str
    outcome: str
    timestamp: str
    duration_ms: int
    fields: tuple[FieldRef, ...] = ()
    expected_revision: int | None = None
    published_revision: int | None = None
    actual_revision: int | None = None


class ExecutionAccess(Protocol):
    """Application-owned discovery and access checks for independent sessions.

    Check permissions on every call. Return None for absent or inaccessible
    targets. An unauthorized start must leave the application state untouched.
    """

    async def catalog(self, *, actor: Actor) -> ExecutionCatalog: ...
    async def start(self, graph_id: str, *, actor: Actor) -> Execution | None: ...
    async def resolve(self, execution_id: str, *, actor: Actor) -> Execution | None: ...


class ExecutionTools:
    """Operate independent sessions with an actor supplied by the application."""

    def __init__(
        self, access: ExecutionAccess, actor: Actor, *, activity_sink: Callable[[ToolActivity], None] | None = None,
    ) -> None:
        self._access = access
        self._actor = actor
        self._activity_sink = activity_sink

    async def list_targets(self) -> ExecutionCatalog:
        return await self._access.catalog(actor=self._actor)

    async def start(self, graph_id: str) -> dict:
        self._require_id(graph_id)
        with self._trace("start", None):
            execution = await self._access.start(graph_id, actor=self._actor)
            if execution is None:
                raise ActionUnavailable("Graph is unavailable")
            return await self._bind(execution).discover()

    async def discover(self, execution_id: str) -> dict:
        tools = await self._resolve(execution_id)
        with self._trace("discover", execution_id):
            return await tools.discover()

    async def provide_data(
        self, execution_id: str, changes: Mapping[FieldRef, object], *, expected_revision: int,
    ) -> dict:
        tools = await self._resolve(execution_id)
        fields = (
            tuple(ref for ref in changes if isinstance(ref, FieldRef) and ref in self._actor.write_fields)
            if self._activity_sink is not None and isinstance(changes, Mapping) else ()
        )
        with self._trace("provide_data", execution_id, expected_revision, fields):
            return await tools.provide_data(changes, expected_revision=expected_revision)

    async def perform_action(self, execution_id: str, name: str, *, expected_revision: int) -> dict:
        tools = await self._resolve(execution_id)
        with self._trace("perform_action", execution_id, expected_revision):
            return await tools.perform_action((), name, expected_revision=expected_revision)

    @contextmanager
    def _trace(
        self, tool: str, execution_id: str | None, expected_revision: int | None = None,
        fields: tuple[FieldRef, ...] = (),
    ) -> Iterator[None]:
        sink = self._activity_sink
        if sink is None:
            yield
            return

        operation = ToolOperation(uuid4().hex, self._actor.id, tool, current_task(), execution_id)
        timestamp = datetime.now(timezone.utc).isoformat()
        start = monotonic()
        actual = None
        token = tool_operation.set(operation)
        try:
            yield
        except RevisionConflict as error:
            outcome, actual = "conflict", error.actual
            raise
        except (InvalidInput, ActionUnavailable):
            outcome = "rejected"
            raise
        except CancelledError:
            outcome = "cancelled"
            raise
        except BaseException:
            outcome = "uncertain" if operation.attempted and operation.published_revision is None else "error"
            raise
        else:
            outcome = (
                "read" if tool == "discover" else
                "committed" if operation.published_revision is not None else "no_change"
            )
        finally:
            tool_operation.reset(token)
            if operation.execution_id is not None:
                observed = ToolActivity(
                    operation.id, operation.execution_id, operation.actor, tool, outcome, timestamp,
                    round((monotonic() - start) * 1000), fields,
                    expected_revision if type(expected_revision) is int and expected_revision >= 0 else None,
                    operation.published_revision, actual,
                )
                try:
                    sink(observed)
                except (Exception, CancelledError):
                    # The optional observer cannot change a tool's outcome.
                    pass

    async def _resolve(self, execution_id: str) -> AgentTools:
        self._require_id(execution_id)
        execution = await self._access.resolve(execution_id, actor=self._actor)
        if execution is None or execution.session.id != execution_id:
            raise ActionUnavailable("Execution is unavailable")
        return self._bind(execution)

    def _bind(self, execution: Execution) -> AgentTools:
        return AgentTools(execution.session, self._actor, execution.presentation)

    @staticmethod
    def _require_id(value: str) -> None:
        if not isinstance(value, str) or not value.strip():
            raise InvalidInput("Provide a nonempty target identifier")


class AgentTools:
    def __init__(
        self, session: Session | ComposedSession, actor: Actor, presentation: Presentation,
    ) -> None:
        self._session = session
        self._actor = actor
        self._presentation = presentation

    async def discover(self) -> dict:
        return self._catalog(await self._session.observe(actor=self._actor))

    async def provide_data(self, changes: Mapping[FieldRef, object], *, expected_revision: int) -> dict:
        self._check_revision_input(expected_revision)
        if not changes or any(not isinstance(ref, FieldRef) for ref in changes):
            raise InvalidInput("Provide semantic field references")
        view = await self._session.provide_data(
            actor=self._actor, values=changes, expected_revision=expected_revision
        )
        return self._catalog(view)

    async def perform_action(
        self, instance_id: InstanceId, name: str, *, expected_revision: int,
    ) -> dict:
        self._check_revision_input(expected_revision)
        if not isinstance(instance_id, tuple) or any(
            not isinstance(part, str) or not part.strip() for part in instance_id
        ) or not isinstance(name, str) or not name.strip():
            raise InvalidInput("Provide an instance path and action name")
        if isinstance(self._session, ComposedSession):
            view = await self._session.perform_action(
                actor=self._actor, instance_id=instance_id, action=name,
                expected_revision=expected_revision,
            )
        else:
            if instance_id:
                raise InvalidInput("Use the empty instance path for a simple session")
            view = await self._session.perform_action(
                actor=self._actor, action=name, expected_revision=expected_revision
            )
        return self._catalog(view)

    @staticmethod
    def _check_revision_input(revision: int) -> None:
        if type(revision) is not int or revision < 0:
            raise InvalidInput("Provide a nonnegative expected revision")

    def _catalog(self, view: SessionView | ComposedView) -> dict:
        result = present(view, self._presentation)
        fields = [
            {key: value for key, value in item.items() if key not in {"instanceId", "editable"}}
            for group in result["groups"] for item in group["fields"] if item["editable"]
        ]
        return {
            "sessionId": result["sessionId"], "revision": result["revision"],
            "status": result["status"], "instances": result["instances"],
            "fields": fields, "actions": result["actions"], "issues": result["issues"],
        }


def _object_schema(properties: dict) -> dict:
    return {"type": "object", "properties": properties, "required": list(properties), "additionalProperties": False}


_TEXT = {"type": "string", "pattern": r"\S"}
_REVISION = {"type": "integer", "minimum": 0}
_FIELD = _object_schema(dict.fromkeys(("key", "entity", "scope"), _TEXT))
_CHANGES = {"type": "array", "minItems": 1, "items": _object_schema({"ref": _FIELD, "value": {}})}


def _arguments_match(value: object, schema: dict) -> bool:
    """Check the JSON Schema subset used by this module's argument definitions."""
    match schema.get("type"):
        case "object":
            properties = schema["properties"]
            return (isinstance(value, dict) and value.keys() == properties.keys()
                    and all(_arguments_match(value[key], rule) for key, rule in properties.items()))
        case "array":
            return (isinstance(value, list) and len(value) >= schema.get("minItems", 0)
                    and all(_arguments_match(item, schema["items"]) for item in value))
        case "string":
            return isinstance(value, str) and re.search(schema["pattern"], value) is not None
        case "integer":
            return type(value) is int and value >= schema["minimum"]
        case None:
            return True  # A field value is validated by its graph after dispatch.
        case _:
            raise ValueError("Unsupported tool argument schema")


def _field_changes(items: list[dict]) -> dict[FieldRef, object]:
    try:
        changes = {FieldRef(**item["ref"]): item["value"] for item in items}
    except ValueError as error:
        raise InvalidInput("Invalid field reference") from error
    if len(changes) != len(items):
        raise InvalidInput("Duplicate field reference")
    return changes


class AgentToolSet:
    """Register and dispatch the three common tools without a provider SDK."""

    def __init__(self, tools: AgentTools | ExecutionTools) -> None:
        self._tools = tools
        target = {"execution_id": _TEXT} if isinstance(tools, ExecutionTools) else {}
        action = {"name": _TEXT, "expectedRevision": _REVISION}
        if isinstance(tools, AgentTools) and isinstance(tools._session, ComposedSession):
            action["instanceId"] = {"type": "array", "items": _TEXT}
        self._definitions = {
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

    @classmethod
    def for_session(
        cls, session: Session | ComposedSession, *, actor: Actor, presentation: Presentation,
    ) -> AgentToolSet:
        return cls(AgentTools(session, actor, presentation))

    @classmethod
    def for_executions(
        cls, access: ExecutionAccess, *, actor: Actor, activity_sink: Callable[[ToolActivity], None] | None = None,
    ) -> AgentToolSet:
        return cls(ExecutionTools(access, actor, activity_sink=activity_sink))

    def definitions(self) -> list[dict]:
        """Return provider-neutral function definitions with JSON Schema parameters."""
        return [{"name": name, **deepcopy(definition)} for name, definition in self._definitions.items()]

    async def invoke(self, name: str, arguments: dict) -> dict:
        """Dispatch one decoded JSON argument object under the configured actor."""
        definition = self._definitions.get(name)
        if definition is None:
            raise InvalidInput("Unknown tool")
        if not _arguments_match(arguments, definition["parameters"]):
            raise InvalidInput("Arguments do not match the tool definition")

        tools = self._tools
        if isinstance(tools, ExecutionTools):
            execution_id = arguments["execution_id"]
            if name == "discover":
                return await tools.discover(execution_id)
            if name == "provide_data":
                return await tools.provide_data(
                    execution_id, _field_changes(arguments["changes"]), expected_revision=arguments["expectedRevision"],
                )
            return await tools.perform_action(
                execution_id, arguments["name"], expected_revision=arguments["expectedRevision"],
            )

        if name == "discover":
            return await tools.discover()
        if name == "provide_data":
            return await tools.provide_data(
                _field_changes(arguments["changes"]), expected_revision=arguments["expectedRevision"],
            )
        return await tools.perform_action(
            tuple(arguments.get("instanceId", ())), arguments["name"], expected_revision=arguments["expectedRevision"],
        )
