import asyncio
from contextlib import asynccontextmanager
from datetime import UTC, datetime, timedelta

from httpx import ASGITransport, AsyncClient

from business_graph.postgres import PostgresExecutionStore
from examples.agent_executions import AMOUNT, CONFIRMED_BY, PREMIUM, QUOTE, REVIEW
from examples.durable_pods.app import create_app
from examples.durable_agent_postgres import migrate_owners
from examples.durable_viewer.traces import migrate_traces
from test_postgres_store import isolated_dsn, run_db


@asynccontextmanager
async def viewer_lab(monkeypatch, *, viewer=True, traces=True):
    async with isolated_dsn() as dsn, PostgresExecutionStore(dsn) as store:
        for key, value in {
            "DATABASE_URL": dsn, "POD_NAME": "test-pod", "POD_UID": "test-uid",
            "LAB_AGENT_TOKEN": "agent", "LAB_HUMAN_TOKEN": "human", "LAB_STRANGER_TOKEN": "stranger",
            "LAB_VIEWER_TOKEN": "viewer", "LAB_VIEWER_STRANGER_TOKEN": "viewer-stranger",
        }.items():
            monkeypatch.setenv(key, value)
        await store.migrate()
        await migrate_owners(store)
        if traces:
            await migrate_traces(store)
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
