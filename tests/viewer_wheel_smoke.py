"""Exercise the built wheel in two fresh venvs against a dedicated test database."""

import argparse
import asyncio
from html.parser import HTMLParser
import json
import os
from pathlib import Path
import shutil
import socket
import subprocess
import sys
from tempfile import TemporaryDirectory
from time import monotonic, sleep
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen
from uuid import uuid4


async def seed(dsn):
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


_BROWSER = """
const {chromium} = require('playwright');
const {expect} = require('@playwright/test');
(async () => {
  const browser = await chromium.launch();
  try {
    const page = await browser.newPage();
    await page.goto(process.env.WHEEL_ORIGIN);
    await page.getByRole('link', {name:'Grafos', exact:true}).click();
    await expect(page.getByRole('heading', {name:'Grafos', exact:true})).toBeVisible();
    await expect(page.getByText('calculate', {exact:true}).first()).toBeVisible();
    await page.getByRole('link', {name:'Ejecuciones', exact:true}).click();
    await page.getByRole('link', {name:'Ver detalle de ' + process.env.WHEEL_EXECUTION}).click();
    await expect(page.getByRole('heading', {name:'Detalle de ejecución'})).toBeVisible();
    await page.locator('summary', {hasText:'Registro de actividad'}).click();
    await expect(page.getByText('Campo aportado').first()).toBeVisible();
  } finally {
    await browser.close();
  }
})().catch(error => { console.error(error.message); process.exitCode = 1; });
"""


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
        data = json.loads(run([python, fixture, "--seed"], outside, env))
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

        with socket.socket() as listener:
            listener.bind(("127.0.0.1", 0))
            port = listener.getsockname()[1]
        origin = f"http://127.0.0.1:{port}"
        with subprocess.Popen([command, "ui", "--port", str(port)], cwd=outside, env=env,
                              stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL) as server:
            try:
                deadline = monotonic() + 15
                while True:
                    try:
                        content_type, html = get(origin)
                        break
                    except URLError:
                        assert server.poll() is None and monotonic() < deadline, "installed viewer failed to start"
                        sleep(0.15)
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
                browser_env = os.environ.copy()
                browser_env.pop("BAGENTGRAPH_TEST_POSTGRES_DSN", None)
                browser_env.update(WHEEL_ORIGIN=origin, WHEEL_EXECUTION=history)
                subprocess.run([node, "-e", _BROWSER], cwd=frontend, env=browser_env, check=True, timeout=30)
            finally:
                server.terminate()
                server.wait(timeout=10)
    print("Wheel smoke passed: base import, Node-free CLI, HTML/JS/CSS, PostgreSQL visibility, Chromium")


if __name__ == "__main__":
    if sys.argv[1:] == ["--seed"]:
        print(json.dumps(asyncio.run(seed(os.environ["BAGENTGRAPH_TEST_POSTGRES_DSN"]),
                                     loop_factory=asyncio.SelectorEventLoop)))
    else:
        parser = argparse.ArgumentParser()
        parser.add_argument("wheel", type=Path)
        smoke(parser.parse_args().wheel.resolve(), Path(__file__).resolve().parents[1] / "examples/presentation/frontend")
