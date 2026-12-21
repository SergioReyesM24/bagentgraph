"""Domain events assembled on a private operation and framed at publication."""

from bisect import bisect_right
from dataclasses import dataclass
from datetime import datetime, timezone

from .fields import Data, FieldKey, InvalidInput, changed_fields, field_identity


@dataclass(frozen=True, slots=True)
class Fact:
    type: str
    instance: tuple[str, ...] = ()
    node: str | None = None
    target: str | None = None
    field: FieldKey | None = None
    action: str | None = None
    reason: str | None = None


@dataclass(frozen=True, slots=True)
class Event:
    revision: int
    position: int
    timestamp: str
    actor: str
    fact: Fact


class Recorder:
    def __init__(self) -> None:
        self._facts: list[Fact] = []

    def add(
        self, kind: str, instance: tuple[str, ...] = (), *, node: str | None = None,
        target: str | None = None, field: FieldKey | None = None, action: str | None = None,
        reason: str | None = None,
    ) -> None:
        self._facts.append(Fact(kind, instance, node, target, field, action, reason))

    def fields(self, previous: Data, current: Data, instance: tuple[str, ...] = ()) -> None:
        changed = changed_fields(previous, current)
        for key in current:
            if key in changed:
                self.add("field_updated" if key in previous else "field_provided", instance, field=key)

    def commit(self, revision: int, actor: str) -> tuple[Event, ...]:
        if not self._facts:
            return ()
        timestamp = datetime.now(timezone.utc).isoformat()
        return tuple(Event(revision, index, timestamp, actor, fact) for index, fact in enumerate(self._facts))


def event_page(
    history: tuple[Event, ...], revision: int, *, after: tuple[int, int] | None = None,
    through: int | None = None, limit: int = 50,
) -> dict:
    ceiling = revision if through is None else through
    if type(ceiling) is not int or not 0 <= ceiling <= revision:
        raise InvalidInput("Invalid history revision")
    if type(limit) is not int or limit < 1:
        raise InvalidInput("Invalid page size")
    if after is not None and (
        len(after) != 2 or any(type(part) is not int or part < 0 for part in after) or after[0] > ceiling
    ):
        raise InvalidInput("Invalid history cursor")
    start = bisect_right(history, after, key=lambda event: (event.revision, event.position)) if after else 0
    end = bisect_right(history, ceiling, key=lambda event: event.revision)
    page = history[start:min(start + limit, end)]
    cursor = (
        {"revision": page[-1].revision, "position": page[-1].position}
        if page and start + len(page) < end else None
    )
    return {"throughRevision": ceiling, "events": [_document(event) for event in page], "nextCursor": cursor}


def _document(event: Event) -> dict:
    fact = event.fact
    return {
        "revision": event.revision, "position": event.position, "timestamp": event.timestamp,
        "actor": event.actor, "type": fact.type, "instanceId": list(fact.instance),
        "node": fact.node, "target": fact.target,
        "field": field_identity(fact.field) if fact.field is not None else None,
        "action": fact.action, "reason": fact.reason,
    }
