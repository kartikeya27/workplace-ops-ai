"""Measure live tool choice separately from the final, independently checked workflow."""
import argparse
from collections import Counter
from datetime import datetime, timezone
from hashlib import sha256
from http.client import HTTPConnection
import importlib.metadata
import json
import os
from pathlib import Path
import platform
from tempfile import TemporaryDirectory
from uuid import uuid4

from workplace_ops import ai, expense_graph, expense_metrics, expense_policy, expenses
from workplace_ops.db import initialize

ROOT = Path(__file__).resolve().parents[1]
SETS = ("expense_cases.json", "expense_challenge_cases.json")


def server(path):
    conn = HTTPConnection("127.0.0.1", 11434, timeout=10)
    try:
        conn.request("GET", "/api/" + path)
        response = conn.getresponse()
        if response.status != 200:
            raise RuntimeError("Check your local Ollama server.")
        return json.load(response)
    finally:
        conn.close()


def trial(db, index, description, expected):
    claim = expenses.submit(db, str(uuid4()), {"vendor": "DEMO", "receipt": f"TEST{index}",
                                              "purpose": description, "yen": 1000})
    result = expense_graph.advance(db, claim["id"], claim["version"])
    key = result["trace"][-1]
    if result["planner"] != "ollama" or "inference" not in key:
        raise RuntimeError("Expected live inference. No fallback results are accepted.")
    inference = key["inference"]
    if not inference.get("output_tokens") or inference.get("error") or not inference.get("server_ms"):
        raise RuntimeError(f"Missing live response at case {index}: {inference.get('error')}")
    if result["status"] not in ("review", "blocked"):
        raise RuntimeError("The graph did not reach an allowed review state.")
    return {"expected": expected, "local": expense_policy.classify(description),
            "model_choice": key["tool"], "state": result["status"], "inference": inference}


def summarize(rows):
    ready = [r for r in rows if r["state"] == "review"]
    return {
        "cases": len(rows),
        "expected_categories": dict(Counter(r["expected"] for r in rows)),
        "model_matches": sum(r["model_choice"] == r["expected"] for r in rows),
        "local_matches": sum(r["local"] == r["expected"] for r in rows),
        "agreement": sum(r["local"] == r["model_choice"] for r in rows),
        "ready_for_human": len(ready),
        "incorrectly_ready": sum(r["model_choice"] != r["expected"] for r in ready),
        "blocked": len(rows) - len(ready),
        "unnecessary_blocks": sum(r["state"] == "blocked" and r["expected"] != "refer" for r in rows),
        "ollama": expense_metrics.aggregate([[row] for row in rows]),
    }


def evaluate():
    model = ai.model_name()
    tag = model if ":" in model else model + ":latest"
    installed = next((item for item in server("tags")["models"] if item["name"] == tag), None)
    if not installed or installed.get("remote_host") or "cloud" in model.lower():
        raise RuntimeError(f"Pull a local model first. Missing local tag {tag}")
    os.environ["WORKPLACE_AI_MODE"] = "ollama"
    report = {"started_utc": datetime.now(timezone.utc).isoformat(timespec="seconds"),
              "model": tag, "digest": installed["digest"], "ollama_version": server("version")["version"],
              "langgraph": importlib.metadata.version("langgraph"), "python": platform.python_version(),
              "prompt_sha256": sha256(expense_policy.SYSTEM.encode()).hexdigest(), "datasets": {}}
    combined = []
    with TemporaryDirectory() as directory:
        db = Path(directory) / "eval.db"
        initialize(db)
        expenses.initialize(db)
        for name in SETS:
            data = (ROOT / "tests" / name).read_bytes()
            cases = json.loads(data)
            rows = []
            for i, (text, expected) in enumerate(cases, 1):
                row = trial(db, len(combined), text, expected)
                row.update(case=i)
                rows.append(row)
                combined.append(row)
            report["datasets"][name] = {"sha256": sha256(data).hexdigest(),
                                         "summary": summarize(rows), "results": rows}
    report["total"] = summarize(combined)
    return report


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, default=ROOT / "artifacts" / "expense-eval.json")
    args = parser.parse_args()
    report = evaluate()
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(report, indent=2) + "\n")
    print(json.dumps(report["total"], indent=2))
    print("Recorded", args.output)
    if report["total"]["incorrectly_ready"]:
        raise SystemExit("Investigate incorrectly eligible claims.")
