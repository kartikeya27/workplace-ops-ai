"""Run synthetic claims through the local workers or verify an existing run offline."""
import argparse
import json
from pathlib import Path
import re
from uuid import uuid4

from .check_workers import request, wait_for_checks

ROOT = Path(__file__).resolve().parents[1]
CHECKS = ROOT / "benchmarks" / "expenses" / "extra_checks.json"
SAVED = ROOT / "artifacts" / "worker-checks.json"
AMOUNT = 1000


def collect():
    results = []
    for purpose, label in json.loads(CHECKS.read_text()):
        key = str(uuid4())
        run = wait_for_checks(request(body=dict(request_id=key, receipt=key, vendor="DEMO",
                                                purpose=purpose, yen=AMOUNT)), timeout=185)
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


def verify_saved(report):
    """Check each saved outcome against the labels and today's policy without submitting claims."""
    from benchmarks.expenses.scoring import check_call
    from workplace_ops import expense_policy, expenses

    cases = json.loads(CHECKS.read_text())
    rows = report["rows"]
    if not isinstance(rows, list) or len(rows) != len(cases) or not rows:
        raise ValueError(f"Expected {len(cases)} saved claims.")
    for number, ((text, label), row) in enumerate(zip(cases, rows, strict=True), 1):
        route = row["route"]
        if (row["description"], row["expected"]) != (text, label) or route not in expense_policy.TOOLS:
            raise ValueError(f"Case {number} has a different input, label or unknown route.")
        call = row["inference"]
        check_call(call)
        if not re.fullmatch(r"[0-9a-f]{64}", call["model_digest"]):
            raise ValueError(f"Case {number} is missing model evidence.")
        ready, _ = expenses.observe({"purpose": text, "yen": AMOUNT}, route)
        target = "blocked" if label == "refer" else "review"
        if row["state"] != target or (ready != (target == "review")) or (ready and route != label):
            raise ValueError(f"Case {number} failed. Expected {target} for {label}, "
                             f"saved {row['state']} via {route}, policy allows review={ready}.")
        tool = row["mcp"]
        if ready:
            if (not isinstance(tool, dict) or "error" in tool or tool.get("transport") != "stdio"
                    or tool.get("name") != "check_" + route or tool.get("category") != route
                    or tool.get("limit_yen") != expense_policy.LIMITS[route]
                    or tool.get("within_limit") is not True):
                raise ValueError(f"Case {number} has inconsistent MCP evidence.")
        elif tool is not None:
            raise ValueError(f"Case {number} reached MCP despite requiring clarification.")
    counts = summarize(rows)
    if counts != report["summary"]:
        raise ValueError("Saved totals disagree with the individual claims.")
    return counts


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--verify-saved", action="store_true",
                        help="Check artifacts/worker-checks.json without network calls or writes")
    if parser.parse_args().verify_saved:
        try:
            counts = verify_saved(json.loads(SAVED.read_text()))
        except FileNotFoundError:
            raise SystemExit("Missing saved run. Run python -m scripts.check_routing first.") from None
        except (OSError, KeyError, TypeError, ValueError) as exc:
            raise SystemExit(f"FAIL  Saved routing check: {exc}") from None
        print(f"PASS  {counts['cases']} workflow decisions | {counts['correctly_ready']} ready | "
              f"{counts['correct_stops']} stopped")
        print(f"Model route matches: {counts['matching_routes']}/{counts['cases']}")
        return

    rows = collect()
    report = {"summary": summarize(rows), "rows": rows}
    SAVED.parent.mkdir(exist_ok=True)
    SAVED.write_text(json.dumps(report, indent=2) + "\n")
    print(report["summary"])
    print(SAVED)
    if report["summary"]["incorrectly_ready"]:
        raise SystemExit("Incorrectly eligible claim detected.")


if __name__ == "__main__":
    main()
