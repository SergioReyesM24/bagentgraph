"""Read-only HTTP contract shared by the installed viewer and the example."""

from base64 import b64decode, urlsafe_b64encode
from binascii import Error as Base64Error
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime
import json
from typing import Annotated, Literal

from fastapi import APIRouter, Header, HTTPException, Query, Request, Response
from psycopg import Error as PostgresError
from pydantic import AwareDatetime

from business_graph import Status
from business_graph._durable_storage import read_node_facts
from business_graph._snapshot_codec import validate_record
from business_graph.fields import field_identity
from business_graph.inspection import published_diagram
from business_graph.persistence import ExecutionRecord
from business_graph.postgres import PostgresExecutionStore

from . import queries
from .policy import ViewerScope


@dataclass(frozen=True, slots=True)
class ViewerService[Identity]:
    store: PostgresExecutionStore
    identify: Callable[[str | None], Identity | None]
    policy: Callable[[Identity], ViewerScope]
    trace_enabled: bool = False
    pod: dict[str, str] | None = None
    challenge: str | None = None

    def authorize(self, authorization: str | None) -> ViewerScope:
        identity = self.identify(authorization)
        if identity is None:
            headers = {"Cache-Control": "no-store"}
            if self.challenge:
                headers["WWW-Authenticate"] = self.challenge
            raise HTTPException(401, "Unknown viewer identity", headers=headers)
        return self.policy(identity)


router = APIRouter(prefix="/api/viewer")


def _context(
    request: Request, response: Response, authorization: str | None,
) -> tuple[ViewerService, ViewerScope]:
    response.headers["Cache-Control"] = "no-store"
    service = request.app.state.viewer_service
    return service, service.authorize(authorization)


@router.get("/graphs")
async def graphs(
    request: Request, response: Response, authorization: Annotated[str | None, Header()] = None,
):
    service, scope = _context(request, response, authorization)
    items = []
    for key, version, projection in await queries.list_graphs(service.store, scope):
        diagram = published_diagram(projection, read_fields=scope.readable_fields(projection))
        if diagram is not None:
            items.append({"graph": key, "version": version, "diagram": diagram})
    return {"items": items}


def _encode_cursor(data: dict) -> str:
    return urlsafe_b64encode(json.dumps(data, separators=(",", ":")).encode()).decode().rstrip("=")


def _decode_cursor(cursor: str) -> dict:
    try:
        raw = b64decode(cursor + "=" * (-len(cursor) % 4), altchars=b"-_", validate=True)
        value = json.loads(raw)
        if type(value) is not dict:
            raise ValueError
        return value
    except (ValueError, UnicodeError, Base64Error) as error:
        raise HTTPException(422, "Invalid cursor") from error


def _cursor_time(value: str) -> datetime:
    parsed = datetime.fromisoformat(value)
    if parsed.tzinfo is None:
        raise ValueError
    return parsed.astimezone(UTC)


@router.get("/executions")
async def executions(
    request: Request,
    response: Response,
    authorization: Annotated[str | None, Header()] = None,
    graph: Annotated[str | None, Query(min_length=1, max_length=100)] = None,
    version: Annotated[str | None, Query(min_length=1, max_length=100)] = None,
    status: Status | None = None,
    since: Annotated[AwareDatetime | None, Query(alias="from")] = None,
    until: Annotated[AwareDatetime | None, Query(alias="to")] = None,
    cursor: Annotated[str | None, Query(max_length=2048)] = None,
    limit: Annotated[int, Query(ge=1, le=100)] = 25,
):
    service, scope = _context(request, response, authorization)
    since = since.astimezone(UTC) if since else None
    until = until.astimezone(UTC) if until else None
    if since is not None and until is not None and since > until:
        raise HTTPException(422, "Invalid date range")
    filters = [graph, version, status, since.isoformat() if since else None, until.isoformat() if until else None]
    after = None
    if cursor:
        value = _decode_cursor(cursor)
        try:
            stamp, execution_id = value["after"]
            if value["filters"] != filters or value["identity"] != scope.actor.id or type(execution_id) is not str:
                raise ValueError
            after = (_cursor_time(stamp), execution_id)
        except (KeyError, ValueError, TypeError) as error:
            raise HTTPException(422, "Invalid listing cursor") from error
    rows = await queries.list_executions(
        service.store, scope,
        graph=graph, version=version, status=status, since=since, until=until, after=after, limit=limit + 1,
    )
    page = rows[:limit]
    next_cursor = None
    if len(rows) > limit:
        next_cursor = _encode_cursor({
            "identity": scope.actor.id, "filters": filters, "after": [page[-1][5].isoformat(), page[-1][0]],
        })
    return {
        "items": [
            {"id": execution_id, "graph": key, "version": version, "status": state,
             "revision": revision, "lastActivity": happened_at}
            for execution_id, key, version, revision, state, happened_at in page
        ],
        "nextCursor": next_cursor, "pod": service.pod,
    }


