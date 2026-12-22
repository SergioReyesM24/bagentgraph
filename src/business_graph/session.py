from __future__ import annotations

import asyncio
from collections.abc import Mapping
from dataclasses import dataclass, replace
from typing import Protocol
from uuid import uuid4

from ._engine import (
    ActionUnavailable,
    Snapshot,
    Status,
    WaitReason,
    advance,
    available_actions,
    missing_inputs,
    revise,
)
from ._events import Event, Recorder, event_page
from .fields import Data, FieldKey, FieldRef, InvalidInput, freeze_data
from .graph import Graph
from .inspection import inspect_session


class RevisionConflict(Exception):
    def __init__(self, expected: int, actual: int) -> None:
        self.expected = expected
        self.actual = actual
        super().__init__(f"Expected revision {expected}; current revision is {actual}")


@dataclass(frozen=True, slots=True)
class Actor:
    """An identity and grants supplied by the application after authentication."""

    id: str
    actions: frozenset[str] = frozenset()
    read_fields: frozenset[FieldRef] = frozenset()
    write_fields: frozenset[FieldRef] = frozenset()

    def __post_init__(self) -> None:
        object.__setattr__(self, "actions", frozenset(self.actions))
        object.__setattr__(self, "read_fields", frozenset(self.read_fields))
        object.__setattr__(self, "write_fields", frozenset(self.write_fields))


@dataclass(frozen=True, slots=True)
class SessionView:
    id: str
    revision: int
    status: Status
    node_id: str
    waiting_for: WaitReason | None
    missing_inputs: tuple[FieldKey, ...]
    actions: tuple[str, ...]
    data: Data
    diagnostic: str | None
    editable_fields: frozenset[FieldRef] = frozenset()
    visible_inputs: frozenset[FieldRef] = frozenset()
    issue_field: FieldRef | None = None


class _Storage[T](Protocol):
    async def create(self, state: T) -> None: ...
    async def read(self, session_id: str) -> T: ...
    async def save(self, state: T, expected_revision: int) -> T: ...


class _Revisioned(Protocol):
    @property
    def session_id(self) -> str: ...

    @property
    def revision(self) -> int: ...


class _Journaled(_Revisioned, Protocol):
    @property
    def history(self) -> tuple[Event, ...]: ...


async def _publish_revision[T: _Journaled](
    store: _Storage[T], state: T, expected_revision: int, actor: Actor, events: Recorder,
) -> T:
    # The storage CAS publishes the projection and journal together.
    draft = replace(state, history=state.history + events.commit(expected_revision + 1, actor.id))
    await asyncio.sleep(0)
    return await store.save(draft, expected_revision)


class MemorySessionStore[T: _Revisioned]:
    """In-memory storage for sessions sharing one asyncio event loop."""

    def __init__(self) -> None:
        self._states: dict[str, T] = {}

    async def create(self, state: T) -> None:
        if state.session_id in self._states:
            raise ValueError(f"Duplicate session: {state.session_id}")
        self._states[state.session_id] = state

    async def read(self, session_id: str) -> T:
        return self._states[session_id]

    async def save(self, state: T, expected_revision: int) -> T:
        # Keep the check and assignment together without suspension on this event loop.
        current_revision = self._states[state.session_id].revision
        _check_revision(expected_revision, current_revision)
        saved = replace(state, revision=current_revision + 1)
        self._states[state.session_id] = saved
        return saved


def _check_revision(expected: int, actual: int) -> None:
    if expected != actual:
        raise RevisionConflict(expected, actual)


