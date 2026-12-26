"""Portable storage contract for independent and composed executions."""

from dataclasses import dataclass
from typing import Protocol


type JsonValue = str | int | float | bool | None | list[JsonValue] | dict[str, JsonValue]
type EventRecord = dict[str, JsonValue]
type EventCursor = tuple[int, int]


class InvalidExecutionRecord(ValueError):
    """Stored execution does not match the supported format or graph."""


class GraphVersionUnavailable(LookupError):
    """The application has not registered the stored graph version."""


@dataclass(frozen=True, slots=True)
class GraphRef:
    key: str
    version: str

    def __post_init__(self) -> None:
        if any(not isinstance(value, str) or not value.strip() for value in (self.key, self.version)):
            raise ValueError("Graph key and version must be nonempty strings")


@dataclass(frozen=True, slots=True)
class ExecutionRecord:
    id: str
    revision: int
    graph: GraphRef
    snapshot: dict[str, JsonValue]
    format_version: int = 1


class ExecutionStore(Protocol):
    """Store committed records and events together.

    Creation starts at revision zero and raises ValueError for duplicate IDs.
    A missing record raises KeyError. A stale commit raises RevisionConflict
    from business_graph.session. Event reads are ordered by revision and position,
    exclude the cursor, and include only events through the supplied revision.
    """

    async def create(self, record: ExecutionRecord, events: tuple[EventRecord, ...]) -> None: ...

    async def read(self, execution_id: str) -> ExecutionRecord: ...

    async def commit(
        self, record: ExecutionRecord, expected_revision: int, events: tuple[EventRecord, ...],
    ) -> None: ...

    async def read_events(
        self, execution_id: str, *, after: EventCursor | None, through: int, limit: int,
    ) -> tuple[EventRecord, ...]: ...
