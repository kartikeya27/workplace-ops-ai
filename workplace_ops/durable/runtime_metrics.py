"""Opt-in process-local metrics; no business identifiers or payloads."""
import os
from functools import wraps
from time import perf_counter
from prometheus_client import Counter, Histogram, start_http_server

DURATION = Histogram("workplace_runtime_duration_seconds", "Operation duration",
                     ["operation", "outcome"],
                     buckets=(.005,.01,.025,.05,.1,.25,.5,1,2,5,10,30,60))
CALLS = Counter("workplace_runtime_operations_total", "Observed operations",
                ["operation", "outcome"])
OPERATIONS = {"worker_delivery", "erp_tick", "erp_lookup", "erp_post"}

def observe(operation):
    if operation not in OPERATIONS:
        raise ValueError("Unknown operation")
    def decorate(fn):
        @wraps(fn)
        def wrapped(*args, **kwargs):
            if os.getenv("WORKPLACE_RUNTIME_METRICS") != "1":
                return fn(*args, **kwargs)
            start = perf_counter()
            outcome = "error"
            try:
                result = fn(*args, **kwargs)
                if operation == "worker_delivery":
                    outcome = result["job"] if result else "skipped"
                    if outcome not in ("complete", "retry_wait", "failed", "active", "skipped"):
                        outcome = "other"
                elif operation == "erp_tick":
                    outcome = "processed" if result else "idle"
                elif operation == "erp_lookup":
                    outcome = "found" if result else "missing"
                else:
                    outcome = "success"
                return result
            finally:
                # Idle polling is not a synchronization attempt.
                if outcome != "idle":
                    DURATION.labels(operation, outcome).observe(perf_counter()-start)
                    CALLS.labels(operation, outcome).inc()
        return wrapped
    return decorate

def start_metrics():
    if os.getenv("WORKPLACE_RUNTIME_METRICS") == "1":
        start_http_server(9109, addr="0.0.0.0")
