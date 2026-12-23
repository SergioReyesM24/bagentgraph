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

from business_graph import Actor, FieldRef, Status
from business_graph.fields import field_identity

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
        request.app.state.viewer_store, owner=identity.owner, graphs=identity.graphs,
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


async def _resolve(request: Request, identity: ViewerIdentity, execution_id: str):
    if not await queries.permits_execution(
        request.app.state.viewer_store, execution_id, owner=identity.owner, graphs=identity.graphs,
    ):
        raise HTTPException(404, "Execution unavailable", headers={"Cache-Control": "no-store"})
    execution = await request.app.state.access.resolve(execution_id, actor=identity.actor)
    if execution is None or (
        f"{execution.session.graph_ref.key}@{execution.session.graph_ref.version}" not in identity.graphs
    ):
        raise HTTPException(404, "Execution unavailable", headers={"Cache-Control": "no-store"})
    return execution.session


@router.get("/executions/{execution_id}")
async def detail(
    execution_id: str, request: Request, response: Response,
    authorization: Annotated[str | None, Header()] = None,
):
    identity = _identity(request, response, authorization)
    session = await _resolve(request, identity, execution_id)
    view, diagram = await session.observe_with_graph(actor=identity.actor)
    ref = session.graph_ref
    return {
        "id": view.id, "graph": ref.key, "version": ref.version, "status": view.status,
        "revision": view.revision, "currentNode": view.node_id, "waitingFor": view.waiting_for,
        "diagram": diagram["instances"][0],
        "fields": [
            {"ref": field_identity(key), "value": value}
            for key, value in view.data.items()
            if isinstance(key, FieldRef) and key in identity.actor.read_fields
        ],
        "pod": request.app.state.pod,
    }
