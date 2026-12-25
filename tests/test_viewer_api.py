import asyncio
from collections import Counter
from contextlib import asynccontextmanager
from dataclasses import replace
from datetime import UTC, datetime, timedelta
import json
import os
from pathlib import Path
import subprocess
import sys

from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient

from business_graph import Actor, Graph
from business_graph.persistence import GraphRef
from business_graph.postgres import PostgresExecutionStore
from examples.agent_executions import AGENT, AMOUNT, CONFIRMED_BY, HUMAN, PREMIUM, PRIORITY, QUOTE, REVIEW, definitions
from examples.durable_pods.app import create_app, migrate
from examples.durable_pods.graph_examples import EXAMPLE_GRAPHS
from examples.durable_agent_postgres import DurableDemoAccess, migrate_owners
from examples.durable_viewer.api import ViewerIdentity, router
from test_postgres_store import isolated_dsn, run_db


@asynccontextmanager
async def viewer_lab(monkeypatch, *, viewer=True, traces=True):
    async with isolated_dsn() as dsn, PostgresExecutionStore(dsn) as store:
        for key, value in {
            "DATABASE_URL": dsn, "POD_NAME": "test-pod", "POD_UID": "test-uid",
            "LAB_AGENT_TOKEN": "agent", "LAB_HUMAN_TOKEN": "human", "LAB_STRANGER_TOKEN": "stranger",
            "LAB_VIEWER_TOKEN": "viewer", "LAB_VIEWER_STRANGER_TOKEN": "viewer-stranger",
            "LAB_VIEWER_TRACES": "1" if traces else "0",
        }.items():
            monkeypatch.setenv(key, value)
        await migrate()
        app = create_app(viewer_enabled=viewer, trace_enabled=traces)
        async with app.router.lifespan_context(app):
            async with AsyncClient(transport=ASGITransport(app=app), base_url="http://lab") as client:
                yield app, client, store


def headers(token):
    return {"Authorization": f"Bearer {token}"}


async def start(client, graph=QUOTE, token="agent"):
    response = await client.post(f"/start/{graph}", headers=headers(token))
    assert response.status_code == 200, response.text
    return response.json()["result"]["sessionId"]


async def provide(client, execution, amount, revision):
    response = await client.post(
        f"/data/{execution}", headers=headers("agent"), json={"revision": revision, "amount": amount},
    )
    assert response.status_code == 200, response.text
    return response.json()["result"]["revision"]


def test_graph_definitions_from_postgres_without_sessions(monkeypatch):
    async def run():
        base = "/api/viewer/graphs"
        async with AsyncClient(transport=ASGITransport(app=create_app()), base_url="http://lab") as client:
            assert (await client.get(base, headers=headers("viewer"))).status_code == 404

        async with viewer_lab(monkeypatch) as (app, client, _):
            denied = await client.get(base)
            assert denied.status_code == 401
            assert denied.headers["cache-control"] == "no-store"
            auth = headers("viewer")
            response = await client.get(base, headers=auth)
            assert response.status_code == 200
            assert response.headers["cache-control"] == "no-store"
            items = response.json()["items"]
            assert {f"{item['graph']}@{item['version']}" for item in items} == set(EXAMPLE_GRAPHS) | {QUOTE, REVIEW}
            assert len(items) >= 12
            for item in items:
                if f"{item['graph']}@{item['version']}" not in EXAMPLE_GRAPHS:
                    continue
                graph = item["diagram"]
                assert graph["inputFields"] and any(node["writes"] for node in graph["nodes"])
                branches = Counter(edge["source"] for edge in graph["transitions"] if edge["conditional"])
                assert max(branches.values()) > 1
                assert all(edge["reads"] for edge in graph["transitions"] if edge["conditional"])
            quote = next(item["diagram"] for item in items if item["graph"] == "quote")
            assert quote["initialNode"] == "calculate"
            assert quote["inputFields"] == [{"key": AMOUNT.key, "entity": AMOUNT.entity, "scope": AMOUNT.scope}]
            calculate, confirmation = quote["nodes"]
            assert calculate["initial"] and calculate["reads"] == quote["inputFields"]
            assert calculate["writes"][0]["key"] == PREMIUM.key
            assert not confirmation["writes"] and "state" not in calculate
            assert quote["transitions"] == [{
                "source": calculate["diagramId"], "target": confirmation["diagramId"],
                "conditional": False, "reads": [],
            }]
            assert CONFIRMED_BY.key not in response.text
            restricted = await client.get(base, headers=headers("viewer-stranger"))
            assert restricted.status_code == 200
            assert {item["graph"] for item in restricted.json()["items"]} == {"quote", "review"}
            assert all(field.key not in restricted.text for field in (PREMIUM, PRIORITY, CONFIRMED_BY))
            identity = app.state.viewer_identities[auth["Authorization"]]
            app.state.viewer_identities[auth["Authorization"]] = replace(identity, graphs=frozenset({REVIEW}))
            app.state.access.grants[identity.actor.id] = {QUOTE}
            assert (await client.get(base, headers=auth)).json() == {"items": []}
            app.state.access.grants[identity.actor.id].add(REVIEW)
            assert [item["graph"] for item in (await client.get(base, headers=auth)).json()["items"]] == ["review"]
            assert not app.state.calls
    run_db(run())


