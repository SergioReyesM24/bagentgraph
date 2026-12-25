"""Exercise the built wheel in two fresh venvs against a dedicated test database."""

import argparse
import asyncio
from base64 import b64encode
from contextlib import asynccontextmanager, contextmanager
from hashlib import sha256
from html.parser import HTMLParser
import json
import os
from pathlib import Path
from secrets import token_urlsafe
import shutil
import socket
import subprocess
import sys
from tempfile import TemporaryDirectory
from time import monotonic, sleep
from types import SimpleNamespace
from urllib.parse import quote
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen
from uuid import uuid4


async def seed(dsn, mode):
    from psycopg import AsyncConnection, sql
    from psycopg.conninfo import make_conninfo

    from business_graph import Actor, Field, FieldRef, Graph, Node, NodeResult, Session
    from business_graph.persistence import GraphRef
    from business_graph.postgres import PostgresExecutionStore

    suffix = uuid4().hex
    schema = f"wheel_{suffix}"
    role = f"reader_{suffix}"
    async with await AsyncConnection.connect(dsn, autocommit=True) as connection:
        await connection.execute(sql.SQL("CREATE SCHEMA {}").format(sql.Identifier(schema)))
        await connection.execute(sql.SQL("CREATE ROLE {} LOGIN").format(sql.Identifier(role)))

    writer_dsn = make_conninfo(dsn, options=f"-c search_path={schema}")
    public = FieldRef("visible_amount", "wheel", "input")
    private = FieldRef("private_result", "wheel", "output")

    async def calculate(context):
        return NodeResult({private: context.inputs[public] * 2})

    actor = Actor("wheel-executor", write_fields={public})
    graph = Graph(
        initial="calculate", fields=(Field(public.key, int), Field(private.key, int)), input_fields=(public,),
        nodes=(Node("calculate", calculate, (public,), outputs=(private,)),),
    )
    async with PostgresExecutionStore(writer_dsn) as store:
        await store.migrate()
        if mode != "local":
            ids, fields = await seed_shared(store, schema, role, attempts=mode == "attempts")
            return {"viewer_dsn": make_conninfo(writer_dsn, user=role, password=None), "ids": ids, "fields": fields}
        ids = {}
        for name in ("history", "restricted_graph"):
            ref = GraphRef(name, "1")
            await store.publish_graph(ref, graph)
            session = await Session.start_durable(ref, registry={ref: graph}, actor=actor, store=store)
            await session.provide_data(values={public: 41}, actor=actor, expected_revision=0)
            ids[name] = session.id

        async with store.transaction() as connection:
            await connection.execute(sql.SQL("GRANT USAGE ON SCHEMA {} TO {}").format(
                sql.Identifier(schema), sql.Identifier(role),
            ))
            for table, column, allowed in (
                ("bagentgraph_execution", "graph_key", "history"),
                ("bagentgraph_visual_graph", "graph_key", "history"),
                ("bagentgraph_event", "execution_id", ids["history"]),
            ):
                relation = sql.Identifier(table)
                reader = sql.Identifier(role)
                await connection.execute(sql.SQL("GRANT SELECT ON {} TO {}").format(relation, reader))
                await connection.execute(sql.SQL("ALTER TABLE {} ENABLE ROW LEVEL SECURITY").format(relation))
                await connection.execute(sql.SQL("CREATE POLICY visible ON {} FOR SELECT TO {} USING ({} = {})").format(
                    relation, reader, sql.Identifier(column), sql.Literal(allowed),
                ))
    return {
        "viewer_dsn": make_conninfo(writer_dsn, user=role, password=None),
        "unmigrated_dsn": make_conninfo(dsn, user=role, password=None, options="-c search_path=pg_catalog"),
        "writer_dsn": writer_dsn,
        "ids": ids,
        "fields": [{"key": public.key, "entity": public.entity, "scope": public.scope}],
    }


