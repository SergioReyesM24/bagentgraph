import asyncio
import logging

import httpx
import pytest

pytest.importorskip("opentelemetry.sdk.trace")

from opentelemetry import trace
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import SimpleSpanProcessor
from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter

from examples.presentation.app import create_app
from examples.presentation.chat import ChatUnavailable
from test_postgres_store import isolated_dsn, run_db


TRACE_ID = "0123456789abcdef0123456789abcdef"
PARENT_ID = "0123456789abcdef"
ROUTE = "/api/sessions/{session_id}/chat"


@pytest.fixture
def exporter(monkeypatch):
    provider = TracerProvider()
    exporter = InMemorySpanExporter()
    provider.add_span_processor(SimpleSpanProcessor(exporter))
    monkeypatch.setattr(trace, "get_tracer_provider", lambda: provider)
    try:
        yield exporter
    finally:
        provider.shutdown()


async def chat_request(app, exporter):
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
        initial = (await client.post("/api/sessions")).json()
        exporter.clear()
        response = await client.post(
            f"/api/sessions/{initial['sessionId']}/chat?token=secret-query", json={
                "expectedRevision": initial["revision"], "message": "secret-message 1985-05-01",
            },
            headers={
                "traceparent": f"00-{TRACE_ID}-{PARENT_ID}-01", "tracestate": "vendor=test",
                "authorization": "Bearer secret-credential",
            },
        )
        return initial, response


def assert_trace(exporter, caplog, session_id):
    spans = exporter.get_finished_spans()
    server = next(span for span in spans if span.kind == trace.SpanKind.SERVER)
    turn = next(span for span in spans if span.name == "bagentgraph.chat.turn")
    tool = next(span for span in spans if span.name == "bagentgraph.tool.provide_data")
    assert server.name == f"POST {ROUTE}"
    assert dict(server.attributes) == {
        "http.route": ROUTE, "http.request.method": "POST", "http.response.status_code": 200,
    }
    assert server.parent.span_id == int(PARENT_ID, 16)
    assert server.parent.is_remote
    assert server.context.trace_state.get("vendor") == "test"
    assert all(span.context.trace_id == int(TRACE_ID, 16) for span in spans)
    assert turn.parent.span_id == server.context.span_id
    assert tool.parent.span_id == turn.context.span_id
    records = [record for record in caplog.records if getattr(record, "trace_id", None) == TRACE_ID]
    assert len(records) == 1
    assert records[0].span_id == f"{server.context.span_id:016x}"
    serialized = caplog.text + "".join(span.to_json() for span in spans)
    for secret in (
        session_id, "secret-query", "secret-message", "1985-05-01", "secret-credential",
        "birth_date", "expectedRevision",
    ):
        assert secret not in serialized
    return spans, tool


def test_http_chat_spans_and_logs(monkeypatch, exporter, caplog):
    monkeypatch.setenv("BUSINESS_GRAPH_TELEMETRY", "1")
    caplog.set_level(logging.INFO, logger="bagentgraph.presentation")
    initial, response = asyncio.run(chat_request(create_app(), exporter))
    assert response.status_code == 200
    assert response.json()["view"]["revision"] == initial["revision"] + 1
    assert_trace(exporter, caplog, initial["sessionId"])


def test_http_instrumentation_disabled(monkeypatch, exporter, caplog):
    monkeypatch.delenv("BUSINESS_GRAPH_TELEMETRY", raising=False)
    caplog.set_level(logging.INFO, logger="bagentgraph.presentation")
    initial, response = asyncio.run(chat_request(create_app(), exporter))
    assert response.status_code == 200
    assert response.json()["view"]["revision"] == initial["revision"] + 1
    spans = exporter.get_finished_spans()
    assert any(span.name == "bagentgraph.tool.provide_data" for span in spans)
    assert all(span.kind != trace.SpanKind.SERVER and span.context.trace_id != int(TRACE_ID, 16) for span in spans)
    assert not caplog.records


def test_http_without_provider(monkeypatch, caplog):
    monkeypatch.setenv("BUSINESS_GRAPH_TELEMETRY", "1")
    monkeypatch.setattr(trace, "get_tracer_provider", trace.NoOpTracerProvider)
    caplog.set_level(logging.INFO, logger="bagentgraph.presentation")
    exporter = InMemorySpanExporter()
    initial, response = asyncio.run(chat_request(create_app(), exporter))
    assert response.status_code == 200
    assert response.json()["view"]["revision"] == initial["revision"] + 1
    assert not caplog.records
    assert not exporter.get_finished_spans()


def test_error_span_omits_exception_details(monkeypatch, exporter):
    class UnavailableChat:
        async def reply(self, message, turn):
            raise ChatUnavailable(f"private error {message}")

    monkeypatch.setenv("BUSINESS_GRAPH_TELEMETRY", "1")
    _, response = asyncio.run(chat_request(create_app(chat_runner=UnavailableChat()), exporter))
    assert response.status_code == 502
    spans = exporter.get_finished_spans()
    for name in (f"POST {ROUTE}", "bagentgraph.chat.turn"):
        span = next(span for span in spans if span.name == name)
        assert span.status.status_code == trace.StatusCode.ERROR
        assert span.status.description is None
        assert not span.events
    assert all("private error" not in span.to_json() for span in spans)


def test_postgres_chat_trace(monkeypatch, exporter, caplog):
    monkeypatch.setenv("BUSINESS_GRAPH_TELEMETRY", "1")
    caplog.set_level(logging.INFO, logger="bagentgraph.presentation")

    async def scenario():
        async with isolated_dsn() as dsn:
            app = create_app(postgres_dsn=dsn)
            async with app.router.lifespan_context(app):
                initial, response = await chat_request(app, exporter)
                assert response.status_code == 200
                assert response.json()["view"]["revision"] == initial["revision"] + 1
                spans, tool = assert_trace(exporter, caplog, initial["sessionId"])
                write = next(span for span in spans if span.name == "bagentgraph.composed_session.provide_data")
                commit = next(span for span in spans if span.name == "bagentgraph.postgres.commit")
                assert write.parent.span_id == tool.context.span_id
                assert commit.parent.span_id == write.context.span_id
                # Keep the optional console sample independent of request/persistence data.
                for span in spans:
                    print(f"{span.name} trace={span.context.trace_id:032x} span={span.context.span_id:016x} "
                          f"parent={span.parent.span_id:016x}")

    run_db(scenario())
