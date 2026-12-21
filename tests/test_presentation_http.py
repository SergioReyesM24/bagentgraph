import asyncio

import httpx

from examples.combined_insurance import BIRTH_DATE, ROSTER
from examples.presentation.app import create_app


def ref(key):
    return {"key": key.key, "entity": key.entity, "scope": key.scope}


def test_http_returns_full_views_and_rejects_stale_or_removed_actions():
    async def scenario():
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=create_app()),
                                     base_url="http://test") as client:
            response = await client.post("/api/sessions")
            assert response.status_code == 201
            initial = response.json()
            assert initial["schemaVersion"] == 1
            url = "/api/sessions/" + initial["sessionId"]
            updated = await client.patch(url + "/data", json={
                "expectedRevision": initial["revision"],
                "changes": [{"ref": ref(BIRTH_DATE), "value": "1955-05-01"}],
            })
            assert updated.status_code == 200
            view = updated.json()
            assert view == (await client.get(url)).json()
            assert view["issues"] == [{
                "instanceId": ["life"], "code": "invalid_business_input",
                "message": "Revisa los datos para este producto.", "field": ref(BIRTH_DATE),
            }]
            old = await client.post(url + "/actions", json={
                "expectedRevision": initial["revision"], "instanceId": ["home"], "name": "confirm_quote",
            })
            assert old.status_code == 409
            assert old.json() == {"code": "revision_conflict", "view": view}
            wrong_target = await client.post(url + "/actions", json={
                "expectedRevision": view["revision"], "instanceId": ["life"], "name": "confirm_quote",
            })
            assert wrong_target.status_code == 403
            reduced = await client.patch(url + "/data", json={
                "expectedRevision": view["revision"],
                "changes": [{"ref": ref(ROSTER), "value": ["Eva", "Ana"]}],
            })
            assert reduced.status_code == 200
            reduced_view = reduced.json()
            rejected = await client.post(url + "/actions", json={
                "expectedRevision": reduced_view["revision"],
                "instanceId": ["policy", "insured", "Luis"], "name": "approve_insured",
            })
            assert rejected.status_code == 403
            assert (await client.get(url)).json() == reduced_view

    asyncio.run(scenario())


def test_http_rejects_bad_command_shapes_without_writing():
    async def scenario():
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=create_app()),
                                     base_url="http://test") as client:
            initial = (await client.post("/api/sessions")).json()
            url = "/api/sessions/" + initial["sessionId"]
            item = {"ref": ref(BIRTH_DATE), "value": "1985-05-01"}
            bad = [
                {"expectedRevision": True, "changes": [item]},
                {"expectedRevision": initial["revision"], "changes": [item, item]},
                {"expectedRevision": initial["revision"], "changes": [
                    {"ref": {**ref(BIRTH_DATE), "entity": "unknown"}, "value": "1985-05-01"},
                ]},
                {"expectedRevision": initial["revision"], "changes": [item], "actor": "admin"},
            ]
            for payload in bad:
                assert (await client.patch(url + "/data", json=payload)).status_code == 422
            assert (await client.get(url)).json() == initial

    asyncio.run(scenario())



def test_http_filters_fields_and_rejects_writes_for_server_selected_actor():
    from business_graph import Actor

    async def scenario():
        app = create_app(actor=Actor("reader", read_fields={BIRTH_DATE}))
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app),
                                     base_url="http://test") as client:
            response = await client.post("/api/sessions")
            assert response.status_code == 201
            initial = response.json()
            assert initial["groups"] == []
            assert initial["actions"] == []
            url = "/api/sessions/" + initial["sessionId"]
            for field, value in ((BIRTH_DATE, "1985-05-01"), (ROSTER, [])):
                refused = await client.patch(url + "/data", json={
                    "expectedRevision": initial["revision"],
                    "changes": [{"ref": ref(field), "value": value}],
                })
                assert refused.status_code == 403
            assert (await client.get(url)).json() == initial

    asyncio.run(scenario())


def test_chat_does_not_extend_the_application_actors_permissions():
    from business_graph import Actor

    async def scenario():
        app = create_app(actor=Actor("reader", read_fields={BIRTH_DATE}))
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://test",
        ) as client:
            initial = (await client.post("/api/sessions")).json()
            url = "/api/sessions/" + initial["sessionId"]
            response = await client.post(url + "/chat", json={
                "expectedRevision": initial["revision"], "message": "Mi fecha es 1985-05-01",
            })
            assert response.status_code == 200
            assert response.json()["view"] == initial
            assert (await client.get(url)).json() == initial

    asyncio.run(scenario())


def test_chat_provider_failure_returns_human_view_of_already_saved_changes():
    import json

    from examples.presentation.chat import ChatUnavailable
    from examples.presentation.demo import AREA

    class Interrupted:
        async def reply(self, message, turn):
            current = await turn.call("discover", "{}")
            result = await turn.call("provide_data", json.dumps({
                "expectedRevision": current["revision"],
                "changes": [{"ref": ref(AREA), "value": 140}],
            }))
            assert "error" not in result
            raise ChatUnavailable("private provider details")

    async def scenario():
        app = create_app(chat_runner=Interrupted())
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://test",
        ) as client:
            initial = (await client.post("/api/sessions")).json()
            url = "/api/sessions/" + initial["sessionId"]
            result = await client.post(url + "/chat", json={
                "expectedRevision": initial["revision"], "message": "Superficie ficticia de 140 m2",
            })
            assert result.status_code == 502
            assert "private provider details" not in result.text
            view = result.json()["view"]
            assert view == (await client.get(url)).json()
            assert view["revision"] == initial["revision"] + 1
            area = next(field for group in view["groups"] for field in group["fields"]
                        if field["ref"] == ref(AREA))
            assert area["value"] == 140

    asyncio.run(scenario())


def test_inspection_http_requires_explicit_access_and_exports_the_same_mermaid():
    async def scenario():
        routes = ("", "?view=definition&format=mermaid", "/events")
        for enabled in (False, True):
            async with httpx.AsyncClient(
                transport=httpx.ASGITransport(app=create_app(inspection=enabled)), base_url="http://test",
            ) as client:
                original = (await client.post("/api/sessions")).json()
                inspection = "/api/sessions/" + original["sessionId"] + "/inspection"
                for tail in routes:
                    assert (await client.get(inspection + tail)).status_code == (200 if enabled else 403)
                if enabled:
                    doc = (await client.get(inspection + "?view=definition")).json()
                    text = await client.get(inspection + "?view=definition&format=mermaid")
                    assert text.headers["content-type"].startswith("text/plain")
                    assert text.text == doc["mermaid"]
                    assert doc["projection"]["revision"] == original["revision"]
                    page = (await client.get(inspection + "/events?limit=1")).json()
                    cursor = page["nextCursor"]
                    next_page = (await client.get(inspection + "/events", params={
                        "limit": 1, "through": page["throughRevision"],
                        "afterRevision": cursor["revision"], "afterPosition": cursor["position"],
                    })).json()
                    assert page["events"] != next_page["events"]
                    assert (await client.get(inspection + "/events?afterRevision=0")).status_code == 422
                    assert (await client.get(inspection + "/events?limit=101")).status_code == 422

    asyncio.run(scenario())