async def seed_shared(store, schema, role, *, attempts):
    from psycopg import sql

    from business_graph import Actor, Field, FieldRef, Graph, Node, NodeResult, Session
    from business_graph.agent_tools import Execution, ExecutionTools
    from business_graph.fields import field_identity
    from business_graph.persistence import GraphRef
    from business_graph.postgres_activity import PostgresActivitySink, migrate_traces
    from business_graph.presentation import Presentation

    public = FieldRef("visible_amount", "wheel", "input")
    private = FieldRef("private_input", "wheel", "input")
    known, historic = GraphRef("history", "1"), GraphRef("history", "0")

    async def calculate(_context):
        return NodeResult()

    graph = Graph(initial="calculate", fields=(Field(public.key, int), Field(private.key, str)),
                  input_fields=(public, private), nodes=(Node("calculate", calculate, (public, private)),))
    await store.publish_graph(known, graph)
    await store.publish_graph(GraphRef("owner_only", "1"), graph)
    async with store.transaction() as connection:
        await connection.execute("""
            CREATE TABLE viewer_owners (
                execution_id text PRIMARY KEY REFERENCES bagentgraph_execution (id),
                owner_id text NOT NULL
            )
            """)
    if attempts:
        await migrate_traces(store)

    @asynccontextmanager
    async def no_sink():
        yield None

    ids = {}
    async with (PostgresActivitySink(store) if attempts else no_sink()) as sink:
        for name, owner, ref, number in (("alice", "alice-owner", known, 41), ("bob", "bob-owner", known, 73),
                                         ("historic", "alice-owner", historic, 18)):
            actor = Actor(owner, write_fields={public, private})
            session = await Session.start_durable(ref, registry={ref: graph}, actor=actor, store=store)
            target = Execution(session, Presentation())

            async def resolve(execution_id, *, actor):
                return target if execution_id == session.id and actor.id == owner else None

            tools = ExecutionTools(SimpleNamespace(resolve=resolve), actor, activity_sink=sink)
            result = await tools.provide_data(session.id, {public: number, private: "hidden-fixture"},
                                              expected_revision=0)
            assert result["revision"] == 1
            async with store.transaction() as connection:
                await connection.execute("INSERT INTO viewer_owners VALUES (%s, %s)", (session.id, owner))
            ids[name] = session.id
    async with store.transaction() as connection:
        reader = sql.Identifier(role)
        await connection.execute(sql.SQL("GRANT USAGE ON SCHEMA {} TO {}").format(sql.Identifier(schema), reader))
        await connection.execute(sql.SQL("GRANT SELECT ON ALL TABLES IN SCHEMA {} TO {}").format(
            sql.Identifier(schema), reader,
        ))
    return ids, [field_identity(public)]


def clean_environment(venv):
    scripts = venv / ("Scripts" if os.name == "nt" else "bin")
    env = os.environ.copy()
    for key in ("PYTHONPATH", "PYTHONHOME", "BAGENTGRAPH_DATABASE_URL", "BAGENTGRAPH_VIEWER_READ_FIELDS"):
        env.pop(key, None)
    system = [str(Path(os.environ["SYSTEMROOT"]) / "System32")] if os.name == "nt" else []
    env["PATH"] = os.pathsep.join([str(scripts), *system])
    assert shutil.which("node", path=env["PATH"]) is None
    extension = ".exe" if os.name == "nt" else ""
    return scripts / f"python{extension}", scripts / f"bagentgraph{extension}", env


def run(args, cwd, env):
    result = subprocess.run(args, cwd=cwd, env=env, capture_output=True, text=True, timeout=120)
    assert result.returncode == 0, f"{Path(args[0]).name} exited with status {result.returncode}"
    return result.stdout


class AssetLinks(HTMLParser):
    def __init__(self):
        super().__init__()
        self.urls = {}

    def handle_starttag(self, tag, attrs):
        props = dict(attrs)
        if tag == "script" and "src" in props:
            self.urls["js"] = props["src"]
        if tag == "link" and props.get("rel") == "stylesheet":
            self.urls["css"] = props["href"]


def get(url, *, status=200, headers=None):
    try:
        response = urlopen(Request(url, headers=headers or {}), timeout=3)
    except HTTPError as error:
        response = error
    with response:
        assert response.status == status, f"unexpected HTTP {response.status} for {url}"
        return response.headers.get_content_type(), response.read()


