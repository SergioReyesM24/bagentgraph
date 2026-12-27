from __future__ import annotations

import asyncio
from collections.abc import Mapping
from dataclasses import dataclass, replace
from types import MappingProxyType
from uuid import uuid4

from ._composed_storage import ComposedStorage
from ._engine import (
    ActionUnavailable, Snapshot, Status, WaitReason, advance, available_actions, revise, rewind,
)
from ._events import Event, Recorder, event_page
from ._snapshot_codec import validate_record
from ._telemetry import traced
from .fields import Data, Field, FieldRef, InvalidInput, changed_fields, freeze_data
from .graph import Graph
from .inspection import inspect_session
from .persistence import ExecutionStore, GraphRef
from .session import Actor, SessionView, _Storage, _check_revision, _publish_revision, _registered_graph, instance_view

type InstanceId = tuple[str, ...]


@dataclass(frozen=True, slots=True)
class ComposedView:
    id: str
    revision: int
    status: Status
    data: Data
    missing_inputs: tuple[FieldRef, ...]
    instances: Mapping[InstanceId, SessionView]
    editable_fields: frozenset[FieldRef] = frozenset()


@dataclass(frozen=True, slots=True)
class _Instance:
    graph: Graph
    state: Snapshot
    ref: GraphRef | None = None


@dataclass(frozen=True, slots=True)
class _Aggregate:
    session_id: str
    revision: int
    data: Data
    instances: Mapping[InstanceId, _Instance]
    history: tuple[Event, ...] = ()

    @property
    def status(self) -> Status:
        statuses = {instance.state.status for instance in self.instances.values()}
        if Status.WAITING in statuses:
            return Status.WAITING
        return Status.FAILED if Status.FAILED in statuses else Status.COMPLETED

    def view(self, actor: Actor) -> ComposedView:
        views = {
            key: instance_view(instance.graph, replace(instance.state, revision=self.revision), actor)
            for key, instance in self.instances.items()
        }
        missing = tuple(dict.fromkeys(key for view in views.values() for key in view.missing_inputs))
        status = self.status
        editable = frozenset(
            key for instance in self.instances.values() for key in instance.graph.input_fields
            if key in actor.write_fields and status is Status.WAITING
        )
        return ComposedView(
            self.session_id, self.revision, status,
            freeze_data({key: value for key, value in self.data.items() if key in actor.read_fields}),
            missing, MappingProxyType(views), editable,
        )


def _inputs(data: Data, graph: Graph) -> Data:
    return freeze_data({key: value for key, value in data.items() if key in graph.input_fields})


