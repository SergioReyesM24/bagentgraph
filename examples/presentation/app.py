from contextlib import AsyncExitStack, asynccontextmanager
from dataclasses import replace
import os
from typing import Annotated, Literal

from fastapi import Depends, FastAPI, Query, Request
from fastapi.responses import JSONResponse, PlainTextResponse

from business_graph import (
    ActionUnavailable, Actor, ComposedSession, InvalidInput, MemorySessionStore, RevisionConflict,
)
from business_graph._telemetry import traced
from business_graph.agent_tools import AgentTools
from business_graph.presentation import present
from business_graph.inspection import to_mermaid

from .chat import ChatRunner, ChatTurn, ChatUnavailable, DemoChat
from .commands import ActionCommand, ChatCommand, DataCommand
from .demo import ACTOR, CHAT_ACTOR, CONFIG, HOME, configure_demo, demo_registry, start_demo


def create_app(
    actor: Actor = ACTOR, *, chat_runner: ChatRunner | None = None,
    inspection: bool | None = None, postgres_dsn: str | None = None,
) -> FastAPI:
    provider = os.environ.get("BUSINESS_GRAPH_CHAT_PROVIDER", "demo")
    local_runner = chat_runner if chat_runner is not None else (DemoChat() if provider == "demo" else None)
    registry = demo_registry()

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        async with AsyncExitStack() as stack:
            if postgres_dsn:
                from business_graph.postgres import PostgresExecutionStore

                postgres = await stack.enter_async_context(PostgresExecutionStore(postgres_dsn))
                await postgres.migrate()
                app.state.postgres = postgres
            if local_runner is not None:
                app.state.chat = local_runner
            elif provider == "azure":
                from .azure_chat import AzureChat

                azure = AzureChat.from_environment()
                stack.push_async_callback(azure.close)
                app.state.chat = azure
            else:
                raise RuntimeError("Unknown BUSINESS_GRAPH_CHAT_PROVIDER")
            yield

    # FastAPI's native telemetry can capture raw URLs and exception details.
    app = FastAPI(
        title="Presentación de seguros ficticios", lifespan=lifespan,
        telemetry={"tracing": False, "metrics": False, "logs": False, "auto_configure": False},
    )
    # ASGI clients used for local contract tests can inject the runner without a lifespan.
    if local_runner is not None:
        app.state.chat = local_runner
    store = MemorySessionStore()
    delegated_actor = replace(
        CHAT_ACTOR, actions=CHAT_ACTOR.actions & actor.actions,
        read_fields=CHAT_ACTOR.read_fields & actor.read_fields,
        write_fields=CHAT_ACTOR.write_fields & actor.write_fields,
    )

    async def session(session_id: str) -> ComposedSession:
        if postgres_dsn:
            return await ComposedSession.reopen(session_id, registry=registry, store=app.state.postgres)
        return ComposedSession(session_id, store)

    @app.exception_handler(KeyError)
    async def unknown_session(request: Request, error: KeyError) -> JSONResponse:
        return JSONResponse({"code": "session_not_found"}, status_code=404)

    @app.exception_handler(InvalidInput)
    async def invalid_input(request: Request, error: InvalidInput) -> JSONResponse:
        return JSONResponse({"code": "invalid_input"}, status_code=422)

    @app.exception_handler(ActionUnavailable)
    async def unavailable(request: Request, error: ActionUnavailable) -> JSONResponse:
        return JSONResponse({"code": "operation_unavailable"}, status_code=403)

    @app.exception_handler(RevisionConflict)
    async def conflict(request: Request, error: RevisionConflict) -> JSONResponse:
        shared = await session(request.path_params["session_id"])
        current = await shared.observe(actor=actor)
        return JSONResponse({"code": "revision_conflict", "view": present(current, CONFIG)}, status_code=409)

    @app.post("/api/sessions", status_code=201)
    async def create() -> dict:
        if postgres_dsn:
            shared = await ComposedSession.start_durable(
                HOME, instance_id="home", registry=registry, actor=ACTOR, store=app.state.postgres,
            )
            await configure_demo(shared, registry)
        else:
            shared = await start_demo(store)
        return present(await shared.observe(actor=actor), CONFIG)

    @app.get("/api/sessions/{session_id}")
    async def observe(session_id: str) -> dict:
        shared = await session(session_id)
        return present(await shared.observe(actor=actor), CONFIG)

    @app.patch("/api/sessions/{session_id}/data")
    async def provide_data(session_id: str, command: DataCommand) -> dict:
        shared = await session(session_id)
        view = await shared.provide_data(
            actor=actor, values=command.values(), expected_revision=command.expectedRevision
        )
        return present(view, CONFIG)

    @app.post("/api/sessions/{session_id}/actions")
    async def perform_action(session_id: str, command: ActionCommand) -> dict:
        shared = await session(session_id)
        view = await shared.perform_action(
            actor=actor, instance_id=tuple(command.instanceId), action=command.name,
            expected_revision=command.expectedRevision,
        )
        return present(view, CONFIG)

    @traced("bagentgraph.chat.turn")
    async def run_turn(shared: ComposedSession, command: ChatCommand, runner: ChatRunner):
        turn = ChatTurn(AgentTools(shared, delegated_actor, CONFIG), command.expectedRevision)
        await turn.check_current()
        reply = await runner.reply(command.message, turn)
        return {"reply": reply, "view": present(await shared.observe(actor=actor), CONFIG)}

    @app.post("/api/sessions/{session_id}/chat")
    async def chat(session_id: str, command: ChatCommand, request: Request):
        shared = await session(session_id)
        try:
            return await run_turn(shared, command, request.app.state.chat)
        except ChatUnavailable:
            view = present(await shared.observe(actor=actor), CONFIG)
            return JSONResponse({"code": "chat_unavailable", "view": view}, status_code=502)

    enabled = inspection if inspection is not None else os.environ.get("BUSINESS_GRAPH_INSPECTOR") == "1"

    def require_inspection() -> None:
        if not enabled:
            raise ActionUnavailable("Inspection is disabled")

    @app.get("/api/sessions/{session_id}/inspection", dependencies=[Depends(require_inspection)])
    async def inspect_graph(
        session_id: str, view: Literal["runtime", "definition"] = "runtime",
        format: Literal["json", "mermaid"] = "json",
    ):
        shared = await session(session_id)
        projection = await shared.inspect(definition=view == "definition")
        mermaid = to_mermaid(projection)
        if format == "mermaid":
            return PlainTextResponse(mermaid)
        return {"projection": projection, "mermaid": mermaid}

    @app.get("/api/sessions/{session_id}/inspection/events", dependencies=[Depends(require_inspection)])
    async def history(
        session_id: str,
        through: Annotated[int | None, Query(ge=0)] = None,
        afterRevision: Annotated[int | None, Query(ge=0)] = None,
        afterPosition: Annotated[int | None, Query(ge=0)] = None,
        limit: Annotated[int, Query(ge=1, le=100)] = 25,
    ) -> dict:
        if (afterRevision is None) != (afterPosition is None):
            raise InvalidInput("Provide both parts of the cursor")
        after = (afterRevision, afterPosition) if afterRevision is not None else None
        shared = await session(session_id)
        return await shared.events(after=after, through=through, limit=limit)

    if os.environ.get("BUSINESS_GRAPH_TELEMETRY") == "1":
        from .telemetry import RequestTelemetry

        app.add_middleware(RequestTelemetry)

    return app


app = create_app(postgres_dsn=os.environ.get("BUSINESS_GRAPH_POSTGRES_DSN"))
