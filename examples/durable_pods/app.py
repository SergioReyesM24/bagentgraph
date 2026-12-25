"""Loopback-only acceptance demo with synthetic identities and pod evidence."""

import asyncio
import os
import sys
from collections import Counter
from contextlib import AsyncExitStack, asynccontextmanager
from dataclasses import asdict, replace
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, FastAPI, Header, HTTPException, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel

from business_graph import ActionUnavailable, Actor, FieldRef, Graph, InvalidInput, RevisionConflict
from business_graph.agent_tools import ExecutionTools
from business_graph.persistence import GraphRef
from business_graph.postgres import PostgresExecutionStore
from examples.agent_executions import AGENT, AMOUNT, HUMAN, PREMIUM, PRIORITY, QUOTE, REVIEW, definitions
from examples.durable_agent_postgres import DurableDemoAccess, migrate_owners
from examples.durable_pods.graph_examples import EXAMPLE_FIELDS, EXAMPLE_GRAPHS
from examples.durable_viewer.api import ViewerIdentity, router as viewer_router, viewer_service
from examples.durable_viewer.traces import PostgresActivitySink, migrate_traces


STRANGER = Actor("other-test-owner")
VIEWER_GRAPHS = frozenset({QUOTE, REVIEW})
CATALOG_GRAPHS = VIEWER_GRAPHS.union(EXAMPLE_GRAPHS)
router = APIRouter()


def instrumented_graphs(calls):
    def wrap(node):
        async def record(context):
            calls[node.id] += 1
            if node.id == "calculate":
                # Leave time for the other pod to observe the same revision.
                await asyncio.sleep(0.75)
            return await node.run(context)

        return replace(node, run=record)

    instrumented = {
        key: Graph(
            initial=graph.initial,
            nodes=tuple(wrap(node) for node in graph.nodes.values()),
            transitions=tuple(edge for node in graph.nodes for edge in graph.outgoing(node)),
            fields=tuple(graph.fields.values()), input_fields=tuple(graph.input_fields),
        )
        for key, graph in definitions().items()
    }
    return {**EXAMPLE_GRAPHS, **instrumented}


@asynccontextmanager
async def lifespan(app):
    app.state.pod = {"name": os.environ["POD_NAME"], "uid": os.environ["POD_UID"]}
    app.state.actors = {
        f"Bearer {os.environ[f'LAB_{key}_TOKEN']}": actor
        for key, actor in (("AGENT", AGENT), ("HUMAN", HUMAN), ("STRANGER", STRANGER))
    }
    app.state.calls = Counter()
    async with AsyncExitStack() as stack:
        store = await stack.enter_async_context(PostgresExecutionStore(os.environ["DATABASE_URL"]))
        access = DurableDemoAccess(store, graphs=instrumented_graphs(app.state.calls))
        access.grants[STRANGER.id] = VIEWER_GRAPHS
        access.principals[STRANGER.id] = "account-b"
        app.state.access = access
        app.state.activity_sink = (
            await stack.enter_async_context(PostgresActivitySink(store)) if app.state.trace_enabled else None
        )
        if app.state.viewer_enabled:
            app.state.viewer_identities = viewer_identities(access)
            app.state.viewer_service = viewer_service(
                store, access, app.state.viewer_identities, trace_enabled=app.state.trace_enabled, pod=app.state.pod,
            )
        yield


def viewer_identities(access: DurableDemoAccess) -> dict[str, ViewerIdentity]:
    identities = {}
    for key, name, owner, graphs, fields in (
        ("LAB_VIEWER_TOKEN", "viewer", "account-a", CATALOG_GRAPHS, EXAMPLE_FIELDS | {AMOUNT, PREMIUM, PRIORITY}),
        ("LAB_VIEWER_STRANGER_TOKEN", "viewer-stranger", "account-b", VIEWER_GRAPHS, frozenset({AMOUNT})),
    ):
        token = os.environ.get(key)
        if not token:
            if key == "LAB_VIEWER_TOKEN":
                raise RuntimeError("The enabled viewer needs LAB_VIEWER_TOKEN")
            continue
        identity = Actor(name, read_fields=fields)
        identities[f"Bearer {token}"] = ViewerIdentity(owner, graphs, identity)
        access.principals[identity.id] = owner
        access.grants[identity.id] = graphs
    return identities


def actor(request: Request, authorization: Annotated[str | None, Header()] = None) -> Actor:
    identity = request.app.state.actors.get(authorization)
    if identity is None:
        raise HTTPException(401, "Unknown lab identity")
    return identity