def test_opt_in_owner_listing(monkeypatch):
    async def run():
        async with viewer_lab(monkeypatch, viewer=False, traces=False) as (_, client, _):
            assert (await client.get("/api/viewer/executions", headers=headers("viewer"))).status_code == 404
        async with viewer_lab(monkeypatch) as (app, client, _):
            own = await start(client)
            other = await start(client, token="stranger")
            assert (await client.get("/api/viewer/executions")).status_code == 401
            result = await client.get("/api/viewer/executions", headers=headers("viewer"))
            assert result.headers["cache-control"] == "no-store"
            assert [item["id"] for item in result.json()["items"]] == [own]
            assert [item["id"] for item in (await client.get(
                "/api/viewer/executions", headers=headers("viewer-stranger"),
            )).json()["items"]] == [other]
            for suffix in ("", "/activity"):
                foreign = await client.get(f"/api/viewer/executions/{other}{suffix}", headers=headers("viewer"))
                absent = await client.get(f"/api/viewer/executions/missing{suffix}", headers=headers("viewer"))
                assert (foreign.status_code, foreign.json()) == (absent.status_code, absent.json()) == (
                    404, {"detail": "Execution unavailable"},
                )
            discover = await client.get(f"/discover/{own}", headers=headers("agent"))
            assert discover.status_code == 200
            await asyncio.wait_for(app.state.activity_sink._queue.join(), timeout=5)
            activity = (await client.get(
                f"/api/viewer/executions/{own}/activity?type=attempts", headers=headers("viewer"),
            )).json()
            assert {item["name"] for item in activity["items"]} == {"start", "discover"}
    run_db(run())


def test_listing_filters_pagination_and_snapshot_projection(monkeypatch):
    async def run():
        async with viewer_lab(monkeypatch) as (_, client, store):
            first = await start(client)
            second = await start(client)
            review = await start(client, REVIEW)
            revision = await provide(client, first, 120, 0)
            assert revision == 1
            confirmed = await client.post(
                f"/action/{first}", headers=headers("human"), json={"revision": 1, "name": "confirm_quote"},
            )
            assert confirmed.status_code == 200
            base = "/api/viewer/executions"
            auth = headers("viewer")
            page = (await client.get(base, params={"graph": "quote", "version": "1", "limit": 1}, headers=auth)).json()
            assert page["items"][0]["id"] == first
            next_page = (await client.get(base, params={
                "graph": "quote", "version": "1", "limit": 1, "cursor": page["nextCursor"],
            }, headers=auth)).json()
            assert [item["id"] for item in next_page["items"]] == [second]
            assert next_page["nextCursor"] is None
            assert (await client.get(base, params={"status": "COMPLETED"}, headers=auth)).json()["items"][0]["id"] == first
            assert (await client.get(base, params={"graph": "review"}, headers=auth)).json()["items"][0]["id"] == review
            assert not (await client.get(base, params={"version": "missing"}, headers=auth)).json()["items"]
            now = datetime.now(UTC)
            assert not (await client.get(base, params={"from": (now + timedelta(days=1)).isoformat()}, headers=auth)).json()["items"]
            assert (await client.get(base, params={"from": "2024-01-01"}, headers=auth)).status_code == 422
            assert (await client.get(base, params={"limit": 101}, headers=auth)).status_code == 422
            assert (await client.get(base, params={"cursor": page["nextCursor"]}, headers=auth)).status_code == 422
            detail = (await client.get(f"{base}/{first}", headers=auth)).json()
            assert detail["revision"] == 2 and detail["status"] == "COMPLETED"
            assert detail["diagram"]["currentNode"] == detail["currentNode"]
            assert {item["ref"]["key"] for item in detail["fields"]} == {AMOUNT.key, PREMIUM.key}
            assert CONFIRMED_BY.key not in str(detail)
            for node in detail["diagram"]["nodes"]:
                assert all(ref["key"] != CONFIRMED_BY.key for ref in node["reads"] + node["writes"])
            assert (await client.get(f"{base}/{second}", headers=auth)).json()["fields"] == []

            # A stored null remains a present field. Missing fields are omitted.
            async with store.transaction() as connection:
                await connection.execute("""
                    UPDATE bagentgraph_execution SET snapshot = jsonb_set(snapshot, '{data}',
                        (SELECT jsonb_agg(CASE WHEN pair->0->>'key' = 'amount'
                            THEN jsonb_build_array(pair->0, 'null'::jsonb) ELSE pair END)
                           FROM jsonb_array_elements(snapshot->'data') pair))
                    WHERE id = %s
                    """, (first,))
            fields = (await client.get(f"{base}/{first}", headers=auth)).json()["fields"]
            assert {"ref": {"key": "amount", "entity": "request", "scope": "input"}, "value": None} in fields
    run_db(run())


