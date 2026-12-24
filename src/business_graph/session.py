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
from ._events import Event, Recorder, claim_operation, event_page
from ._snapshot_codec import decode_event, decode_snapshot, encode_events, encode_snapshot, validate_record
from .fields import Data, FieldKey, FieldRef, InvalidInput, field_identity, freeze_data
from .graph import Graph
from .inspection import inspect_session
from .persistence import (
    EventCursor, ExecutionRecord, ExecutionStore, GraphRef, GraphVersionUnavailable,
    InvalidExecutionRecord,
)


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
    events.publishing()
    saved = await store.save(draft, expected_revision)
    events.published(saved.revision)
    return saved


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


def _registered_graph(registry: Mapping[GraphRef, Graph], ref: GraphRef) -> Graph:
    try:
        return registry[ref]
    except KeyError:
        raise GraphVersionUnavailable(f"Graph {ref.key!r} version {ref.version!r} is unavailable") from None


class _DurableStorage:
    def __init__(self, store: ExecutionStore, graph: Graph, ref: GraphRef) -> None:
        self.store = store
        self.graph = graph
        self.ref = ref

    def restore(self, record: ExecutionRecord, session_id: str) -> Snapshot:
        validate_record(record, session_id)
        if record.graph != self.ref:
            raise InvalidExecutionRecord("Stored graph identity changed for the execution")
        return decode_snapshot(record, self.graph)

    async def create(self, state: Snapshot) -> None:
        await self.store.create(encode_snapshot(state, self.ref), encode_events(state.history))

    async def read(self, session_id: str) -> Snapshot:
        return self.restore(await self.store.read(session_id), session_id)

    async def save(self, state: Snapshot, expected_revision: int) -> Snapshot:
        saved = replace(state, revision=expected_revision + 1, history=())
        await self.store.commit(encode_snapshot(saved, self.ref), expected_revision, encode_events(state.history))
        return saved

    async def events(
        self, session_id: str, *, after: EventCursor | None, through: int, limit: int,
    ) -> tuple[Event, ...]:
        records = await self.store.read_events(session_id, after=after, through=through, limit=limit)
        events = tuple(map(decode_event, records))
        previous = after or (-1, -1)
        for event in events:
            key = event.revision, event.position
            if key <= previous or event.revision > through:
                raise InvalidExecutionRecord("Stored events are outside the requested range")
            previous = key
        if len(events) > limit:
            raise InvalidExecutionRecord("Store returned too many events")
        return events


class Session:
    def __init__(self, graph: Graph, session_id: str, store: _Storage[Snapshot]) -> None:
        self._graph = graph
        self._id = session_id
        self._store = store

    @property
    def id(self) -> str:
        return self._id

    @property
    def graph_ref(self) -> GraphRef | None:
        return self._store.ref if isinstance(self._store, _DurableStorage) else None

    @classmethod
    async def start(cls, graph: Graph, *, actor: Actor, store: _Storage[Snapshot]) -> Session:
        if graph.expansions:
            raise ValueError("Starting a graph with expansions requires ComposedSession")
        state = Snapshot(uuid4().hex, 0, graph.initial, freeze_data({}))
        events = Recorder(claim_operation("start", actor.id, state.session_id))
        events.add("session_created")
        initial = await advance(graph, state, actor.id, events)
        initial = replace(initial, history=events.commit(0, actor.id))
        await asyncio.sleep(0)
        events.publishing()
        await store.create(initial)
        events.published(0)
        return cls(graph, state.session_id, store)

    @classmethod
    async def start_durable(
        cls, ref: GraphRef, *, registry: Mapping[GraphRef, Graph], actor: Actor, store: ExecutionStore,
    ) -> Session:
        graph = _registered_graph(registry, ref)
        return await cls.start(graph, actor=actor, store=_DurableStorage(store, graph, ref))

    @classmethod
    async def reopen(
        cls, execution_id: str, *, registry: Mapping[GraphRef, Graph], store: ExecutionStore,
    ) -> Session:
        record = await store.read(execution_id)
        validate_record(record, execution_id)
        graph = _registered_graph(registry, record.graph)
        if graph.expansions:
            raise InvalidExecutionRecord("Durable sessions require an independent graph")
        adapter = _DurableStorage(store, graph, record.graph)
        adapter.restore(record, execution_id)
        return cls(graph, execution_id, adapter)

    async def observe(self, *, actor: Actor) -> SessionView:
        return self._view(await self._store.read(self._id), actor)

    async def observe_with_graph(self, *, actor: Actor) -> tuple[SessionView, dict]:
        """Return the visible state and graph from one snapshot without loading history."""
        state = await self._store.read(self._id)
        view = self._view(state, actor)
        diagram = inspect_session(self._id, state.revision, {(): (self._graph, state)}, ())
        allowed = [field_identity(ref) for ref in actor.read_fields]
        for instance in diagram["instances"]:
            for node in instance["nodes"]:
                for direction in ("reads", "writes"):
                    node[direction] = [ref for ref in node[direction] if ref in allowed]
            for transition in instance["transitions"]:
                transition["reads"] = [ref for ref in transition["reads"] if ref in allowed]
        return view, diagram

    async def inspect(self, *, definition: bool = False) -> dict:
        state = await self._store.read(self._id)
        history = state.history
        if isinstance(self._store, _DurableStorage) and not definition:
            items = []
            after = None
            while page := await self._store.events(self._id, after=after, through=state.revision, limit=250):
                items.extend(page)
                after = (page[-1].revision, page[-1].position)
            history = tuple(items)
        return inspect_session(
            self._id, state.revision, {(): (self._graph, state)}, history, definition=definition
        )

    async def events(
        self, *, after: tuple[int, int] | None = None, through: int | None = None, limit: int = 50,
    ) -> dict:
        state = await self._store.read(self._id)
        if isinstance(self._store, _DurableStorage):
            ceiling = event_page((), state.revision, after=after, through=through, limit=limit)["throughRevision"]
            history = await self._store.events(self._id, after=after, through=ceiling, limit=limit + 1)
            return event_page(history, state.revision, after=after, through=ceiling, limit=limit)
        return event_page(state.history, state.revision, after=after, through=through, limit=limit)

    async def provide_data(
        self, *, actor: Actor, values: Mapping[FieldKey, object], expected_revision: int
    ) -> SessionView:
        state = await self._read_current(expected_revision)
        events = Recorder(claim_operation("provide_data", actor.id, self._id))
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
        events = Recorder(claim_operation("perform_action", actor.id, self._id))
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