async def _resolve(store: PostgresExecutionStore, scope: ViewerScope, execution_id: str) -> ExecutionRecord:
    record = await queries.read_execution(store, scope, execution_id)
    if record is None:
        raise HTTPException(404, "Execution unavailable", headers={"Cache-Control": "no-store"})
    validate_record(record, execution_id)
    return record


@router.get("/executions/{execution_id}")
async def detail(
    execution_id: str, request: Request, response: Response,
    authorization: Annotated[str | None, Header()] = None,
):
    service, scope = _context(request, response, authorization)
    store = service.store
    record = await _resolve(store, scope, execution_id)
    ref, snapshot = record.graph, record.snapshot
    projection = await store.read_graph(ref)
    facts = snapshot.get("node_facts")
    if projection is not None and facts is None:
        facts = await read_node_facts(store, execution_id, through=record.revision)
    read_fields = scope.readable_fields(projection)
    diagram = published_diagram(projection, read_fields=read_fields, execution=record, facts=facts)
    allowed_fields = [field_identity(field) for field in read_fields]
    return {
        "id": record.id, "graph": ref.key, "version": ref.version, "status": snapshot["status"],
        "revision": record.revision, "currentNode": snapshot["node"], "waitingFor": snapshot["wait"],
        "diagram": diagram, "topologyState": "available" if diagram is not None else "unavailable",
        "fields": [
            {"ref": field, "value": value}
            for field, value in snapshot["data"]
            if diagram is not None and field in allowed_fields
        ],
        "pod": service.pod,
    }


_ActivityType = Literal["all", "attempts", "committed"]
_MAX_SEQUENCE = 2**63 - 1


def _activity_cursor(value: dict, actor_id: str, execution_id: str, kind: str, revision: int | None):
    try:
        ceiling = value["revision"]
        trace_ceiling = value["traceCeiling"]
        trace_state = value["traceState"]
        stamp, source, major, minor = value["after"]
        if (
            value["execution"] != execution_id or value["identity"] != actor_id or value["kind"] != kind
            or type(ceiling) is not int or not 0 <= ceiling <= _MAX_SEQUENCE
            or (revision is not None and revision != ceiling)
            or trace_state not in ("available", "disabled", "unavailable")
            or type(trace_ceiling) is not int or not 0 <= trace_ceiling <= _MAX_SEQUENCE
            or type(source) is not int or source not in (0, 1)
            or any(type(part) is not int or not 0 <= part <= _MAX_SEQUENCE for part in (major, minor))
        ):
            raise ValueError
        return ceiling, trace_ceiling, trace_state, (_cursor_time(stamp), source, major, minor)
    except (KeyError, ValueError, TypeError) as error:
        raise HTTPException(422, "Invalid activity cursor") from error


