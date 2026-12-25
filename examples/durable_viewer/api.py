"""Opt-in, read-only viewer for the durable lab application."""

from base64 import b64decode, urlsafe_b64encode
from binascii import Error as Base64Error
from dataclasses import dataclass
from datetime import UTC, datetime
import json
from typing import Annotated, Literal

from fastapi import APIRouter, Header, HTTPException, Query, Request, Response
from psycopg import Error as PostgresError
from pydantic import AwareDatetime

from business_graph import Actor, Status
from business_graph._durable_storage import read_node_facts
from business_graph._snapshot_codec import validate_record
from business_graph.fields import field_identity
from business_graph.inspection import published_diagram
from business_graph.persistence import ExecutionRecord, GraphRef

from . import queries


@dataclass(frozen=True, slots=True)
class ViewerIdentity:
    owner: str
    graphs: frozenset[str]
    actor: Actor


router = APIRouter(prefix="/api/viewer")


def _identity(request: Request, response: Response, authorization: str | None) -> ViewerIdentity:
    response.headers["Cache-Control"] = "no-store"
    identity = request.app.state.viewer_identities.get(authorization)
    if identity is None:
        raise HTTPException(401, "Unknown viewer identity", headers={"Cache-Control": "no-store"})
    return identity


@router.get("/graphs")
async def graphs(
    request: Request, response: Response, authorization: Annotated[str | None, Header()] = None,
):
    identity = _identity(request, response, authorization)
    store = request.app.state.viewer_store
    items = []
    for ref in _allowed_refs(request, identity):
        diagram = published_diagram(await store.read_graph(ref), read_fields=identity.actor.read_fields)
        if diagram is not None:
            items.append({"graph": ref.key, "version": ref.version, "diagram": diagram})
    return {"items": items}


def _allowed_refs(request: Request, identity: ViewerIdentity) -> tuple[GraphRef, ...]:
    access = request.app.state.access
    if access.principals.get(identity.actor.id) != identity.owner:
        return ()
    return access.allowed_refs(actor=identity.actor, graphs=identity.graphs)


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
    identity = _identity(request, response, authorization)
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
            if value["filters"] != filters or value["identity"] != identity.actor.id or type(execution_id) is not str:
                raise ValueError
            after = (_cursor_time(stamp), execution_id)
        except (KeyError, ValueError, TypeError) as error:
            raise HTTPException(422, "Invalid listing cursor") from error
    rows = await queries.list_executions(
        request.app.state.viewer_store, owner=identity.owner, graphs=_allowed_refs(request, identity),
        graph=graph, version=version, status=status, since=since, until=until, after=after, limit=limit + 1,
    )
    page = rows[:limit]
    next_cursor = None
    if len(rows) > limit:
        next_cursor = _encode_cursor({
            "identity": identity.actor.id, "filters": filters, "after": [page[-1][5].isoformat(), page[-1][0]],
        })
    return {
        "items": [
            {"id": execution_id, "graph": key, "version": version, "status": state,
             "revision": revision, "lastActivity": happened_at}
            for execution_id, key, version, revision, state, happened_at in page
        ],
        "nextCursor": next_cursor, "pod": request.app.state.pod,
    }


async def _resolve(request: Request, identity: ViewerIdentity, execution_id: str) -> ExecutionRecord:
    access = request.app.state.access
    if access.principals.get(identity.actor.id) == identity.owner:
        record = await access.read_execution(execution_id, actor=identity.actor, graphs=identity.graphs)
        if record is not None:
            validate_record(record, execution_id)
            return record
    raise HTTPException(404, "Execution unavailable", headers={"Cache-Control": "no-store"})


@router.get("/executions/{execution_id}")
async def detail(
    execution_id: str, request: Request, response: Response,
    authorization: Annotated[str | None, Header()] = None,
):
    identity = _identity(request, response, authorization)
    record = await _resolve(request, identity, execution_id)
    ref, snapshot = record.graph, record.snapshot
    store = request.app.state.viewer_store
    projection = await store.read_graph(ref)
    facts = snapshot.get("node_facts")
    if projection is not None and facts is None:
        facts = await read_node_facts(store, execution_id, through=record.revision)
    diagram = published_diagram(projection, read_fields=identity.actor.read_fields, execution=record, facts=facts)
    allowed_fields = [field_identity(field) for field in identity.actor.read_fields]
    return {
        "id": record.id, "graph": ref.key, "version": ref.version, "status": snapshot["status"],
        "revision": record.revision, "currentNode": snapshot["node"], "waitingFor": snapshot["wait"],
        "diagram": diagram, "topologyState": "available" if diagram is not None else "unavailable",
        "fields": [
            {"ref": field, "value": value}
            for field, value in snapshot["data"]
            if diagram is not None and field in allowed_fields
        ],
        "pod": request.app.state.pod,
    }


_ActivityType = Literal["all", "attempts", "committed"]
_MAX_SEQUENCE = 2**63 - 1


def _activity_cursor(value: dict, identity: ViewerIdentity, execution_id: str, kind: str, revision: int | None):
    try:
        ceiling = value["revision"]
        trace_ceiling = value["traceCeiling"]
        trace_state = value["traceState"]
        stamp, source, major, minor = value["after"]
        if (
            value["execution"] != execution_id or value["identity"] != identity.actor.id or value["kind"] != kind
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
    identity = _identity(request, response, authorization)
    record = await _resolve(request, identity, execution_id)
    store = request.app.state.viewer_store
    allowed_fields = [field_identity(ref) for ref in identity.actor.read_fields]
    after = None
    if cursor:
        revision, trace_ceiling, trace_state, after = _activity_cursor(
            _decode_cursor(cursor), identity, execution_id, type, revision,
        )
    else:
        revision = record.revision if revision is None else revision
        trace_ceiling = 0
        trace_state = "disabled" if not request.app.state.trace_enabled else "available"
    if revision > record.revision:
        raise HTTPException(422, "Invalid activity revision")

    refresh_required = False
    attempts = []
    if trace_state == "available":
        if not request.app.state.trace_enabled:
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
                "refreshRequired": True, "pod": request.app.state.pod}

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
            "identity": identity.actor.id, "execution": execution_id, "kind": type, "revision": revision,
            "traceCeiling": trace_ceiling, "traceState": trace_state,
            "after": [stamp.astimezone(UTC).isoformat(), source, major, minor],
        })
    return {"items": [item for _, item in page], "nextCursor": next_cursor, "revision": revision,
            "traceState": trace_state, "refreshRequired": False, "pod": request.app.state.pod}
