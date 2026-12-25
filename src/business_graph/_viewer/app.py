"""Serve the packaged viewer through a loopback listener."""

from contextlib import asynccontextmanager
from importlib.resources import files
from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from psycopg import Error as PostgresError, sql
from psycopg.conninfo import conninfo_to_dict, make_conninfo
from psycopg.errors import InsufficientPrivilege, UndefinedColumn, UndefinedTable
from starlette.middleware.trustedhost import TrustedHostMiddleware

from ..postgres import PostgresExecutionStore
from ..session import Actor
from .api import ViewerService, router
from .policy import ViewerScope
from .shared import SharedViewer


class ViewerStartupError(Exception):
    """A startup diagnosis safe to show in the CLI."""


_REQUIRED = {
    "bagentgraph_execution": ("id", "graph_key", "graph_version", "revision", "format_version", "snapshot"),
    "bagentgraph_event": ("execution_id", "revision", "position", "payload"),
    "bagentgraph_visual_graph": ("graph_key", "graph_version", "projection"),
}


def _read_only_dsn(dsn: str) -> str:
    try:
        settings = conninfo_to_dict(dsn)
        options = settings.get("options", "")
        return make_conninfo(dsn, options=f"{options} -c default_transaction_read_only=on".strip())
    except (ValueError, PostgresError):
        raise ViewerStartupError("Invalid BAGENTGRAPH_DATABASE_URL.") from None


async def _check_schema(store: PostgresExecutionStore, required: dict[str, tuple[str, ...]]) -> None:
    try:
        async with store.transaction() as connection:
            for table, columns in required.items():
                await connection.execute(sql.SQL("SELECT {} FROM {} LIMIT 0").format(
                    sql.SQL(", ").join(map(sql.Identifier, columns)), sql.Identifier(table),
                ))
                result = await connection.execute("""
                    SELECT has_table_privilege(%s, 'INSERT, UPDATE, DELETE, TRUNCATE, TRIGGER, REFERENCES')
                        OR has_any_column_privilege(%s, 'INSERT, UPDATE, REFERENCES')
                    """, (table, table))
                if await result.fetchone() == (True,):
                    raise ViewerStartupError("Use a PostgreSQL role with only read access to the viewer tables.")
    except (UndefinedColumn, UndefinedTable):
        raise ViewerStartupError("Viewer schema missing or outdated. Apply the configured viewer migrations first.") from None
    except InsufficientPrivilege:
        raise ViewerStartupError("The PostgreSQL role needs SELECT access to the viewer tables.") from None


@asynccontextmanager
async def open_viewer(dsn: str, identity: Actor | SharedViewer, *, attempts: bool = False):
    def identify(authorization: str | None) -> Actor | None:
        return identity if isinstance(identity, Actor) and authorization is None else None

    try:
        async with PostgresExecutionStore(_read_only_dsn(dsn), timeout=5) as store:
            required = dict(_REQUIRED)
            if attempts:
                required["bagentgraph_tool_activity"] = (
                    "execution_id", "sequence", "operation_id", "happened_at", "payload",
                )
            if isinstance(identity, SharedViewer):
                required[identity.relation] = required.get(identity.relation, ()) + ("execution_id", "owner_id")
            await _check_schema(store, required)
            if isinstance(identity, Actor):
                service = ViewerService(store, identify, ViewerScope, trace_enabled=attempts)
            else:
                service = ViewerService(
                    store, identity.identify, lambda scope: scope, trace_enabled=attempts,
                    challenge='Basic realm="BAgentGraph", charset="UTF-8"',
                )
            yield _create_app(service)
    except (OSError, PostgresError, TimeoutError):
        raise ViewerStartupError("Could not open the PostgreSQL viewer connection.") from None


def _create_app(service: ViewerService) -> FastAPI:
    root = Path(str(files("business_graph").joinpath("_viewer_assets")))
    index = root / "viewer.html"
    assets = root / "assets"
    if not index.is_file() or not assets.is_dir():
        raise ViewerStartupError("Viewer assets are missing. Install a wheel built with the viewer frontend.")
    app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)
    app.state.viewer_service = service
    app.add_middleware(TrustedHostMiddleware, allowed_hosts=["127.0.0.1", "localhost"])
    app.include_router(router)
    app.mount("/assets", StaticFiles(directory=assets), name="viewer-assets")

    @app.get("/")
    @app.get("/viewer.html")
    async def home(request: Request):
        if service.challenge:
            service.authorize(request.headers.get("Authorization"))
        return FileResponse(index, headers={"Cache-Control": "no-store"})

    @app.exception_handler(PostgresError)
    @app.exception_handler(TimeoutError)
    async def database_error(_request, _error):
        return JSONResponse({"detail": "Database unavailable"}, status_code=503,
                            headers={"Cache-Control": "no-store"})

    return app
