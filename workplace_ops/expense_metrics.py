"""Aggregate only saved checkpoints. A cancelled in-flight proposal is never counted."""
from collections import Counter
import json
from math import ceil

from .expenses import transaction


def percentile(values, fraction):
    if not values:
        return None
    return sorted(values)[ceil(fraction * len(values)) - 1]


def aggregate(traces):
    attempts = [item["inference"] for trace in traces for item in trace
                if "inference" in item and "latency_ms" in item["inference"]]
    durations = [attempt["latency_ms"] for attempt in attempts]
    return {
        "calls": len(attempts),
        "errors": sum("error" in attempt for attempt in attempts),
        "p50_ms": percentile(durations, .50),
        "p95_ms": percentile(durations, .95),
        "input_tokens": sum(attempt.get("input_tokens", 0) for attempt in attempts),
        "output_tokens": sum(attempt.get("output_tokens", 0) for attempt in attempts),
    }


def recent(path):
    with transaction(path) as db:
        rows = db.execute("""SELECT trace, status FROM expense_reviews
            ORDER BY updated_at DESC, rowid DESC LIMIT 100""").fetchall()
    return summarize(rows, [json.loads(row["trace"]) for row in rows])


def summarize(rows, traces):
    return {"window": 100, "reviews": len(rows),
            "decisions": dict(Counter(row["status"] for row in rows)),
            "tools": dict(Counter(item["tool"] for trace in traces for item in trace)),
            "ollama": aggregate(traces)}
