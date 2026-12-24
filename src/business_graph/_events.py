"""Domain events assembled on a private operation and framed at publication."""

from asyncio import Task, current_task
from bisect import bisect_right
from collections.abc import Iterable
from contextvars import ContextVar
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
    operation_id: str | None = None


NODE_FACT_TYPES = frozenset({
    "node_completed", "node_invalidated", "node_failed", "node_retry_pending", "validation_rejected",
})


def update_node_facts(recent: dict[tuple[str, ...], dict[str, str]], events: Iterable[Event]) -> None:
    for event in events:
        fact = event.fact
        if fact.type == "instance_added":
            recent.pop(fact.instance, None)
        if fact.node is not None and fact.type in NODE_FACT_TYPES:
            recent.setdefault(fact.instance, {})[fact.node] = fact.type


@dataclass(slots=True)
class ToolOperation:
    id: str
    actor: str
    tool: str
    task: Task | None
    execution_id: str | None
    claimed: bool = False
    attempted: bool = False
    published_revision: int | None = None


tool_operation: ContextVar[ToolOperation | None] = ContextVar("tool_operation", default=None)


def claim_operation(tool: str, actor: str, execution_id: str) -> ToolOperation | None:
    operation = tool_operation.get()
    if (
        operation is None or operation.claimed or operation.task is not current_task()
        or operation.tool != tool or operation.actor != actor
        or (operation.execution_id is not None and operation.execution_id != execution_id)
    ):
        return None
    operation.execution_id = execution_id
    operation.claimed = True
    return operation


class Recorder:
    def __init__(self, operation: ToolOperation | None = None) -> None:
        self._facts: list[Fact] = []
        self._operation = operation

    def publishing(self) -> None:
        if self._operation is not None:
            self._operation.attempted = True

    def published(self, revision: int) -> None:
        if self._operation is not None:
            self._operation.published_revision = revision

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
        operation_id = self._operation.id if self._operation is not None else None
        return tuple(
            Event(revision, index, timestamp, actor, fact, operation_id) for index, fact in enumerate(self._facts)
        )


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
    result = {
        "revision": event.revision, "position": event.position, "timestamp": event.timestamp,
        "actor": event.actor, "type": fact.type, "instanceId": list(fact.instance),
        "node": fact.node, "target": fact.target,
        "field": field_identity(fact.field) if fact.field is not None else None,
        "action": fact.action, "reason": fact.reason,
    }
    if event.operation_id is not None:
        result["operationId"] = event.operation_id
    return result
