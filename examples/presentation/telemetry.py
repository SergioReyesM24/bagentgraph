"""Opt-in HTTP tracing for the demo, with an allowlist of span and log fields."""

import logging

from opentelemetry import trace
from opentelemetry.context import Context
from opentelemetry.trace.propagation.tracecontext import TraceContextTextMapPropagator
from starlette.datastructures import Headers
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from business_graph._telemetry import operation

_logger = logging.getLogger("bagentgraph.presentation")
_propagator = TraceContextTextMapPropagator()
_methods = frozenset({"GET", "POST", "PATCH", "PUT", "DELETE", "HEAD", "OPTIONS", "CONNECT", "TRACE"})


class RequestTelemetry:
    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        method = scope["method"] if scope["method"] in _methods else "_OTHER"
        parent = _propagator.extract(Headers(scope=scope), context=Context())
        status = 500

        async def observe_response(message: Message) -> None:
            nonlocal status
            if message["type"] == "http.response.start":
                status = message["status"]
            await send(message)

        with operation(
            method, context=parent, kind=trace.SpanKind.SERVER,
            attributes={"http.request.method": method},
        ) as span:
            try:
                await self.app(scope, receive, observe_response)
            finally:
                route = scope.get("route")
                template = getattr(route, "path", None)
                if template is not None:
                    span.update_name(f"{method} {template}")
                    span.set_attribute("http.route", template)
                span.set_attribute("http.response.status_code", status)
                if status >= 500:
                    span.set_status(trace.StatusCode.ERROR)
                context = span.get_span_context()
                if context.is_valid and not context.is_remote:
                    trace_id = f"{context.trace_id:032x}"
                    span_id = f"{context.span_id:016x}"
                    _logger.info(
                        "HTTP %s %s %d trace_id=%s span_id=%s",
                        method, template or "-", status, trace_id, span_id,
                        extra={"trace_id": trace_id, "span_id": span_id},
                    )