async def write_catalog_executions(dsn):
    first = definitions()[QUOTE]
    second = Graph(
        initial="calculate", fields=tuple(first.fields.values()), input_fields=(AMOUNT,),
        nodes=(first.nodes["calculate"],),
    )
    registry = {GraphRef("quote", "1"): first, GraphRef("quote", "2"): second}
    async with PostgresExecutionStore(dsn) as store:
        await store.migrate()
        await migrate_owners(store)
        await store.publish_graphs(registry)
        access = DurableDemoAccess(store, graphs={QUOTE: first, "quote@2": second, "quote@0": first})
        access.grants[AGENT.id] = {QUOTE, "quote@2", "quote@0"}
        ids = {}
        for version in ("0", "1", "2"):
            execution = await access.start(f"quote@{version}", actor=AGENT)
            assert execution is not None
            session = execution.session
            await session.provide_data(values={AMOUNT: 120}, actor=AGENT, expected_revision=0)
            if version != "2":
                await session.perform_action(action="confirm_quote", actor=HUMAN, expected_revision=1)
            ids[version] = session.id
        # Exercise the event-based fallback for snapshots without a node summary.
        async with store.transaction() as connection:
            await connection.execute("""
                UPDATE bagentgraph_execution SET snapshot = snapshot - 'node_facts' WHERE id = %s
                """, (ids["1"],))
    return ids


def test_independent_viewer_reads_exact_versions_and_activity_without_historical_topology():
    async def run():
        async with isolated_dsn() as dsn:
            root = Path(__file__).resolve().parents[1]
            worker = await asyncio.to_thread(
                subprocess.run, [sys.executable, str(Path(__file__).resolve())],
                cwd=root, env={**os.environ, "PYTHONPATH": str(root), "BAGENTGRAPH_TEST_POSTGRES_DSN": dsn},
                capture_output=True, timeout=30,
            )
            assert worker.returncode == 0
            ids = json.loads(worker.stdout)
            async with PostgresExecutionStore(dsn) as reader:
                app = FastAPI()
                app.include_router(router)
                app.state.viewer_store = reader
                app.state.pod = None
                app.state.trace_enabled = False
                app.state.access = DurableDemoAccess(reader, graphs={})
                allowed = frozenset(f"quote@{version}" for version in ids)
                owner = Actor("reader", read_fields={AMOUNT})
                foreign = Actor("foreign", read_fields={AMOUNT})
                for actor, account in ((owner, "account-a"), (foreign, "account-b")):
                    app.state.access.principals[actor.id] = account
                    app.state.access.grants[actor.id] = allowed
                app.state.viewer_identities = {
                    "Bearer reader": ViewerIdentity("account-a", allowed, owner),
                    "Bearer foreign": ViewerIdentity("account-b", allowed, foreign),
                }
                async with AsyncClient(transport=ASGITransport(app=app), base_url="http://lab") as client:
                    auth = headers("reader")
                    catalog = (await client.get("/api/viewer/graphs", headers=auth)).json()
                    assert [item["version"] for item in catalog["items"]] == ["1", "2"]
                    base = "/api/viewer/executions"
                    listing = (await client.get(base, headers=auth)).json()
                    assert {item["id"] for item in listing["items"]} == set(ids.values())
                    for version, expected in (("1", ["calculate", "confirmation"]), ("2", ["calculate"])):
                        response = await client.get(f"{base}/{ids[version]}", headers=auth)
                        assert response.status_code == 200
                        detail = response.json()
                        assert detail["topologyState"] == "available" and detail["version"] == version
                        assert [node["id"] for node in detail["diagram"]["nodes"]] == expected
                        assert [node["state"] for node in detail["diagram"]["nodes"]] == ["COMPLETED"] * len(expected)
                        assert detail["diagram"]["route"] == expected
                        assert [field["ref"]["key"] for field in detail["fields"]] == [AMOUNT.key]
                        assert CONFIRMED_BY.key not in response.text and PREMIUM.key not in response.text

                    historic = f"{base}/{ids['0']}"
                    response = await client.get(historic, headers=auth)
                    assert response.status_code == 200
                    detail = response.json()
                    assert detail["version"] == "0" and detail["status"] == "COMPLETED"
                    assert detail["topologyState"] == "unavailable" and detail["diagram"] is None
                    assert detail["fields"] == []
                    activity = await client.get(f"{historic}/activity", headers=auth)
                    assert activity.status_code == 200
                    assert {item["type"] for item in activity.json()["items"]} == {"committed"}
                    assert {field["key"] for item in activity.json()["items"] for field in item["fields"]} == {AMOUNT.key}
                    for path in (historic, f"{historic}/activity"):
                        assert (await client.get(path, headers=headers("foreign"))).status_code == 404

    run_db(run())


if __name__ == "__main__":
    print(json.dumps(run_db(write_catalog_executions(os.environ["BAGENTGRAPH_TEST_POSTGRES_DSN"]))))
