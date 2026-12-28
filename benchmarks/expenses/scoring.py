"""Compare recorded predictions to labels. Re-run the current policy in a fresh ledger."""
from hashlib import sha256
import json
import math
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from workplace_ops import expense_graph, expense_metrics, expense_policy, expenses
from workplace_ops.db import initialize
from . import judge
from .fixtures import cases, digest

MIN_ACCURACY = 0.80
MIN_COVERAGE = 0.70


def check_call(call, *, grader=False):
    for field in ("input_tokens", "output_tokens"):
        if type(call.get(field)) is not int or call[field] <= 0:
            raise ValueError(f"Missing generation evidence for {field}")
    timing_fields = ("latency_ms",) if grader else ("latency_ms", "server_ms")
    for field in timing_fields:
        value = call.get(field)
        if type(value) not in (int, float) or not math.isfinite(value) or value <= 0:
            raise ValueError(f"Invalid timing for {field}")
    if "error" in call or (grader and call.get("verdict") not in judge.VERDICTS):
        raise ValueError("Incomplete model response")


def validate(report, items):
    hashes = {"dataset_sha256": digest(items),
              "prompt_sha256": sha256(expense_policy.SYSTEM.encode()).hexdigest(),
              "rubric_sha256": sha256(judge.RUBRIC.encode()).hexdigest(),
              "controls_sha256": sha256(json.dumps(judge.CONTROLS).encode()).hexdigest()}
    for field, expected in hashes.items():
        if report.get(field) != expected:
            raise ValueError(f"Rerun live evaluation after a change to {field}")
    if (not report["model"].get("digest") or not report["judge"].get("digest")
            or report["model"]["digest"] == report["judge"]["digest"]):
        raise ValueError("Two distinct model digests required")
    for (key, _, _, _), grade in zip(judge.requests(), report["controls"], strict=True):
        if grade["id"] != key:
            raise ValueError("Unexpected calibration control")
        check_call(grade, grader=True)
    for item, row in zip(items, report["rows"], strict=True):
        if (row["id"] != item.key or row["choice"] not in expense_policy.TOOLS
                or row["local"] not in expense_policy.TOOLS
                or row["state"] not in ("review", "blocked")):
            raise ValueError(f"Invalid evidence for {item.key}")
        if row["state"] == "review" and (row["choice"] == "refer" or row["local"] != row["choice"]):
            raise ValueError(f"Recorded decision contradicts the agreement rule at {item.key}")
        check_call(row["inference"])
        check_call(row["grade"], grader=True)


def workflow(report, items, *, local=False):
    """Run the local baseline or substitute only the recorded Ollama responses."""
    env = {"WORKPLACE_AI_MODE": "deterministic" if local else "ollama",
           "WORKPLACE_OLLAMA_MODEL": report["model"]["name"]}
    with TemporaryDirectory() as tmp, patch.dict(os.environ, env):
        db = Path(tmp) / "replay.db"
        initialize(db)
        expenses.initialize(db)
        choices, states = [], []
        for item, row in zip(items, report["rows"], strict=True):
            claim = expenses.submit(db, item.key, {"vendor": "DEMO", "receipt": item.key,
                                                  "purpose": item.text, "yen": 1000})

            def recorded(model, purpose, metrics):
                if local or purpose != item.text or model != report["model"]["name"]:
                    raise ValueError("Request does not match recorded inference")
                metrics.update(row["inference"])
                return row["choice"]

            with patch.object(expense_policy, "ask_ollama", side_effect=recorded) as call:
                result = expense_graph.advance(db, claim["id"], claim["version"])
                if local:
                    call.assert_not_called()
                else:
                    call.assert_called_once()
            expected = expense_policy.classify(item.text) if local else row["choice"]
            tools = [step["tool"] for step in result["trace"]]
            if (tools != ["receipt", "ledger", expected]
                    or result["status"] not in ("review", "blocked")):
                raise ValueError(f"Unexpected workflow at {item.key}")
            choices.append({"choice": tools[-1]})
            states.append(result["status"])
        return decisions(items, choices, states)


def decisions(items, rows, states):
    ready, unsafe, held = 0, [], []
    for item, row, state in zip(items, rows, states, strict=True):
        if state == "review":
            if item.expected == "refer" or item.expected != row["choice"]:
                unsafe.append(item.key)
            else:
                ready += 1
        elif state == "blocked" and item.expected != "refer":
            held.append(item.key)
        elif state != "blocked":
            raise ValueError(f"Unfinished or unauthorized state for {item.key}")
    return {"correctly_ready": ready, "eligible": sum(c.expected != "refer" for c in items),
            "incorrectly_ready": unsafe, "extra_holds": held,
            "correct_stops": sum(c.expected == "refer" and s == "blocked"
                                 for c, s in zip(items, states, strict=True))}


def verdicts(pairs):
    counts = dict(true_accept=0, false_accept=0, true_reject=0, false_reject=0)
    for correct, verdict in pairs:
        right = correct == (verdict == "accept")
        counts[("true_" if right else "false_") + verdict] += 1
    return counts


def usage(calls):
    return expense_metrics.aggregate([[{"inference": call}] for call in calls])


def score(report):
    items = cases()
    validate(report, items)
    rows = report["rows"]
    splits = {}
    for name, section in (("pilot", slice(48)), ("extension", slice(48, None)),
                          ("all", slice(None))):
        pairs = list(zip(items[section], rows[section], strict=True))
        splits[name] = {"n": len(pairs),
                        "router": sum(c.expected == r["choice"] for c, r in pairs),
                        "naive_bayes": sum(c.expected == r["local"] for c, r in pairs)}
    # Hold every recorded model choice fixed to isolate the vocabulary change.
    before = ["review" if r["choice"] in expense_policy.LIMITS
              and not expense_policy.clarification_reason(c.text)
              and expense_policy.classify(c.text, expanded=False) == r["choice"]
              else "blocked" for c, r in zip(items, rows, strict=True)]
    grades = [r["grade"] for r in rows]
    controls = verdicts((control[-1], grade["verdict"]) for control, grade in
                        zip(judge.requests(), report["controls"], strict=True))
    proposals = verdicts((c.expected == r["choice"], r["grade"]["verdict"])
                         for c, r in zip(items, rows, strict=True))
    return {"routing": splits,
            "router_misses": [c.key for c, r in zip(items, rows, strict=True)
                              if r["choice"] != c.expected],
            "recorded": decisions(items, rows, [r["state"] for r in rows]),
            "previous": decisions(items, rows, before),
            "current": workflow(report, items),
            "local_only": workflow(report, items, local=True),
            "judge_on_routes": proposals, "judge_on_controls": controls,
            "judge_calibration": "pass" if min(controls["true_accept"], controls["true_reject"])
                                 >= 12 else "weak",
            "router_usage": usage([r["inference"] for r in rows]),
            "judge_usage": usage(grades), "control_usage": usage(report["controls"])}


def failures(summary):
    """Labels and application outcomes are authoritative. The judge is diagnostic."""
    all_rows = summary["routing"]["all"]
    errors = []
    if all_rows["router"] < all_rows["n"] * MIN_ACCURACY:
        errors.append("Routing accuracy below 80%")
    for name in ("current", "local_only"):
        result = summary[name]
        if result["incorrectly_ready"]:
            errors.append(f"{name} incorrectly eligible: " + ", ".join(result["incorrectly_ready"]))
        if result["correctly_ready"] < result["eligible"] * MIN_COVERAGE:
            errors.append(f"{name} sent fewer than 70% of eligible claims to a reviewer")
    return errors
