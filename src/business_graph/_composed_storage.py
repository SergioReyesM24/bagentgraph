"""Persist a composition as one versioned snapshot and event stream."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import replace
from types import MappingProxyType
from typing import TYPE_CHECKING

from ._durable_storage import _read_events
from ._events import event_page, update_node_facts
from ._snapshot_codec import (
    _array, _data, _object, _ref, _text, decode_snapshot, encode_events, snapshot_payload, validate_record,
)
from .fields import InvalidInput, freeze_data
from .graph import Graph
from .persistence import (
    EventCursor, ExecutionRecord, ExecutionStore, GraphRef, GraphVersionUnavailable, InvalidExecutionRecord,
)
from .session import _registered_graph

if TYPE_CHECKING:
    from ._composition import _Aggregate


class ComposedStorage:
    def __init__(self, store: ExecutionStore, registry: Mapping[GraphRef, Graph], ref: GraphRef) -> None:
        self.store = store
        self.registry = registry
        self.ref = ref

    def graph_ref(self, graph: Graph) -> GraphRef:
        if self.registry.get(self.ref) is graph:
            return self.ref
        for ref, registered in self.registry.items():
            if registered is graph:
                return ref
        raise GraphVersionUnavailable("Register the graph version before adding it to a durable composition")

    def _encode(self, state: _Aggregate) -> ExecutionRecord:
        recent = {path: dict(item.state.node_facts or {}) for path, item in state.instances.items()}
        update_node_facts(recent, state.history)
        instances = []
        for path, item in state.instances.items():
            ref = item.ref
            snapshot = replace(item.state, node_facts=recent.get(path, {}))
            instances.append({
                "path": list(path),
                "graph": [ref.key, ref.version] if ref else None,
                "state": snapshot_payload(snapshot),
            })
        return ExecutionRecord(state.session_id, state.revision, self.ref, {
            "kind": "composition", "data": _data(state.data), "instances": instances,
        })

    def restore(self, record: ExecutionRecord, session_id: str) -> _Aggregate:
        from ._composition import _Aggregate, _Instance

        validate_record(record, session_id)
        try:
            raw = _object(record.snapshot)
            if record.graph != self.ref or raw["kind"] != "composition":
                raise ValueError
            pairs = _array(raw["data"])
            data = freeze_data({_ref(key): value for key, value in map(_array, pairs)})
            instances = {}
            for entry in map(_object, _array(raw["instances"])):
                path = tuple(map(_text, _array(entry["path"])))
                if not all(part.strip() for part in path) or path in instances:
                    raise ValueError
                ref = None
                if len(path) == 1:
                    ref = GraphRef(*_array(entry["graph"]))
                    if not instances and ref != self.ref:
                        raise ValueError
                    graph = _registered_graph(self.registry, ref)
                elif len(path) == 3 and entry["graph"] is None:
                    parent, gate, member = path
                    expansion = instances[(parent,)].graph.expansions[gate]
                    if member not in expansion.people(data[expansion.roster]):
                        raise ValueError
                    graph = expansion.graph_for(member)
                    if graph.expansions:
                        raise ValueError
                else:
                    raise ValueError
                if graph.dependencies is None:
                    raise ValueError
                snapshot = decode_snapshot(replace(record, snapshot=entry["state"]), graph, instance_id=path)
                instances[path] = _Instance(graph, snapshot, ref)
            inputs = {key for instance in instances.values() for key in instance.graph.input_fields}
            if not instances or len(data) != len(pairs) or data.keys() - inputs:
                raise ValueError
            return _Aggregate(session_id, record.revision, data, MappingProxyType(instances))
        except (InvalidInput, KeyError, TypeError, ValueError, RecursionError):
            raise InvalidExecutionRecord("Invalid composed execution snapshot") from None

    async def create(self, state: _Aggregate) -> None:
        await self.store.create(self._encode(state), encode_events(state.history))

    async def read(self, session_id: str) -> _Aggregate:
        return self.restore(await self.store.read(session_id), session_id)

    async def save(self, state: _Aggregate, expected_revision: int) -> _Aggregate:
        saved = replace(state, revision=expected_revision + 1)
        await self.store.commit(self._encode(saved), expected_revision, encode_events(state.history))
        return saved

    async def events(
        self, state: _Aggregate, *, after: EventCursor | None, through: int | None, limit: int,
    ) -> dict:
        ceiling = event_page((), state.revision, after=after, through=through, limit=limit)["throughRevision"]
        history = await _read_events(self.store, state.session_id, after=after, through=ceiling, limit=limit + 1)
        return event_page(history, state.revision, after=after, through=ceiling, limit=limit)
