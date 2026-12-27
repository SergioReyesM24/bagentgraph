"""Trace operation boundaries through the host's OpenTelemetry provider."""

from collections.abc import Awaitable, Callable
from contextlib import contextmanager
from functools import wraps

try:
    from opentelemetry import trace
except ImportError:
    trace = None


@contextmanager
def operation(name, **options):
    if trace is None:
        yield None
        return
    with trace.get_tracer("bagentgraph").start_as_current_span(
        name, record_exception=False, set_status_on_exception=False, **options,
    ) as span:
        try:
            yield span
        except Exception:
            span.set_status(trace.StatusCode.ERROR)
            raise


def traced[**P, T](name: str) -> Callable[[Callable[P, Awaitable[T]]], Callable[P, Awaitable[T]]]:
    def decorate(method: Callable[P, Awaitable[T]]) -> Callable[P, Awaitable[T]]:
        if trace is None:
            return method

        @wraps(method)
        async def invoke(*args: P.args, **kwargs: P.kwargs) -> T:
            with operation(name):
                return await method(*args, **kwargs)

        return invoke

    return decorate
