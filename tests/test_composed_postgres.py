import asyncio

import httpx

from examples.combined_insurance import BIRTH_DATE, ROSTER
from examples.presentation.app import create_app
from examples.presentation.chat import DemoChat
from examples.presentation.demo import AREA
from test_postgres_store import isolated_dsn, run_db
from test_presentation_http import ref


def shared_values(view):
    return {
        field["ref"]["key"]: field.get("value") for group in view["groups"]
        for field in group["fields"] if field["instanceId"] is None
    }


def test_insurance_composition_survives_backend_restart(monkeypatch):
    async def scenario():
        from business_graph.postgres import PostgresExecutionStore

        def backend(dsn):
            app = create_app(postgres_dsn=dsn, chat_runner=DemoChat(), inspection=True)
            client = httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test")
            return client, app.router.lifespan_context(app)

        async with isolated_dsn() as dsn:
            client, lifespan = backend(dsn)
            async with lifespan, client:
                response = await client.post("/api/sessions")
                assert response.status_code == 201
                initial = response.json()
                url = "/api/sessions/" + initial["sessionId"]
                response = await client.patch(url + "/data", json={
                    "expectedRevision": initial["revision"],
                    "changes": [{"ref": ref(BIRTH_DATE), "value": "1985-05-01"}],
                })
                assert response.status_code == 200
                response = await client.post(url + "/chat", json={
                    "expectedRevision": response.json()["revision"], "message": "La vivienda tiene 140 m2",
                })
                assert response.status_code == 200
                response = await client.post(url + "/actions", json={
                    "expectedRevision": response.json()["view"]["revision"],
                    "instanceId": ["home"], "name": "confirm_quote",
                })
                assert response.status_code == 200
                before = response.json()
                revision = before["revision"]
                values = shared_values(before)
                assert values[BIRTH_DATE.key] == "1985-05-01"
                assert values[AREA.key] == 140
                assert {item["title"]: item["status"] for item in before["instances"][:2]} == {
                    "Hogar": "COMPLETED", "Vida": "WAITING",
                }
                inspection = (await client.get(url + "/inspection")).json()
                history = (await client.get(url + "/inspection/events?limit=100")).json()
                assert history["throughRevision"] == revision

            client, lifespan = backend(dsn)
            async with lifespan, client:
                response = await client.get(url)
                assert response.status_code == 200
                assert response.json() == before
                assert (await client.get(url + "/inspection")).json() == inspection
                assert (await client.get(url + "/inspection/events?limit=100")).json() == history

                response = await client.post(url + "/actions", json={
                    "expectedRevision": revision, "instanceId": ["life"], "name": "confirm_quote",
                })
                assert response.status_code == 200
                current = response.json()
                assert current["revision"] == revision + 1
                assert next(item for item in current["instances"] if item["id"] == ["life"])["status"] == "COMPLETED"
                journal = (await client.get(url + "/inspection/events?limit=100")).json()

                def patch(revision, area, people):
                    return client.patch(url + "/data", json={
                        "expectedRevision": revision,
                        "changes": [{"ref": ref(AREA), "value": area}, {"ref": ref(ROSTER), "value": people}],
                    })

                stale = await patch(revision, 250, ["Eva"])
                assert stale.status_code == 409
                assert stale.json() == {"code": "revision_conflict", "view": current}
                assert (await client.get(url)).json() == current
                assert (await client.get(url + "/inspection/events?limit=100")).json() == journal

                # Force both requests to prepare a draft before either reaches PostgreSQL.
                barrier = asyncio.Barrier(2)
                commit = PostgresExecutionStore.commit

                async def race_commit(store, record, expected_revision, events):
                    await barrier.wait()
                    await commit(store, record, expected_revision, events)

                monkeypatch.setattr(PostgresExecutionStore, "commit", race_commit)
                first, second = await asyncio.wait_for(asyncio.gather(
                    patch(current["revision"], 200, ["Ana"]),
                    patch(current["revision"], 300, ["Eva"]),
                ), timeout=10)
                assert sorted([first.status_code, second.status_code]) == [200, 409]
                winner, loser = (first, second) if first.status_code == 200 else (second, first)
                saved = winner.json()
                assert loser.json() == {"code": "revision_conflict", "view": saved}
                assert saved["revision"] == current["revision"] + 1
                assert (await client.get(url)).json() == saved
                values = shared_values(saved)
                area, people = (200, ["Ana"]) if winner is first else (300, ["Eva"])
                assert (values[AREA.key], values[ROSTER.key]) == (area, people)
                assert [item["id"][-1] for item in saved["instances"] if len(item["id"]) == 3] == (
                    people
                )
                last = journal["events"][-1]
                response = await client.get(url + "/inspection/events", params={
                    "afterRevision": last["revision"], "afterPosition": last["position"],
                })
                assert response.status_code == 200
                events = response.json()["events"]
                assert {event["revision"] for event in events} == {saved["revision"]}
                assert {
                    tuple(event["instanceId"]) for event in events if event["type"] == "instance_removed"
                } == {("policy", "insured", person) for person in ["Ana", "Eva", "Luis"] if person not in people}

    run_db(scenario())
