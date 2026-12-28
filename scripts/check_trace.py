"""Confirm one joined OpenTelemetry trace through the local Jaeger query API."""
from http.client import HTTPException
import json
import re
import time
from urllib.request import urlopen


def connected(payload, trace_id, tool):
    spans = {}
    for group in payload["result"]["resourceSpans"]:
        service = next((a["value"]["stringValue"] for a in group["resource"]["attributes"]
                        if a["key"] == "service.name"), None)
        for scope in group["scopeSpans"]:
            for span in scope["spans"]:
                if span["traceId"] != trace_id or span["name"] in spans:
                    return False
                spans[span["name"]] = (service, span["spanId"], span.get("parentSpanId"))

    expected = {
        "expense.submit": ("expense-api", None),
        "expense.process": ("expense-worker", "expense.submit"),
        "expense.receipt": ("expense-worker", "expense.process"),
    }
    if tool is not None:
        expected.update({
            "expense.ledger": ("expense-worker", "expense.process"),
            "expense.select": ("expense-worker", "expense.process"),
            "expense." + tool: ("expense-worker", "expense.process"),
            "mcp.call": ("expense-worker", "expense." + tool),
            "policy.check": ("expense-policies", "mcp.call"),
        })
    if set(spans) != set(expected):
        return False
    return all(spans[name][0] == service and spans[name][2] == (spans[parent][1] if parent else None)
               for name, (service, parent) in expected.items())


def verify_trace(run, tool):
    trace_id = run.get("trace_id", "")
    if not re.fullmatch("[a-f0-9]{32}", trace_id):
        raise SystemExit("Missing trace ID. Start the stack with --trace.")
    until = time.monotonic() + 18
    while time.monotonic() < until:
        try:
            with urlopen("http://127.0.0.1:16686/api/v3/traces/" + trace_id, timeout=2) as response:
                if connected(json.load(response), trace_id, tool):
                    print("PASS  Connected trace  http://127.0.0.1:16686/trace/" + trace_id)
                    return
        except (HTTPException, OSError, ValueError, KeyError):
            pass  # The exporter and Jaeger flush on separate timers.
        time.sleep(.4)
    raise SystemExit("Incomplete trace. Check the local Jaeger service on port 16686.")
