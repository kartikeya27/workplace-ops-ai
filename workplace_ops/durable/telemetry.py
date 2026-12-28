"""Opt-in OTLP spans. Only W3C trace context crosses process boundaries."""
from contextlib import contextmanager
from functools import lru_cache
import os

from opentelemetry import trace
from opentelemetry.context import Context
from opentelemetry.sdk.resources import Resource
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.sampling import ALWAYS_ON
from opentelemetry.sdk.trace.export import BatchSpanProcessor
from opentelemetry.trace.propagation.tracecontext import TraceContextTextMapPropagator

W3C = TraceContextTextMapPropagator()
TARGETS = {"local": "127.0.0.1", "compose": "tracing"}


@lru_cache
def tracer(service, target):
    if target == "off":
        return trace.NoOpTracer()
    from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter
    host = TARGETS[target]
    provider = TracerProvider(sampler=ALWAYS_ON, resource=Resource({"service.name": "expense-" + service}))
    exporter = OTLPSpanExporter(endpoint=f"http://{host}:4318/v1/traces", timeout=2)
    provider.add_span_processor(BatchSpanProcessor(exporter, schedule_delay_millis=250))
    return provider.get_tracer("workplace.expenses")


def carrier():
    headers = {}
    W3C.inject(headers)
    return {"traceparent": headers["traceparent"]} if "traceparent" in headers else {}


@contextmanager
def span(service, name, *, parent=None, kind=trace.SpanKind.INTERNAL, **attributes):
    # A claim starts a fresh trace. Never accept client baggage or log exception text.
    context = None if parent is None else W3C.extract(parent, context=Context())
    active = tracer(service, os.getenv("WORKPLACE_TRACE", "off"))
    with active.start_as_current_span(name, context=context, kind=kind, attributes=attributes,
                                      record_exception=False, set_status_on_exception=False) as current:
        try:
            yield current
        except Exception:
            current.set_status(trace.StatusCode.ERROR)
            raise
