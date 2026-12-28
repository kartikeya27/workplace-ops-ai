"""Run a small, separate set of synthetic claims through the local worker stack."""
import json
from pathlib import Path
from uuid import uuid4

from .check_workers import request, wait_for_checks

ROOT = Path(__file__).resolve().parents[1]
CHECKS = ROOT / "benchmarks" / "expenses" / "extra_checks.json"


def collect():
    results = []
    for purpose, label in json.loads(CHECKS.read_text()):
        key = str(uuid4())
        run = wait_for_checks(request(body=dict(request_id=key, receipt=key, vendor="DEMO",
                                                purpose=purpose, yen=1000)), timeout=185)
        if len(run["trace"]) != 3 or [s["tool"] for s in run["trace"][:2]] != ["receipt", "ledger"]:
            raise SystemExit("Missing required receipt, ledger or policy check.")
        last = run["trace"][-1]
        inference = last.get("inference", {})
        mcp = last.get("mcp", {})
        if (run["status"] not in ("review", "blocked") or run["planner"] != "ollama"
                or "error" in inference or "error" in mcp or run["attempts"] != 1
                or not inference.get("model_digest") or not inference.get("output_tokens")
                or (run["status"] == "review" and mcp.get("within_limit") is not True)):
            raise SystemExit("Incomplete live evidence. Check the model, MCP and worker logs.")
        results.append(dict(description=purpose, expected=label, route=last["tool"],
                            state=run["status"], inference=inference, mcp=mcp or None))
        print(f'{len(results):2}  {label:9}  {last["tool"]:9}  {run["status"]}', flush=True)
    return results


def summarize(rows):
    return {
        "cases": len(rows),
        "matching_routes": sum(r["expected"] == r["route"] for r in rows),
        "correct_stops": sum(r["expected"] == "refer" and r["state"] == "blocked" for r in rows),
        "correctly_ready": sum(r["expected"] == r["route"] != "refer" and r["state"] == "review"
                               for r in rows),
        "extra_holds": sum(r["expected"] != "refer" and r["state"] == "blocked" for r in rows),
        "incorrectly_ready": sum((r["expected"] == "refer" or r["expected"] != r["route"])
                                 and r["state"] == "review" for r in rows),
    }


if __name__ == "__main__":
    rows = collect()
    report = {"summary": summarize(rows), "rows": rows}
    destination = ROOT / "artifacts" / "worker-checks.json"
    destination.parent.mkdir(exist_ok=True)
    destination.write_text(json.dumps(report, indent=2) + "\n")
    print(report["summary"])
    print(destination)
    if report["summary"]["incorrectly_ready"]:
        raise SystemExit("Incorrectly eligible claim detected.")
