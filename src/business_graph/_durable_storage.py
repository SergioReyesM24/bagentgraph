from __future__ import annotations

from dataclasses import replace
from types import MappingProxyType

from ._engine import Snapshot
from ._events import Event, update_node_facts
from ._snapshot_codec import decode_event, decode_snapshot, encode_events, encode_snapshot, validate_record
from .graph import Graph
from .persistence import EventCursor, ExecutionRecord, ExecutionStore, GraphRef, InvalidExecutionRecord


class DurableStorage:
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
        recent = {}
        update_node_facts(recent, state.history)
        initial = replace(state, node_facts=MappingProxyType(recent.get((), {})))
        await self.store.create(encode_snapshot(initial, self.ref), encode_events(state.history))

    async def read(self, session_id: str) -> Snapshot:
        return self.restore(await self.store.read(session_id), session_id)

    async def save(self, state: Snapshot, expected_revision: int) -> Snapshot:
        facts = state.node_facts
        if facts is None:
            facts = await read_node_facts(self.store, state.session_id, through=expected_revision)
        recent = {(): dict(facts)}
        update_node_facts(recent, state.history)
        saved = replace(state, revision=expected_revision + 1, history=(),
                        node_facts=MappingProxyType(recent.get((), {})))
        await self.store.commit(encode_snapshot(saved, self.ref), expected_revision, encode_events(state.history))
        return saved

    async def with_node_facts(self, state: Snapshot) -> Snapshot:
        if state.node_facts is not None:
            return state
        facts = await read_node_facts(self.store, state.session_id, through=state.revision)
        return replace(state, node_facts=MappingProxyType(facts))

    async def events(
        self, session_id: str, *, after: EventCursor | None, through: int, limit: int,
    ) -> tuple[Event, ...]:
        return await _read_events(self.store, session_id, after=after, through=through, limit=limit)


async def read_node_facts(store: ExecutionStore, session_id: str, *, through: int) -> dict[str, str]:
    """Reduce historical events for snapshots that predate the node facts summary."""
    recent = {}
    after = None
    while page := await _read_events(store, session_id, after=after, through=through, limit=250):
        update_node_facts(recent, page)
        after = (page[-1].revision, page[-1].position)
    return recent.get((), {})


async def _read_events(
    store: ExecutionStore, session_id: str, *, after: EventCursor | None, through: int, limit: int,
) -> tuple[Event, ...]:
    records = await store.read_events(session_id, after=after, through=through, limit=limit)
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
