from contextlib import asynccontextmanager
from dataclasses import replace
import os
from typing import Annotated, Literal

from fastapi import Depends, FastAPI, Query, Request
from fastapi.responses import JSONResponse, PlainTextResponse

from business_graph import (
    ActionUnavailable, Actor, ComposedSession, InvalidInput, MemorySessionStore, RevisionConflict,
)
from business_graph.agent_tools import AgentTools
from business_graph.presentation import present
from business_graph.inspection import to_mermaid

from .chat import ChatRunner, ChatTurn, ChatUnavailable, DemoChat
from .commands import ActionCommand, ChatCommand, DataCommand
from .demo import ACTOR, CHAT_ACTOR, CONFIG, start_demo


def create_app(
    actor: Actor = ACTOR, *, chat_runner: ChatRunner | None = None,
    inspection: bool | None = None,
) -> FastAPI:
    provider = os.environ.get("BUSINESS_GRAPH_CHAT_PROVIDER", "demo")
    local_runner = chat_runner if chat_runner is not None else (DemoChat() if provider == "demo" else None)
    @asynccontextmanager
    async def lifespan(app: FastAPI):
        if local_runner is not None:
            app.state.chat = local_runner
            yield
        elif provider == "azure":
            from .azure_chat import AzureChat

            azure = AzureChat.from_environment()
            app.state.chat = azure
            try:
                yield
            finally:
                await azure.close()
        else:
            raise RuntimeError("Unknown BUSINESS_GRAPH_CHAT_PROVIDER")

    app = FastAPI(title="Presentación de seguros ficticios", lifespan=lifespan)
    # ASGI clients used for local contract tests can inject the runner without a lifespan.
    if local_runner is not None:
        app.state.chat = local_runner
    store = MemorySessionStore()
    delegated_actor = replace(
        CHAT_ACTOR, actions=CHAT_ACTOR.actions & actor.actions,
        read_fields=CHAT_ACTOR.read_fields & actor.read_fields,
        write_fields=CHAT_ACTOR.write_fields & actor.write_fields,
    )

    def session(session_id: str) -> ComposedSession:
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
        current = await session(request.path_params["session_id"]).observe(actor=actor)
        return JSONResponse({"code": "revision_conflict", "view": present(current, CONFIG)}, status_code=409)

    @app.post("/api/sessions", status_code=201)
    async def create() -> dict:
        return present(await (await start_demo(store)).observe(actor=actor), CONFIG)

    @app.get("/api/sessions/{session_id}")
    async def observe(session_id: str) -> dict:
        return present(await session(session_id).observe(actor=actor), CONFIG)

    @app.patch("/api/sessions/{session_id}/data")
    async def provide_data(session_id: str, command: DataCommand) -> dict:
        view = await session(session_id).provide_data(
            actor=actor, values=command.values(), expected_revision=command.expectedRevision
        )
        return present(view, CONFIG)

    @app.post("/api/sessions/{session_id}/actions")
    async def perform_action(session_id: str, command: ActionCommand) -> dict:
        view = await session(session_id).perform_action(
            actor=actor, instance_id=tuple(command.instanceId), action=command.name,
            expected_revision=command.expectedRevision,
        )
        return present(view, CONFIG)

    @app.post("/api/sessions/{session_id}/chat")
    async def chat(session_id: str, command: ChatCommand, request: Request):
        shared = session(session_id)
        turn = ChatTurn(AgentTools(shared, delegated_actor, CONFIG), command.expectedRevision)
        await turn.check_current()
        try:
            reply = await request.app.state.chat.reply(command.message, turn)
        except ChatUnavailable:
            view = present(await shared.observe(actor=actor), CONFIG)
            return JSONResponse({"code": "chat_unavailable", "view": view}, status_code=502)
        return {"reply": reply, "view": present(await shared.observe(actor=actor), CONFIG)}

    enabled = inspection if inspection is not None else os.environ.get("BUSINESS_GRAPH_INSPECTOR") == "1"

    def require_inspection() -> None:
        if not enabled:
            raise ActionUnavailable("Inspection is disabled")

    @app.get("/api/sessions/{session_id}/inspection", dependencies=[Depends(require_inspection)])
    async def inspect_graph(
        session_id: str, view: Literal["runtime", "definition"] = "runtime",
        format: Literal["json", "mermaid"] = "json",
    ):
        projection = await session(session_id).inspect(definition=view == "definition")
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
        return await session(session_id).events(after=after, through=through, limit=limit)

    return app


app = create_app()
