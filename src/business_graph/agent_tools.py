"""Provider-independent tools for authorized graph execution."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Protocol, TypedDict

from ._composition import ComposedSession, ComposedView, InstanceId
from ._engine import ActionUnavailable
from .fields import FieldRef, InvalidInput
from .presentation import Presentation, present
from .session import Actor, Session, SessionView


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

    def __init__(self, access: ExecutionAccess, actor: Actor) -> None:
        self._access = access
        self._actor = actor

    async def list_targets(self) -> ExecutionCatalog:
        return await self._access.catalog(actor=self._actor)

    async def start(self, graph_id: str) -> dict:
        self._require_id(graph_id)
        execution = await self._access.start(graph_id, actor=self._actor)
        if execution is None:
            raise ActionUnavailable("Graph is unavailable")
        return await self._bind(execution).discover()

    async def discover(self, execution_id: str) -> dict:
        tools = await self._resolve(execution_id)
        return await tools.discover()

    async def provide_data(
        self, execution_id: str, changes: Mapping[FieldRef, object], *, expected_revision: int,
    ) -> dict:
        tools = await self._resolve(execution_id)
        return await tools.provide_data(changes, expected_revision=expected_revision)

    async def perform_action(self, execution_id: str, name: str, *, expected_revision: int) -> dict:
        tools = await self._resolve(execution_id)
        return await tools.perform_action((), name, expected_revision=expected_revision)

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
