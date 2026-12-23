"""Loopback-only acceptance demo with synthetic identities and pod evidence."""

import asyncio
import os
import sys
from collections import Counter
from contextlib import asynccontextmanager
from dataclasses import asdict, replace
from typing import Annotated, Literal

from fastapi import Depends, FastAPI, Header, HTTPException, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel

from business_graph import ActionUnavailable, Actor, FieldRef, Graph, InvalidInput, RevisionConflict
from business_graph.agent_tools import ExecutionTools
from business_graph.postgres import PostgresExecutionStore
from examples.agent_executions import AGENT, AMOUNT, HUMAN, QUOTE, REVIEW, definitions
from examples.durable_agent_postgres import DurableDemoAccess, migrate_owners


STRANGER = Actor("other-test-owner")


def instrumented_graphs(calls):
    def wrap(node):
        async def record(context):
            calls[node.id] += 1
            if node.id == "calculate":
                # Leave time for the other pod to observe the same revision.
                await asyncio.sleep(0.75)
            return await node.run(context)

        return replace(node, run=record)

    return {
        key: Graph(
            initial=graph.initial,
            nodes=tuple(wrap(node) for node in graph.nodes.values()),
            transitions=tuple(edge for node in graph.nodes for edge in graph.outgoing(node)),
            fields=tuple(graph.fields.values()), input_fields=tuple(graph.input_fields),
        )
        for key, graph in definitions().items()
    }


@asynccontextmanager
async def lifespan(app):
    app.state.pod = {"name": os.environ["POD_NAME"], "uid": os.environ["POD_UID"]}
    app.state.actors = {
        f"Bearer {os.environ[f'LAB_{key}_TOKEN']}": actor
        for key, actor in (("AGENT", AGENT), ("HUMAN", HUMAN), ("STRANGER", STRANGER))
    }
    app.state.calls = Counter()
    async with PostgresExecutionStore(os.environ["DATABASE_URL"]) as store:
        access = DurableDemoAccess(store, graphs=instrumented_graphs(app.state.calls))
        access.grants[STRANGER.id] = {QUOTE, REVIEW}
        access.principals[STRANGER.id] = "account-b"
        app.state.access = access
        yield


app = FastAPI(lifespan=lifespan)


def actor(request: Request, authorization: Annotated[str | None, Header()] = None) -> Actor:
    identity = request.app.state.actors.get(authorization)
    if identity is None:
        raise HTTPException(401, "Unknown lab identity")
    return identity


@app.exception_handler(ActionUnavailable)
async def unavailable(request: Request, exc: ActionUnavailable):
    return JSONResponse({"pod": app.state.pod, "error": "unavailable"}, status_code=404)


@app.exception_handler(RevisionConflict)
async def conflict(request: Request, exc: RevisionConflict):
    return JSONResponse(
        {"pod": app.state.pod, "error": "revision_conflict", "actual": exc.actual}, status_code=409,
    )


@app.exception_handler(InvalidInput)
async def invalid(request: Request, exc: InvalidInput):
    return JSONResponse({"pod": app.state.pod, "error": "invalid_input"}, status_code=422)


@app.get("/health")
async def health():
    return {"pod": app.state.pod}


class Edit(BaseModel):
    revision: int
    amount: int


class Action(BaseModel):
    revision: int
    name: Literal["triage", "confirm_quote"]


@app.post("/start/{graph_id}")
async def start(graph_id: str, current: Annotated[Actor, Depends(actor)]):
    result = await ExecutionTools(app.state.access, current).start(graph_id)
    return {"pod": app.state.pod, "result": result}


@app.post("/data/{execution_id}")
async def data(execution_id: str, edit: Edit, current: Annotated[Actor, Depends(actor)]):
    result = await ExecutionTools(app.state.access, current).provide_data(
        execution_id, {AMOUNT: edit.amount}, expected_revision=edit.revision,
    )
    return {"pod": app.state.pod, "result": result}


@app.post("/action/{execution_id}")
async def action(execution_id: str, command: Action, current: Annotated[Actor, Depends(actor)]):
    result = await ExecutionTools(app.state.access, current).perform_action(
        execution_id, command.name, expected_revision=command.revision,
    )
    return {"pod": app.state.pod, "result": result}


@app.get("/detail/{execution_id}")
async def detail(execution_id: str, current: Annotated[Actor, Depends(actor)]):
    execution = await app.state.access.resolve(execution_id, actor=current)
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
        "pod": app.state.pod, "calls": dict(app.state.calls),
        "result": {"id": view.id, "graph": asdict(session.graph_ref), "revision": view.revision,
                   "status": view.status, "waitingFor": view.waiting_for.value if view.waiting_for else None,
                   "node": view.node_id, "fields": fields, "actions": view.actions, "history": page},
    }


async def migrate():
    async with PostgresExecutionStore(os.environ["DATABASE_URL"]) as store:
        await store.migrate()
        await migrate_owners(store)


if __name__ == "__main__":
    if sys.argv[1:] != ["migrate"]:
        raise SystemExit("Expected the migrate subcommand")
    asyncio.run(migrate())
