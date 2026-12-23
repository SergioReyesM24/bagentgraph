import asyncio
from datetime import UTC, datetime, timedelta
from uuid import uuid4

from psycopg.types.json import Jsonb

from business_graph import Actor
from business_graph.fields import field_identity
from examples.agent_executions import AMOUNT, CONFIRMED_BY, QUOTE
from examples.durable_viewer.api import ViewerIdentity
from test_postgres_store import run_db
from test_viewer_api import headers, provide, start, viewer_lab


async def activity(client, execution, *, token="viewer", **params):
    response = await client.get(
        f"/api/viewer/executions/{execution}/activity", headers=headers(token), params=params,
    )
    assert response.status_code == 200, response.text
    return response.json()


def test_timeline_evidence_and_repeatable_mixed_pages(monkeypatch):
    async def run():
        async with viewer_lab(monkeypatch) as (app, client, store):
            execution = await start(client)
            assert await provide(client, execution, 120, 0) == 1
            assert await provide(client, execution, 120, 1) == 1
            conflict = await client.post(
                f"/data/{execution}", headers=headers("agent"), json={"revision": 0, "amount": 125},
            )
            assert conflict.status_code == 409
            assert (await client.get(f"/discover/{execution}", headers=headers("agent"))).status_code == 200
            await asyncio.wait_for(app.state.activity_sink._queue.join(), timeout=5)

            # Equal timestamps exercise the source and stable-key tie breakers.
            stamp = datetime(2025, 1, 1, tzinfo=UTC)
            async with store.transaction() as connection:
                await connection.execute("""
                    UPDATE bagentgraph_event SET payload = jsonb_set(payload, '{timestamp}', to_jsonb(%s::text))
                     WHERE execution_id = %s
                    """, (stamp.isoformat(), execution))
                await connection.execute("""
                    UPDATE bagentgraph_tool_activity SET happened_at = %s WHERE execution_id = %s
                    """, (stamp, execution))
                # Preserve an uncertain observation while durable evidence still confirms the operation.
                await connection.execute("""
                    UPDATE bagentgraph_tool_activity SET payload =
                        jsonb_set(jsonb_set(payload, '{outcome}', '"uncertain"'), '{published_revision}', 'null')
                     WHERE execution_id = %s AND payload->>'tool' = 'provide_data'
                       AND payload->>'outcome' = 'committed'
                    """, (execution,))
                await connection.execute("""
                    UPDATE bagentgraph_event SET payload = payload - 'operationId'
                     WHERE execution_id = %s AND revision = 0 AND position = 0
                    """, (execution,))

            complete = await activity(client, execution, limit=100)
            items = complete["items"]
            assert complete["traceState"] == "available" and complete["revision"] == 1
            attempts = [item for item in items if item["type"] == "attempt"]
            assert {item["outcome"] for item in attempts} == {"committed", "uncertain", "no_change", "conflict", "read"}
            uncertain, = [item for item in attempts if item["outcome"] == "uncertain"]
            assert uncertain["confirmedRevision"] == 1 and uncertain["operationId"]
            assert all(item["confirmedRevision"] is None for item in attempts if item["outcome"] in {"no_change", "conflict", "read"})
            assert any(item["type"] == "committed" and item["operationId"] is None for item in items)
            assert next(item for item in attempts if item["outcome"] == "conflict")["actualRevision"] == 1

            page = await activity(client, execution, limit=2)
            cursor = page["nextCursor"]
            assert cursor
            # New events and backdated attempts must stay outside the original view.
            confirmed = await client.post(
                f"/action/{execution}", headers=headers("human"), json={"revision": 1, "name": "confirm_quote"},
            )
            assert confirmed.status_code == 200
            await asyncio.wait_for(app.state.activity_sink._queue.join(), timeout=5)
            async with store.transaction() as connection:
                for offset in (-1, 1):
                    operation = uuid4().hex
                    payload = {
                        "operation_id": operation, "execution_id": execution, "actor": "agent",
                        "tool": "discover", "outcome": "read", "fields": [],
                    }
                    await connection.execute("""
                        INSERT INTO bagentgraph_tool_activity
                            (execution_id, sequence, operation_id, happened_at, payload)
                        SELECT %s, COALESCE(max(sequence), 0) + 1, %s, %s, %s
                          FROM bagentgraph_tool_activity WHERE execution_id = %s
                        """, (execution, operation, stamp + timedelta(days=offset), Jsonb(payload), execution))
            seen = page["items"][:]
            while cursor:
                next_page = await activity(client, execution, revision=1, limit=2, cursor=cursor)
                seen.extend(next_page["items"])
                cursor = next_page["nextCursor"]
            assert [item["id"] for item in seen] == [item["id"] for item in items]
            assert len({item["id"] for item in seen}) == len(seen)
            refreshed = await activity(client, execution, limit=100)
            assert refreshed["revision"] == 2 and len(refreshed["items"]) > len(items)
            for kind, expected in (("attempts", "attempt"), ("committed", "committed")):
                filtered = await activity(client, execution, type=kind, limit=100)
                assert filtered["items"] and all(item["type"] == expected for item in filtered["items"])
            base = f"/api/viewer/executions/{execution}/activity"
            for params in ({"cursor": page["nextCursor"], "type": "committed"},
                           {"cursor": page["nextCursor"], "revision": 2},
                           {"cursor": "not-a-cursor"}, {"revision": 99}, {"limit": 101}):
                assert (await client.get(base, headers=headers("viewer"), params=params)).status_code == 422
    run_db(run())


