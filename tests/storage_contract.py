"""Backend-neutral acceptance checks and an isolated serialized test store."""

import asyncio
import json
from dataclasses import replace

import pytest

from business_graph.persistence import ExecutionRecord, GraphRef
from business_graph.session import RevisionConflict


def portable(record):
    return replace(record, snapshot=json.loads(json.dumps(record.snapshot)))


class SharedStore:
    def __init__(self):
        self.records = {}
        self.events = {}
        self.lock = asyncio.Lock()


class SerializedStore:
    def __init__(self, shared=None):
        self.shared = SharedStore() if shared is None else shared

    async def create(self, record, events):
        async with self.shared.lock:
            if record.id in self.shared.records:
                raise ValueError("Duplicate execution")
            await self._write(record, events)

    async def read(self, execution_id):
        return portable(self.shared.records[execution_id])

    async def commit(self, record, expected_revision, events):
        async with self.shared.lock:
            actual = self.shared.records[record.id].revision
            if actual != expected_revision:
                raise RevisionConflict(expected_revision, actual)
            await self._write(record, events)

    async def _write(self, record, events):
        prepared = (*self.shared.events.get(record.id, ()), *json.loads(json.dumps(events)))
        await self.before_publish(record, prepared)
        self.shared.records[record.id], self.shared.events[record.id] = portable(record), prepared

    async def before_publish(self, record, events):
        pass

    async def read_events(self, execution_id, *, after, through, limit):
        cursor = after if after is not None else (-1, -1)
        selected = [
            event for event in self.shared.events[execution_id]
            if cursor < (event["revision"], event["position"]) and event["revision"] <= through
        ]
        return tuple(json.loads(json.dumps(selected[:limit])))


async def exercise_store(writer, reader, exercise_failure):
    """Run a storage contract against two independently constructed clients.

    The callback attempts the supplied commit with an injected fault after events
    are prepared, and checks that the backend raised before returning.
    """
    initial = ExecutionRecord("storage-contract", 0, GraphRef("contract", "1"), {"value": 0})

    def events(revision, label):
        return ({
            "revision": revision, "position": 0, "timestamp": "2026-12-22T00:00:00Z",
            "actor": label, "type": "test_marker", "instanceId": [], "node": None,
            "target": None, "field": None, "action": None, "reason": None,
        },)

    async def history(through, *, after=None, limit=20):
        return await reader.read_events(initial.id, after=after, through=through, limit=limit)

    with pytest.raises(KeyError):
        await reader.read(initial.id)
    await writer.create(initial, events(0, "initial"))
    assert await reader.read(initial.id) == initial
    assert await history(0) == events(0, "initial")
    with pytest.raises(ValueError):
        await reader.create(initial, events(0, "duplicate"))
    assert await history(0) == events(0, "initial")

    candidates = [replace(initial, revision=1, snapshot={"value": value}) for value in (1, 2)]
    results = await asyncio.gather(
        writer.commit(candidates[0], 0, events(1, "first")),
        reader.commit(candidates[1], 0, events(1, "second")),
        return_exceptions=True,
    )
    assert results.count(None) == 1
    winner = results.index(None)
    conflict = results[1 - winner]
    assert isinstance(conflict, RevisionConflict)
    assert (conflict.expected, conflict.actual) == (0, 1)
    record = candidates[winner]
    committed = (*events(0, "initial"), *events(1, ("first", "second")[winner]))
    assert await reader.read(initial.id) == record
    assert await history(1) == committed
    failed = replace(record, revision=2, snapshot={"value": "fault"})
    await exercise_failure(failed, 1, events(2, "fault"))
    assert await reader.read(initial.id) == record
    assert await history(2) == committed

    final = replace(record, revision=2, snapshot={"value": "final"})
    await writer.commit(final, 1, events(2, "final"))
    assert await reader.read(initial.id) == final
    assert await history(1, limit=1) == committed[:1]
    assert await history(1, after=(0, 0), limit=1) == committed[1:]
    assert await history(1, after=(1, 0)) == ()
    assert await history(2, after=(1, 0)) == events(2, "final")