@contextmanager
def viewer_server(command, cwd, env, *args, ready_status=200):
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        port = listener.getsockname()[1]
    origin = f"http://127.0.0.1:{port}"
    with subprocess.Popen([command, "ui", "--port", str(port), *args], cwd=cwd, env=env,
                          stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL) as server:
        try:
            deadline = monotonic() + 15
            while True:
                try:
                    get(origin, status=ready_status)
                    break
                except URLError:
                    assert server.poll() is None and monotonic() < deadline, "installed viewer failed to start"
                    sleep(0.15)
            yield origin
        finally:
            server.terminate()
            server.wait(timeout=10)


_BROWSER = """
const {chromium} = require('playwright');
const {expect} = require('@playwright/test');
(async () => {
  const browser = await chromium.launch();
  try {
    const identity = process.env.WHEEL_IDENTITY ? JSON.parse(process.env.WHEEL_IDENTITY) : undefined;
    const page = await browser.newPage({httpCredentials: identity});
    await page.goto(process.env.WHEEL_ORIGIN);
    await page.getByRole('link', {name:'Grafos', exact:true}).click();
    await expect(page.getByRole('heading', {name:'Grafos', exact:true})).toBeVisible();
    await expect(page.getByText('calculate', {exact:true}).first()).toBeVisible();
    await page.getByRole('link', {name:'Ejecuciones', exact:true}).click();
    await page.getByRole('link', {name:'Ver detalle de ' + process.env.WHEEL_EXECUTION}).click();
    await expect(page.getByRole('heading', {name:'Detalle de ejecución'})).toBeVisible();
    await page.locator('summary', {hasText:'Registro de actividad'}).click();
    await expect(page.getByText('Campo aportado').first()).toBeVisible();
    if (identity) {
      await expect(page.locator('article.execution-panel')).not.toContainText('private_input');
      await page.locator('summary', {hasText:'Datos guardados'}).click();
      await expect(page.getByText(process.env.WHEEL_VALUE, {exact:true})).toBeVisible();
      await expect(page.locator('#data')).not.toContainText('hidden-fixture');
      if (process.env.WHEEL_ATTEMPTS === '1') {
        await expect(page.getByText('Aportar datos', {exact:true}).first()).toBeVisible();
      }
    }
  } finally {
    await browser.close();
  }
})().catch(error => { console.error(error.message); process.exitCode = 1; });
"""