def test_trace_failure_and_field_permissions_preserve_durable_history(monkeypatch):
    async def run():
        async with viewer_lab(monkeypatch) as (app, client, store):
            execution = await start(client)
            await provide(client, execution, 120, 0)
            response = await client.post(
                f"/action/{execution}", headers=headers("human"), json={"revision": 1, "name": "confirm_quote"},
            )
            assert response.status_code == 200
            await asyncio.wait_for(app.state.activity_sink._queue.join(), timeout=5)
            identity = Actor("limited-viewer", read_fields={AMOUNT})
            app.state.viewer_identities["Bearer limited"] = ViewerIdentity("account-a", frozenset({QUOTE}), identity)
            app.state.access.principals[identity.id] = "account-a"
            app.state.access.grants[identity.id] = {QUOTE}
            async with store.transaction() as connection:
                await connection.execute("""
                    UPDATE bagentgraph_tool_activity
                       SET payload = jsonb_set(payload, '{fields}', %s)
                     WHERE execution_id = %s
                    """, (Jsonb([field_identity(AMOUNT), field_identity(CONFIRMED_BY)]), execution))
            restricted = await activity(client, execution, token="limited", limit=100)
            assert CONFIRMED_BY.key not in str(restricted)
            assert all(field == field_identity(AMOUNT) for item in restricted["items"] for field in item["fields"])
            # A hidden event cannot be used as evidence for a visible attempt.
            async with store.transaction() as connection:
                await connection.execute("""
                    UPDATE bagentgraph_event SET payload = jsonb_set(payload, '{field}', %s)
                     WHERE execution_id = %s AND revision = 1
                    """, (Jsonb(field_identity(CONFIRMED_BY)), execution))
            restricted = await activity(client, execution, token="limited", limit=100)
            attempt = next(item for item in restricted["items"] if item["name"] == "provide_data")
            assert attempt["confirmedRevision"] is None
            assert not any(item["revision"] == 1 for item in restricted["items"] if item["type"] == "committed")
            page = await activity(client, execution, limit=1)
            assert page["nextCursor"]
            async with store.transaction() as connection:
                await connection.execute("ALTER TABLE bagentgraph_tool_activity RENAME TO unavailable_activity")
            try:
                stale = await activity(client, execution, cursor=page["nextCursor"], limit=1)
                assert stale["traceState"] == "unavailable" and stale["refreshRequired"] and stale["items"] == []
                fallback = await activity(client, execution, limit=100)
                assert fallback["traceState"] == "unavailable" and not fallback["refreshRequired"]
                assert fallback["items"] and all(item["type"] == "committed" for item in fallback["items"])
            finally:
                async with store.transaction() as connection:
                    await connection.execute("ALTER TABLE unavailable_activity RENAME TO bagentgraph_tool_activity")
            recovered = await activity(client, execution, limit=100)
            assert recovered["traceState"] == "available"
            assert {item["type"] for item in recovered["items"]} == {"attempt", "committed"}
        async with viewer_lab(monkeypatch, traces=False) as (_, client, _):
            execution = await start(client)
            result = await activity(client, execution)
            assert result["traceState"] == "disabled"
            assert result["items"] and all(item["type"] == "committed" for item in result["items"])
    run_db(run())
