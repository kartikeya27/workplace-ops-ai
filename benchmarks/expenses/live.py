"""Two local passes. The first runs the graph, the second scores tool choices only."""
from datetime import datetime, timezone
from hashlib import sha256
from importlib.metadata import version
import json
import os
from pathlib import Path
import platform
import sys
from tempfile import TemporaryDirectory
from unittest.mock import patch

from scripts.evaluate_expenses import server, trial
from workplace_ops import expense_policy, expenses
from workplace_ops.db import initialize
from . import judge
from .fixtures import cases, digest


def model_info(name):
    tag = name if ":" in name else name + ":latest"
    models = server("tags")["models"]
    found = next((m for m in models if m["name"] == tag), None)
    if not found or not found.get("digest") or found.get("remote_host") or "cloud" in name.lower():
        raise RuntimeError(f"Local model missing. Run ollama pull {name}")
    return {"name": tag, "digest": found["digest"]}


def save(path, value):
    """Atomic write with one case per line to keep evidence diffs readable."""
    path.parent.mkdir(parents=True, exist_ok=True)
    pending = path.with_suffix(".tmp")
    fields = []
    for key, data in value.items():
        if isinstance(data, list):
            block = "[\n    " + ",\n    ".join(map(json.dumps, data)) + "\n  ]"
        else:
            block = json.dumps(data)
        fields.append(f"{json.dumps(key)}: {block}")
    pending.write_text("{\n  " + ",\n  ".join(fields) + "\n}\n", encoding="utf-8")
    pending.replace(path)


def collect(path, model="llama3.2"):
    items = cases()
    info = model_info(model)
    report = {"started": datetime.now(timezone.utc).isoformat(timespec="seconds"),
              "model": info, "ollama": server("version")["version"],
              "python": platform.python_version(), "langgraph": version("langgraph"),
              "prompt_sha256": sha256(expense_policy.SYSTEM.encode()).hexdigest(),
              "dataset_sha256": digest(items), "rows": []}
    env = {"WORKPLACE_AI_MODE": "ollama", "WORKPLACE_OLLAMA_MODEL": model}
    with TemporaryDirectory() as tmp, patch.dict(os.environ, env):
        db = Path(tmp) / "claims.db"
        initialize(db)
        expenses.initialize(db)
        for index, case in enumerate(items, 1):
            result = trial(db, index, case.text, case.expected)
            row = {"id": case.key, "choice": result["model_choice"],
                   "local": result["local"], "state": result["state"],
                   "inference": result["inference"]}
            report["rows"].append(row)
            if index % 16 == 0:
                print(f"Router {index}/{len(items)}", file=sys.stderr, flush=True)
    if model_info(model) != info:
        raise RuntimeError("Model changed during the run.")
    save(path, report)


def evaluate_judge(path, output, model="qwen2.5:1.5b"):
    items = cases()
    report = json.loads(path.read_text(encoding="utf-8"))
    info = model_info(model)
    if info["digest"] == report["model"]["digest"]:
        raise ValueError("Router and judge must use distinct models.")
    if (report["dataset_sha256"] != digest(items) or len(report["rows"]) != len(items)
            or report["prompt_sha256"] != sha256(expense_policy.SYSTEM.encode()).hexdigest()):
        raise ValueError("Router input or prompt mismatch. Run the full evaluation.")
    report["judge"] = info
    report["rubric_sha256"] = sha256(judge.RUBRIC.encode()).hexdigest()
    report["controls_sha256"] = sha256(json.dumps(judge.CONTROLS).encode()).hexdigest()
    report["controls"] = []
    for key, text, proposal, _ in judge.requests():
        result = judge.grade(model, text, proposal)
        report["controls"].append({"id": key, **result})
    print("Completed independent calibration controls", file=sys.stderr, flush=True)
    for i, (case, row) in enumerate(zip(items, report["rows"], strict=True), 1):
        if row["id"] != case.key:
            raise ValueError(f"Invalid input row at {case.key}")
        row["grade"] = judge.grade(model, case.text, row["choice"])
        if i % 16 == 0:
            print(f"Judge {i}/{len(items)}", file=sys.stderr, flush=True)
    if model_info(model) != info:
        raise RuntimeError("Judge changed during the run.")
    report["completed"] = datetime.now(timezone.utc).isoformat(timespec="seconds")
    save(output, report)