def _committed_item(row: tuple) -> tuple[tuple, dict]:
    stamp, revision, position, payload = row
    field = payload.get("field")
    return (stamp, 0, revision, position), {
        "id": f"event:{revision}:{position}", "type": "committed", "timestamp": stamp,
        "actor": payload["actor"], "name": payload["type"], "outcome": "committed",
        "revision": revision, "operationId": payload.get("operationId"),
        "confirmedRevision": revision, "expectedRevision": None, "actualRevision": None,
        "fields": [field] if field is not None else [],
    }


def _attempt_item(row: tuple, allowed_fields: list) -> tuple[tuple, dict]:
    stamp, sequence, payload, confirmed = row
    return (stamp, 1, sequence, 0), {
        "id": f"attempt:{sequence}", "type": "attempt", "timestamp": stamp,
        "actor": payload["actor"], "name": payload["tool"], "outcome": payload["outcome"],
        "revision": None, "operationId": payload["operation_id"],
        "confirmedRevision": confirmed, "expectedRevision": payload.get("expected_revision"),
        "actualRevision": payload.get("actual_revision"),
        "fields": [field for field in payload.get("fields", []) if field in allowed_fields],
    }


@router.get("/executions/{execution_id}/activity")
async def activity(
    execution_id: str, request: Request, response: Response,
    authorization: Annotated[str | None, Header()] = None,
    type: _ActivityType = "all",
    revision: Annotated[int | None, Query(ge=0, le=_MAX_SEQUENCE)] = None,
    cursor: Annotated[str | None, Query(max_length=2048)] = None,
    limit: Annotated[int, Query(ge=1, le=100)] = 25,
):
    service, scope = _context(request, response, authorization)
    store = service.store
    record = await _resolve(store, scope, execution_id)
    projection = await store.read_graph(record.graph)
    allowed_fields = [field_identity(ref) for ref in scope.readable_fields(projection)]
    after = None
    if cursor:
        revision, trace_ceiling, trace_state, after = _activity_cursor(
            _decode_cursor(cursor), scope.actor.id, execution_id, type, revision,
        )
    else:
        revision = record.revision if revision is None else revision
        trace_ceiling = 0
        trace_state = "available" if service.trace_enabled else "disabled"
    if revision > record.revision:
        raise HTTPException(422, "Invalid activity revision")

    refresh_required = False
    attempts = []
    if trace_state == "available":
        if not service.trace_enabled:
            trace_state = "disabled"
            refresh_required = bool(cursor and type != "committed")
        else:
            try:
                if not cursor:
                    trace_ceiling = await queries.trace_ceiling(store, execution_id)
                attempts = (
                    await queries.attempted_activity(
                        store, execution_id, revision=revision, ceiling=trace_ceiling, fields=allowed_fields,
                        after=after, limit=limit + 1,
                    ) if type != "committed" else []
                )
            except (PostgresError, TimeoutError):
                trace_state = "unavailable"
                refresh_required = bool(cursor and type != "committed")
                attempts = []
    else:
        attempts = []
    if refresh_required:
        return {"items": [], "nextCursor": None, "revision": revision, "traceState": trace_state,
                "refreshRequired": True, "pod": service.pod}

    events = (
        await queries.committed_activity(
            store, execution_id, revision=revision, fields=allowed_fields, after=after, limit=limit + 1,
        ) if type != "attempts" else []
    )
    ordered = sorted(
        [*(_committed_item(row) for row in events), *(_attempt_item(row, allowed_fields) for row in attempts)],
        key=lambda item: item[0], reverse=True,
    )
    page = ordered[:limit]
    next_cursor = None
    if len(ordered) > limit:
        stamp, source, major, minor = page[-1][0]
        next_cursor = _encode_cursor({
            "identity": scope.actor.id, "execution": execution_id, "kind": type, "revision": revision,
            "traceCeiling": trace_ceiling, "traceState": trace_state,
            "after": [stamp.astimezone(UTC).isoformat(), source, major, minor],
        })
    return {"items": [item for _, item in page], "nextCursor": next_cursor, "revision": revision,
            "traceState": trace_state, "refreshRequired": False, "pod": service.pod}