class _Draft:
    """Reconcile active instances on private state before publishing the session."""

    def __init__(self, base: _Aggregate) -> None:
        self.base = base
        self.events = Recorder()
        self.data = base.data
        self.available = dict(base.instances)
        self.active: dict[InstanceId, _Instance] = {}
        self.fields: dict[FieldRef, Field] = {}
        for instance in self.available.values():
            self._register_fields(instance.graph)

    def _register_fields(self, graph: Graph) -> None:
        for ref in graph.input_fields:
            field = graph.fields[ref.key]
            if self.fields.setdefault(ref, field) is not field:
                raise InvalidInput(f"Incompatible shared field: {ref}")
        for expansion in graph.expansions.values():
            if expansion.roster in self.data:
                expansion.people(self.data[expansion.roster])

    def add(self, key: InstanceId, graph: Graph, ref: GraphRef | None = None) -> None:
        if graph.dependencies is None:
            raise InvalidInput("Composition requires graphs with semantic fields")
        if key in self.available:
            raise InvalidInput("Duplicate graph instance")
        self._register_fields(graph)
        state = Snapshot(
            self.base.session_id, self.base.revision, graph.initial, freeze_data({}), instance_id=key
        )
        self.available[key] = _Instance(graph, state, ref)
        self.events.add("instance_added", key)

    def supply(self, actor: Actor, values: Mapping[FieldRef, object]) -> bool:
        if not values or values.keys() - self.fields.keys():
            raise InvalidInput("Provide declared input references")
        if values.keys() - actor.write_fields:
            raise ActionUnavailable("The actor cannot write the requested fields")
        try:
            updates = freeze_data({key: self.fields[key].validate(value) for key, value in values.items()})
        except (TypeError, ValueError, RecursionError) as error:
            raise InvalidInput("Invalid value for a declared field") from error
        if not changed_fields(self.data, updates):
            return False
        next_data = freeze_data({**self.data, **updates})
        for instance in self.available.values():
            for expansion in instance.graph.expansions.values():
                if expansion.roster in updates:
                    expansion.people(next_data[expansion.roster])
        self.events.fields(self.data, updates)
        self.data = next_data
        return True

    async def settle(
        self, actor: Actor, target: InstanceId | None = None, action: str | None = None,
    ) -> _Aggregate:
        for key in tuple(self.available):
            if len(key) == 1:
                await self._settle_instance(key, actor, target, action)
        for retired in self.base.instances:
            if retired not in self.active:
                self.events.add("instance_removed", retired)
        active_fields = {ref for instance in self.active.values() for ref in instance.graph.input_fields}
        return replace(
            self.base, instances=MappingProxyType(self.active),
            data=freeze_data({key: value for key, value in self.data.items() if key in active_fields}),
        )

    async def _settle_instance(
        self, key: InstanceId, actor: Actor, target: InstanceId | None, action: str | None,
    ) -> Snapshot:
        instance = self.available[key]
        graph, previous = instance.graph, instance.state
        inputs = _inputs(self.data, graph)
        state = revise(graph, previous, inputs, self.events)
        action_here = action if key == target else None
        action_node = previous.node_id if action_here is not None else None
        if graph.expansions and state is previous:
            state = rewind(graph, state, inputs)
        if state is previous and previous.waiting_for is not None and action_here is None:
            self.active[key] = instance
            return previous
        if state is previous and previous.status is not Status.WAITING:
            self.active[key] = instance
            return previous

        # Reserve the entry to keep the parent before its children in the public view.
        self.active[key] = instance
        ready: set[str] = set()
        while True:
            state = await advance(
                graph, state, actor.id, self.events, authorized_action=action_here, action_node=action_node,
                ready_expansions=frozenset(ready),
            )
            if state.waiting_for is not WaitReason.CHILDREN:
                break
            gate = state.node_id
            if action_node in state.path:
                action_here = None
            children = await self._settle_children(key, gate, graph, actor, target, action)
            old_children = {
                child for child in self.base.instances if len(child) == len(key) + 2
                and child[:-1] == (*key, gate)
            }
            complete = all(child.status is Status.COMPLETED for child in children.values())
            if gate in previous.path and (not complete or old_children != children.keys()):
                # Previously confirmed downstream steps must be checked again after a group changes.
                invalidated = graph.reachable_from(gate) - {gate}
                for node in state.results:
                    if node in invalidated:
                        self.events.add("node_invalidated", key, node=node, reason="group_changed")
                state = replace(state, results=MappingProxyType({
                    node: result for node, result in state.results.items() if node not in invalidated
                }))
            if not complete:
                break
            ready.add(gate)

        self.active[key] = replace(instance, state=state)
        return state

    async def _settle_children(
        self, parent: InstanceId, gate: str, graph: Graph, actor: Actor,
        target: InstanceId | None, action: str | None,
    ) -> dict[InstanceId, Snapshot]:
        expansion = graph.expansions[gate]
        people = expansion.people(self.data[expansion.roster])
        members = [(*parent, gate, person) for person in people]
        for key in members:
            if key not in self.available:
                child = expansion.graph_for(key[-1])
                # This phase expands a parent into leaf graphs. Recursive templates need
                # explicit termination rules and are checked before running any child.
                if child.expansions:
                    raise InvalidInput("An insured child must be a leaf graph")
                self.add(key, child)
        return {
            key: await self._settle_instance(key, actor, target, action) for key in members
        }