def tools(request: Request, current: Annotated[Actor, Depends(actor)]) -> ExecutionTools:
    return ExecutionTools(request.app.state.access, current, activity_sink=request.app.state.activity_sink)


async def unavailable(request: Request, exc: ActionUnavailable):
    return JSONResponse({"pod": request.app.state.pod, "error": "unavailable"}, status_code=404)


async def conflict(request: Request, exc: RevisionConflict):
    return JSONResponse(
        {"pod": request.app.state.pod, "error": "revision_conflict", "actual": exc.actual}, status_code=409,
    )


async def invalid(request: Request, exc: InvalidInput):
    return JSONResponse({"pod": request.app.state.pod, "error": "invalid_input"}, status_code=422)


@router.get("/health")
async def health(request: Request):
    return {"pod": request.app.state.pod}


class Edit(BaseModel):
    revision: int
    amount: int


class Action(BaseModel):
    revision: int
    name: Literal["triage", "confirm_quote"]


@router.post("/start/{graph_id}")
async def start(graph_id: str, request: Request, toolkit: Annotated[ExecutionTools, Depends(tools)]):
    result = await toolkit.start(graph_id)
    return {"pod": request.app.state.pod, "result": result}


@router.get("/discover/{execution_id}")
async def discover(execution_id: str, request: Request, toolkit: Annotated[ExecutionTools, Depends(tools)]):
    result = await toolkit.discover(execution_id)
    return {"pod": request.app.state.pod, "result": result}


@router.post("/data/{execution_id}")
async def data(execution_id: str, edit: Edit, request: Request, toolkit: Annotated[ExecutionTools, Depends(tools)]):
    result = await toolkit.provide_data(execution_id, {AMOUNT: edit.amount}, expected_revision=edit.revision)
    return {"pod": request.app.state.pod, "result": result}


@router.post("/action/{execution_id}")
async def action(execution_id: str, command: Action, request: Request, toolkit: Annotated[ExecutionTools, Depends(tools)]):
    result = await toolkit.perform_action(execution_id, command.name, expected_revision=command.revision)
    return {"pod": request.app.state.pod, "result": result}


@router.get("/detail/{execution_id}")
async def detail(execution_id: str, request: Request, current: Annotated[Actor, Depends(actor)]):
    execution = await request.app.state.access.resolve(execution_id, actor=current)
    if execution is None:
        raise ActionUnavailable("Unknown lab execution")
    session = execution.session
    view = await session.observe(actor=current)
    page = await session.events(through=view.revision)
    fields = {
        key.key: value for key, value in view.data.items()
        if isinstance(key, FieldRef) and key in current.read_fields
    }
    return {
        "pod": request.app.state.pod, "calls": dict(request.app.state.calls),
        "result": {"id": view.id, "graph": asdict(session.graph_ref), "revision": view.revision,
                   "status": view.status, "waitingFor": view.waiting_for.value if view.waiting_for else None,
                   "node": view.node_id, "fields": fields, "actions": view.actions, "history": page},
    }


def create_app(*, viewer_enabled: bool = False, trace_enabled: bool = False) -> FastAPI:
    app = FastAPI(lifespan=lifespan)
    app.state.viewer_enabled = viewer_enabled
    app.state.trace_enabled = trace_enabled
    app.include_router(router)
    if viewer_enabled:
        app.include_router(viewer_router)
    app.add_exception_handler(ActionUnavailable, unavailable)
    app.add_exception_handler(RevisionConflict, conflict)
    app.add_exception_handler(InvalidInput, invalid)
    return app


app = create_app(
    viewer_enabled=os.environ.get("LAB_VIEWER_ENABLED") == "1",
    trace_enabled=os.environ.get("LAB_VIEWER_TRACES") == "1",
)


async def migrate():
    async with PostgresExecutionStore(os.environ["DATABASE_URL"]) as store:
        await store.migrate()
        await migrate_owners(store)
        await store.publish_graphs({
            GraphRef(*graph_id.rsplit("@", 1)): graph
            for graph_id, graph in {**EXAMPLE_GRAPHS, **definitions()}.items()
        })
        if os.environ.get("LAB_VIEWER_TRACES") == "1":
            await migrate_traces(store)


if __name__ == "__main__":
    if sys.argv[1:] != ["migrate"]:
        raise SystemExit("Expected the migrate subcommand")
    asyncio.run(migrate(), loop_factory=asyncio.SelectorEventLoop)
