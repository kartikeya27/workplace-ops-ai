"""Fixed local destinations for the expense planner. No URLs from claims or HTTP redirects."""
from http.client import HTTPConnection, HTTPException
import json
import os
import re

PORT = 11434
DESTINATIONS = {"loopback": "127.0.0.1", "desktop": "host.docker.internal"}


class PlannerUnavailable(Exception):
    """Only bounded error codes reach the trace. Never persist untrusted output."""


def destination():
    target = os.getenv("WORKPLACE_EXPENSE_TARGET", "loopback")
    if target not in DESTINATIONS:
        raise PlannerUnavailable("invalid_target")
    return DESTINATIONS[target]


def model_digest(model):
    """Reject a missing model, a remote alias or an incomplete tag before generation."""
    if not model or "cloud" in model.lower():
        raise PlannerUnavailable("local_model_required")
    tag = model if ":" in model else model + ":latest"
    conn = HTTPConnection(destination(), PORT, timeout=4)
    try:
        conn.request("GET", "/api/tags")
        response = conn.getresponse()
        if response.status != 200:
            raise PlannerUnavailable("server_error")
        body = response.read(1048577)
        if len(body) > 1048576:
            raise PlannerUnavailable("invalid_response")
        models = json.loads(body)["models"]
        if not isinstance(models, list):
            raise PlannerUnavailable("invalid_response")
        entry = next((m for m in models if isinstance(m, dict) and m.get("name") == tag), None)
        if entry is None:
            raise PlannerUnavailable("model_missing")
        if entry.get("remote_host") or entry.get("remote_model"):
            raise PlannerUnavailable("local_model_required")
        digest = entry.get("digest")
        if not isinstance(digest, str) or not re.fullmatch(r"[0-9a-f]{64}", digest):
            raise PlannerUnavailable("invalid_response")
        return digest
    except TimeoutError as exc:
        raise PlannerUnavailable("timeout") from exc
    except (OSError, HTTPException) as exc:
        raise PlannerUnavailable("unreachable") from exc
    except (KeyError, ValueError, TypeError, RecursionError) as exc:
        raise PlannerUnavailable("invalid_response") from exc
    finally:
        conn.close()


def require_generation(metrics):
    for key in ("input_tokens", "output_tokens", "server_ms"):
        value = metrics.get(key)
        if type(value) not in (int, float) or value <= 0:
            raise PlannerUnavailable("missing_generation_metrics")