class ComposedSession:
    """Run semantic graph instances with shared inputs and one session revision."""

    def __init__(self, session_id: str, store: _Storage[_Aggregate]) -> None:
        self._id = session_id
        self._store = store

    @property
    def id(self) -> str:
        return self._id

    @classmethod
    async def start_durable(
        cls, ref: GraphRef, *, instance_id: str, registry: Mapping[GraphRef, Graph],
        actor: Actor, store: ExecutionStore,
    ) -> ComposedSession:
        return await cls.start(
            _registered_graph(registry, ref), instance_id=instance_id, actor=actor,
            store=ComposedStorage(store, registry, ref),
        )

    @classmethod
    @traced("bagentgraph.composed_session.reopen")
    async def reopen(
        cls, execution_id: str, *, registry: Mapping[GraphRef, Graph], store: ExecutionStore,
    ) -> ComposedSession:
        record = await store.read(execution_id)
        validate_record(record, execution_id)
        adapter = ComposedStorage(store, registry, record.graph)
        adapter.restore(record, execution_id)
        return cls(execution_id, adapter)

    @classmethod
    @traced("bagentgraph.composed_session.start")
    async def start(
        cls, graph: Graph, *, instance_id: str, actor: Actor, store: _Storage[_Aggregate],
    ) -> ComposedSession:
        session_id = uuid4().hex
        initial = _Aggregate(session_id, 0, freeze_data({}), MappingProxyType({}))
        draft = _Draft(initial)
        draft.events.add("session_created")
        ref = store.graph_ref(graph) if isinstance(store, ComposedStorage) else None
        draft.add(cls._root_key(instance_id), graph, ref)
        settled = await draft.settle(actor)
        settled = replace(settled, history=draft.events.commit(0, actor.id))
        await asyncio.sleep(0)
        await store.create(settled)
        return cls(session_id, store)

    @staticmethod
    def _root_key(instance_id: str) -> InstanceId:
        if not isinstance(instance_id, str) or not instance_id.strip():
            raise InvalidInput("Graph instance identifiers must be nonempty strings")
        return (instance_id,)

    @traced("bagentgraph.composed_session.observe")
    async def observe(self, *, actor: Actor) -> ComposedView:
        return (await self._store.read(self._id)).view(actor)

    async def inspect(self, *, definition: bool = False) -> dict:
        state = await self._store.read(self._id)
        instances = {key: (item.graph, item.state) for key, item in state.instances.items()}
        return inspect_session(self._id, state.revision, instances, state.history, definition=definition)

    async def events(
        self, *, after: tuple[int, int] | None = None, through: int | None = None, limit: int = 50,
    ) -> dict:
        state = await self._store.read(self._id)
        if isinstance(self._store, ComposedStorage):
            return await self._store.events(state, after=after, through=through, limit=limit)
        return event_page(state.history, state.revision, after=after, through=through, limit=limit)

    @traced("bagentgraph.composed_session.add_graph")
    async def add_graph(
        self, graph: Graph, *, instance_id: str, actor: Actor, expected_revision: int,
    ) -> ComposedView:
        draft = await self._edit(expected_revision)
        ref = self._store.graph_ref(graph) if isinstance(self._store, ComposedStorage) else None
        draft.add(self._root_key(instance_id), graph, ref)
        return await self._publish(await draft.settle(actor), actor, expected_revision, draft.events)

    @traced("bagentgraph.composed_session.provide_data")
    async def provide_data(
        self, *, actor: Actor, values: Mapping[FieldRef, object], expected_revision: int,
    ) -> ComposedView:
        draft = await self._edit(expected_revision)
        if not draft.supply(actor, values):
            return draft.base.view(actor)
        return await self._publish(await draft.settle(actor), actor, expected_revision, draft.events)

    @traced("bagentgraph.composed_session.perform_action")
    async def perform_action(
        self, *, actor: Actor, instance_id: InstanceId, action: str, expected_revision: int,
    ) -> ComposedView:
        draft = await self._edit(expected_revision)
        instance = draft.available.get(instance_id)
        if instance is None or action not in available_actions(instance.graph, instance.state, actor.actions):
            raise ActionUnavailable("The action is unavailable for this instance")
        updated = await draft.settle(actor, instance_id, action)
        return await self._publish(updated, actor, expected_revision, draft.events)

    async def _edit(self, expected_revision: int) -> _Draft:
        current = await self._store.read(self._id)
        _check_revision(expected_revision, current.revision)
        if current.status is not Status.WAITING:
            raise ActionUnavailable("The session is not open for edits")
        return _Draft(current)

    async def _publish(
        self, state: _Aggregate, actor: Actor, expected_revision: int, events: Recorder,
    ) -> ComposedView:
        return (await _publish_revision(self._store, state, expected_revision, actor, events)).view(actor)