def shared_e2e(command, outside, env, data, node, frontend, mode):
    attempts = mode == "attempts"
    ids, fields = data["ids"], data["fields"]
    identities = {name: token_urlsafe(32) for name in ("alice", "bob")}
    config = {
        "ownership_relation": "viewer_owners",
        "users": {
            name: {
                "password_sha256": sha256(password.encode()).hexdigest(),
                "owner": f"{name}-owner",
                "graphs": [{"key": "history", "version": version} for version in ("0", "1")],
                "read_fields": fields,
            }
            for name, password in identities.items()
        },
    }
    config["users"]["alice"]["graphs"].append({"key": "owner_only", "version": "1"})
    path = outside / "shared.json"
    path.write_text(json.dumps(config), encoding="utf-8")
    args = ["--shared-config", str(path)]
    if attempts:
        args.append("--attempts")
    settings = {**env, "BAGENTGRAPH_DATABASE_URL": data["viewer_dsn"]}
    broken = outside / "incomplete.json"
    broken.write_text('{"ownership_relation":"viewer_owners","users":{}}', encoding="utf-8")
    result = subprocess.run([command, "ui", "--shared-config", str(broken)], cwd=outside,
                            env=settings, capture_output=True, text=True, timeout=12)
    assert result.returncode != 0 and "complete identity and ownership" in result.stderr

    with viewer_server(command, outside, settings, *args, ready_status=401) as origin:
        api = f"{origin}/api/viewer"
        for suffix in ("/graphs", "/executions", f"/executions/{ids['alice']}", f"/executions/{ids['alice']}/activity"):
            get(api + suffix, status=401, headers={"X-Viewer-Identity": "alice"})

        def auth(name):
            supplied = b64encode(f"{name}:{identities[name]}".encode()).decode()
            return {"Authorization": f"Basic {supplied}"}

        def read(path, name, *, status=200):
            return json.loads(get(api + path, status=status, headers=auth(name))[1])

        for name, foreign, value in (("alice", "bob", 41), ("bob", "alice", 73)):
            catalog = read("/graphs", name)
            assert {item["graph"] for item in catalog["items"]} == ({"history", "owner_only"} if name == "alice" else {"history"})
            assert "private_input" not in json.dumps(catalog)
            items = read("/executions", name)["items"]
            assert {item["id"] for item in items} == ({ids[name], ids["historic"]} if name == "alice" else {ids[name]})
            own, other = f"/executions/{ids[name]}", f"/executions/{ids[foreign]}"
            for suffix in ("", "/activity", "/activity?type=attempts"):
                read(other + suffix, name, status=404)
            detail = read(own, name)
            assert detail["diagram"]["route"] == ["calculate"]
            assert detail["fields"] == [{"ref": fields[0], "value": value}]
            assert "private_input" not in json.dumps(detail)
            activity = read(own + "/activity", name)
            assert activity["traceState"] == ("available" if attempts else "disabled")
            committed = read(own + "/activity?type=committed", name)["items"]
            tried = read(own + "/activity?type=attempts", name)["items"]
            assert committed and all(item["type"] == "committed" for item in committed)
            assert all(item["fields"] in ([], fields) for item in activity["items"])
            if attempts:
                attempt, = tried
                assert attempt["type"] == "attempt" and attempt["fields"] == fields and attempt["confirmedRevision"] == 1
                assert any(item["operationId"] == attempt["operationId"] for item in committed)
            else:
                assert not tried
            browser(node, frontend, origin, ids[name], WHEEL_VALUE=str(value), WHEEL_ATTEMPTS=str(int(attempts)),
                    WHEEL_IDENTITY=json.dumps({"username": name, "password": identities[name], "origin": origin}))
        cursor = read("/executions?limit=1", "alice")["nextCursor"]
        assert cursor
        read(f"/executions?limit=1&cursor={quote(cursor)}", "bob", status=422)
        own = f"/executions/{ids['alice']}/activity"
        cursor = read(own + "?limit=1", "alice")["nextCursor"]
        assert cursor
        read(own + f"?limit=1&cursor={quote(cursor)}", "bob", status=404)
        read(f"/executions/{ids['bob']}/activity?limit=1&cursor={quote(cursor)}", "bob", status=422)
        historic = f"/executions/{ids['historic']}"
        assert read(historic, "alice")["topologyState"] == "unavailable"
        historic_activity = read(historic + "/activity", "alice")["items"]
        assert historic_activity and all(not item["fields"] for item in historic_activity)
    print(f"Shared wheel mode {mode}: two isolated browser identities and authorized history")


def browser(node, frontend, origin, execution, **options):
    env = os.environ.copy()
    env.pop("BAGENTGRAPH_TEST_POSTGRES_DSN", None)
    env.update(WHEEL_ORIGIN=origin, WHEEL_EXECUTION=execution, **options)
    subprocess.run([node, "-e", _BROWSER], cwd=frontend, env=env, check=True, timeout=30)


