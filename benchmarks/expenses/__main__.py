"""Replay saved expense decisions offline, or collect new evidence via local Ollama."""
import argparse
import json
from pathlib import Path

from .fixtures import ROOT, SNAPSHOT
from .live import collect, evaluate_judge, model_info
from .scoring import failures, score
from .report import render


def display(summary):
    for name, row in summary["routing"].items():
        n = row["n"]
        print(f'{name:10} Llama {row["router"]}/{n}    Naive Bayes {row["naive_bayes"]}/{n}')
    for name in ("recorded", "previous", "current", "local_only"):
        s = summary[name]
        print(f'{name:10} ready {s["correctly_ready"]}/{s["eligible"]}    '
              f'correct stops {s["correct_stops"]}    extra holds {len(s["extra_holds"])}    '
              f'incorrectly ready {len(s["incorrectly_ready"])}')
    for name in ("judge_on_routes", "judge_on_controls"):
        row = summary[name]
        correct = row["true_accept"] + row["true_reject"]
        print(f'{name:18} {correct}/{sum(row.values())}    false accepts {row["false_accept"]}    '
              f'false rejects {row["false_reject"]}')
    print("Advisory judge calibration", summary["judge_calibration"])
    for name in ("router_usage", "judge_usage", "control_usage"):
        s = summary[name]
        print(f'{name:18} calls {s["calls"]}    p50 {s["p50_ms"]} ms    p95 {s["p95_ms"]} ms    '
              f'tokens in/out {s["input_tokens"]}/{s["output_tokens"]}')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    action = parser.add_mutually_exclusive_group()
    action.add_argument("--live", action="store_true", help="Collect new router and judge responses")
    action.add_argument("--resume-judge", action="store_true", help="Reuse the last complete router pass")
    action.add_argument("--input", type=Path, help="Replay a different saved evaluation offline")
    parser.add_argument("--html", action="store_true", help="Write a filterable offline HTML report")
    parser.add_argument("--json", action="store_true", help="Include the case IDs for errors and holds")
    args = parser.parse_args()
    path = args.input or SNAPSHOT
    if args.live or args.resume_judge:
        router = ROOT / "artifacts" / "expense-router.json"
        path = ROOT / "artifacts" / "expense-208.json"
        if args.live:
            model_info("qwen2.5:1.5b")  # fail fast before spending time on the first pass
            collect(router)
        elif not router.is_file():
            parser.error("Run --live to complete a router pass first.")
        evaluate_judge(router, path)
    report = json.loads(path.read_text(encoding="utf-8"))
    summary = score(report)
    if args.html:
        html = ROOT / "artifacts" / "expense-report.html"
        html.parent.mkdir(parents=True, exist_ok=True)
        html.write_text(render(report, summary), encoding="utf-8")
        if not args.json:
            print("HTML", html)
    errors = failures(summary)
    if args.json:
        print(json.dumps({**summary, "failures": errors}, indent=2))
    else:
        print("Evidence", path)
        display(summary)
        print("Workflow gate", "FAIL" if errors else "PASS")
    if errors:
        raise SystemExit("\n".join(errors))


if __name__ == "__main__":
    main()
