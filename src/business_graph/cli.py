"""Command-line entry point with optional viewer dependencies."""

import argparse
import asyncio
import json
import logging
import os
from pathlib import Path
import sys

from .fields import FieldRef
from .session import Actor


def _local_actor() -> Actor:
    configured = json.loads(os.environ.get("BAGENTGRAPH_VIEWER_READ_FIELDS", "[]"))
    if not isinstance(configured, list):
        raise ValueError("Expected a list of field references")
    return Actor("local-viewer", read_fields={FieldRef(**item) for item in configured})


def main() -> int:
    parser = argparse.ArgumentParser(prog="bagentgraph")
    commands = parser.add_subparsers(dest="command", required=True)
    ui = commands.add_parser("ui", help="Serve the local read-only viewer")
    ui.add_argument("--host", default="127.0.0.1", help="Local binding (127.0.0.1)")
    ui.add_argument("--port", type=int, default=8766)
    ui.add_argument("--shared-config", type=Path, metavar="FILE", help="Require configured identities and permissions")
    ui.add_argument("--attempts", action="store_true", help="Read separately persisted tool attempts")
    args = parser.parse_args()
    if args.host != "127.0.0.1":
        ui.error("Only the loopback address 127.0.0.1 is supported.")
    if not 1 <= args.port <= 65535:
        ui.error("Port must be between 1 and 65535.")

    dsn = os.environ.get("BAGENTGRAPH_DATABASE_URL", "").strip()
    if not dsn:
        ui.error("Set BAGENTGRAPH_DATABASE_URL for a read-only PostgreSQL role.")
    try:
        import uvicorn

        from ._viewer.app import ViewerStartupError, open_viewer
        from ._viewer.shared import SharedViewer
    except ImportError:
        ui.error("Install bagentgraph[viewer] to use this command.")

    if args.shared_config is None:
        try:
            identity = _local_actor()
        except (TypeError, ValueError):
            ui.error("BAGENTGRAPH_VIEWER_READ_FIELDS must be a JSON list of key, entity and scope objects.")
    else:
        try:
            identity = SharedViewer.load(args.shared_config)
        except (OSError, KeyError, ValueError, TypeError):
            ui.error("Shared viewer requires a complete identity and ownership configuration.")

    # Driver diagnostics can contain connection settings.
    logging.getLogger("psycopg.pool").disabled = True

    async def serve() -> int:
        try:
            async with open_viewer(dsn, identity, attempts=args.attempts) as app:
                server = uvicorn.Server(uvicorn.Config(app, host=args.host, port=args.port, proxy_headers=False))
                await server.serve()
                return 0 if server.started else 1
        except ViewerStartupError as error:
            print(error, file=sys.stderr)
            return 1

    return asyncio.run(serve(), loop_factory=asyncio.SelectorEventLoop)