class Session:
    def __init__(self, graph: Graph, session_id: str, store: _Storage[Snapshot]) -> None:
        self._graph = graph
        self._id = session_id
        self._store = store

    @property
    def id(self) -> str:
        return self._id

    @classmethod
    async def start(cls, graph: Graph, *, actor: Actor, store: _Storage[Snapshot]) -> Session:
        if graph.expansions:
            raise ValueError("Starting a graph with expansions requires ComposedSession")
        state = Snapshot(uuid4().hex, 0, graph.initial, freeze_data({}))
        events = Recorder()
        events.add("session_created")
        initial = await advance(graph, state, actor.id, events)
        initial = replace(initial, history=events.commit(0, actor.id))
        await asyncio.sleep(0)
        await store.create(initial)
        return cls(graph, state.session_id, store)

    async def observe(self, *, actor: Actor) -> SessionView:
        return self._view(await self._store.read(self._id), actor)

    async def inspect(self, *, definition: bool = False) -> dict:
        state = await self._store.read(self._id)
        return inspect_session(
            self._id, state.revision, {(): (self._graph, state)}, state.history, definition=definition
        )

    async def events(
        self, *, after: tuple[int, int] | None = None, through: int | None = None, limit: int = 50,
    ) -> dict:
        state = await self._store.read(self._id)
        return event_page(state.history, state.revision, after=after, through=through, limit=limit)

    async def provide_data(
        self, *, actor: Actor, values: Mapping[FieldKey, object], expected_revision: int
    ) -> SessionView:
        state = await self._read_current(expected_revision)
        events = Recorder()
        if self._graph.dependencies is not None:
            if state.status is not Status.WAITING:
                raise ActionUnavailable("The session is not open for edits")
            if not values or values.keys() - self._graph.input_fields:
                raise InvalidInput("Provide declared input references")
            if values.keys() - actor.write_fields:
                raise ActionUnavailable("The actor cannot write the requested fields")
            normalized = self._graph.validate_fields(values)
            events.fields(state.data, normalized)
            draft = revise(self._graph, state, normalized, events)
            if draft is state:
                return self._view(state, actor)
            updated = await advance(self._graph, draft, actor.id, events)
            return await self._publish(updated, actor, expected_revision, events)

        if state.waiting_for is not WaitReason.DATA:
            raise ActionUnavailable("The session is not waiting for data")
        node = self._graph.nodes[state.node_id]
        if not values or values.keys() - node.inputs:
            raise InvalidInput("Provide values for fields declared by the current node")
        try:
            data = freeze_data({**state.data, **values})
        except (TypeError, RecursionError) as error:
            raise InvalidInput("Session data must contain finite JSON values") from error
        events.fields(state.data, data)
        updated = await advance(self._graph, replace(state, data=data), actor.id, events)
        return await self._publish(updated, actor, expected_revision, events)

    async def perform_action(
        self, *, actor: Actor, action: str, expected_revision: int
    ) -> SessionView:
        state = await self._read_current(expected_revision)
        if action not in available_actions(self._graph, state, actor.actions):
            raise ActionUnavailable("The action is unavailable")
        events = Recorder()
        updated = await advance(self._graph, state, actor.id, events, authorized_action=action)
        return await self._publish(updated, actor, expected_revision, events)

    async def _read_current(self, expected_revision: int) -> Snapshot:
        state = await self._store.read(self._id)
        _check_revision(expected_revision, state.revision)
        return state

    async def _publish(
        self, state: Snapshot, actor: Actor, expected_revision: int, events: Recorder,
    ) -> SessionView:
        saved = await _publish_revision(self._store, state, expected_revision, actor, events)
        return self._view(saved, actor)

    def _view(self, state: Snapshot, actor: Actor) -> SessionView:
        return instance_view(self._graph, state, actor)


def instance_view(graph: Graph, state: Snapshot, actor: Actor) -> SessionView:
    missing = (
        missing_inputs(graph.nodes[state.node_id], state.data)
        if state.waiting_for is WaitReason.DATA else ()
    )
    missing = state.requested_inputs or missing
    data = state.data
    editable = visible = frozenset()
    issue_field = None
    if graph.dependencies is not None:
        visible = graph.input_fields & (actor.read_fields | actor.write_fields)
        if state.status is Status.WAITING:
            editable = graph.input_fields & actor.write_fields
        if state.diagnostic == "invalid_business_input" and len(state.requested_inputs) == 1:
            ref = state.requested_inputs[0]
            if ref in visible:
                issue_field = ref
        missing = tuple(key for key in missing if key in actor.write_fields)
        data = freeze_data({key: value for key, value in data.items() if key in actor.read_fields})
    return SessionView(
        state.session_id, state.revision, state.status, state.node_id, state.waiting_for,
        missing, available_actions(graph, state, actor.actions), data, state.diagnostic,
        editable, visible, issue_field,
    )