def smoke(wheel, frontend):
    node = shutil.which("node")
    assert node is not None, "Chromium test controller needs Node"
    with TemporaryDirectory(prefix="bagentgraph-wheel-") as directory:
        outside = Path(directory)
        fixture = outside / "seed.py"
        shutil.copyfile(__file__, fixture)
        environments = []
        for name, suffix in (("base", ""), ("viewer", "[viewer]")):
            venv = outside / name
            run([sys.executable, "-m", "venv", venv], outside, os.environ)
            python, command, env = clean_environment(venv)
            run([python, "-m", "pip", "install", f"{wheel}{suffix}"], outside, env)
            environments.append((python, command, env))
        base, base_cli, base_env = environments[0]
        run([base, "-c", (
            "from importlib.util import find_spec; from pathlib import Path; import sys, business_graph; "
            "assert Path(business_graph.__file__).is_relative_to(sys.prefix); "
            "assert all(find_spec(name) is None for name in ('fastapi', 'uvicorn', 'psycopg'))"
        )], outside, base_env)
        run([base_cli, "--help"], outside, base_env)

        python, command, env = environments[1]
        data = json.loads(run([python, fixture, "--seed", "local"], outside, env))
        executor_env = env.copy()
        env.pop("BAGENTGRAPH_TEST_POSTGRES_DSN", None)
        env.update(BAGENTGRAPH_DATABASE_URL=data["viewer_dsn"], BAGENTGRAPH_VIEWER_READ_FIELDS=json.dumps(data["fields"]))

        def rejected(args, settings, message, *, hidden=None):
            result = subprocess.run([command, "ui", *args], cwd=outside, env=settings,
                                    capture_output=True, text=True, timeout=12)
            assert result.returncode != 0 and message in result.stderr
            assert hidden is None or hidden not in (result.stdout + result.stderr)

        rejected(["--host", "0.0.0.0"], env, "Only the loopback")
        rejected([], {**env, "BAGENTGRAPH_DATABASE_URL": "malformed_demo_value"}, "Invalid BAGENTGRAPH_DATABASE_URL",
                 hidden="malformed_demo_value")
        rejected([], {**env, "BAGENTGRAPH_DATABASE_URL": data["unmigrated_dsn"]},
                 "Viewer schema missing or outdated")
        rejected([], {**env, "BAGENTGRAPH_DATABASE_URL": data["writer_dsn"]},
                 "only read access")

        with viewer_server(command, outside, env) as origin:
            content_type, html = get(origin)
            assert content_type == "text/html"
            assets = AssetLinks()
            assets.feed(html.decode())
            assert set(assets.urls) == {"js", "css"}
            for kind, url in assets.urls.items():
                assert url.startswith("/assets/")
                mime, payload = get(origin + url)
                assert ("javascript" in mime if kind == "js" else mime == "text/css") and payload

            api = f"{origin}/api/viewer"
            history = data["ids"]["history"]
            restricted = data["ids"]["restricted_graph"]
            _, catalog = get(api + "/graphs")
            assert [item["graph"] for item in json.loads(catalog)["items"]] == ["history"]
            assert b"visible_amount" in catalog and b"private_result" not in catalog
            listing = json.loads(get(api + "/executions?graph=history&version=1&status=COMPLETED")[1])
            assert [item["id"] for item in listing["items"]] == [history]
            assert json.loads(get(api + "/executions?graph=restricted_graph")[1])["items"] == []
            _, body = get(f"{api}/executions/{history}")
            detail = json.loads(body)
            assert detail["diagram"]["route"] == ["calculate"] and detail["version"] == "1"
            assert detail["fields"] == [{"ref": data["fields"][0], "value": 41}]
            assert b"private_result" not in body
            activity = json.loads(get(f"{api}/executions/{history}/activity")[1])
            assert any(item["fields"] == data["fields"] for item in activity["items"])
            assert all(item["fields"] in ([], data["fields"]) for item in activity["items"])
            for suffix in ("", "/activity"):
                get(f"{api}/executions/{restricted}{suffix}", status=404)
            assert get(api + "/missing", status=404)[0] == "application/json"
            get(api + "/executions", status=400, headers={"Host": "outside.invalid"})
            browser(node, frontend, origin, history)
        for mode in ("committed", "attempts"):
            data = json.loads(run([python, fixture, "--seed", mode], outside, executor_env))
            shared_e2e(command, outside, env, data, node, frontend, mode)
    print("Wheel smoke passed: base import, Node-free CLI, HTML/JS/CSS, PostgreSQL visibility, Chromium")


if __name__ == "__main__":
    if len(sys.argv) == 3 and sys.argv[1] == "--seed":
        print(json.dumps(asyncio.run(seed(os.environ["BAGENTGRAPH_TEST_POSTGRES_DSN"], sys.argv[2]),
                                     loop_factory=asyncio.SelectorEventLoop)))
    else:
        parser = argparse.ArgumentParser()
        parser.add_argument("wheel", type=Path)
        smoke(parser.parse_args().wheel.resolve(), Path(__file__).resolve().parents[1] / "examples/presentation/frontend")
