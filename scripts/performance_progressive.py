"""Managed local progressive k6 load; one validated level per invocation.

No live run occurs on import. The script does not start/stop containers.
"""
import argparse
from datetime import datetime, timezone
import json
import secrets
import subprocess
import time

from scripts import performance as p
from scripts.performance_progressive_gates import metrics as health_metrics, validate as validate_health

LEVELS = (10, 25, 50)
MIN_SECONDS = 300

def now():
    return datetime.now(timezone.utc).isoformat()

def check_predecessor(vus, latest):
    if vus == LEVELS[0]:
        return
    prior = LEVELS[LEVELS.index(vus) - 1]
    if not latest.exists():
        raise ValueError("Previous concurrency level must pass first")
    record = json.loads(latest.read_text())
    if (record.get("state") != "passed" or record.get("vus") != prior or
            record.get("acceptance") != "PASS"):
        raise ValueError(f"Level {prior} must pass all acceptance gates first")

def validate_summary(metrics, vus):
    count = p.completed_count(metrics)
    def value(name, statistic):
        metric = metrics[name]
        stats = metric.get("values", metric)
        if statistic == "rate" and statistic not in stats:
            number = stats["value"]
        else:
            number = stats[statistic]
        if isinstance(number, bool) or not isinstance(number, (int, float)):
            raise ValueError(f"Invalid k6 metric {name}.{statistic}")
        import math
        if not math.isfinite(number):
            raise ValueError(f"Nonfinite k6 metric {name}.{statistic}")
        return number
    checks = value("checks", "rate")
    err = value("http_req_failed", "rate")
    p95 = value("expense_api_ms", "p(95)")
    # Older exports omit p99; max is a conservative upper bound, not a measured percentile.
    latency = metrics["expense_api_ms"]
    latency = latency.get("values", latency)
    p99_measured = "p(99)" in latency
    p99 = value("expense_api_ms", "p(99)" if p99_measured else "max")
    iterations = value("iterations", "count")
    if checks != 1 or not 0 <= err < 0.01 or p95 >= 500 or p99 >= 1000:
        raise ValueError("k6 functional, HTTP-error or API latency gate failed")
    if iterations != count:
        raise ValueError("Incomplete workflows")
    stages = metrics["expense_workflow_stages"]
    values = stages.get("values", stages)
    if value("expense_workflow_stages", "count") != 4 * count:
        raise ValueError("Workflow-stage total mismatch")
    return {"vus": vus, "completed": count, "checks_rate": checks,
            "unexpected_http_error_rate": err, "api_p95_ms": p95, "api_p99_ms": p99 if p99_measured else None,
            "api_p99_upper_bound_ms": p99,
            "workflow_stages_total": 4 * count}

def run(vus):
    if vus not in LEVELS:
        raise ValueError("Unsupported concurrency")
    with p.benchmark_lock():
        directory = p.ACCOUNTS.parent
        latest = directory / "progressive-latest.json"
        if latest.exists():
            previous = json.loads(latest.read_text())
            if previous.get("state") == "running":
                raise SystemExit("Previous run unfinished; inspect before continuing")
        check_predecessor(vus, latest)
        p.ready()
        p.credentials()
        before = health_metrics()
        run_id = secrets.token_hex(8)
        manifest = dict(run_id=run_id, vus=vus, duration_seconds=MIN_SECONDS,
                        started=now(), state="running", acceptance="PENDING")
        metadata = directory / ("progressive-" + run_id + "-manifest.json")
        summary = directory / ("progressive-" + run_id + "-summary.json")
        report_file = directory / ("progressive-" + run_id + "-reconcile.json")
        gates_file = directory / ("progressive-" + run_id + "-gates.json")
        def save():
            p.write_report(metadata, manifest)
            p.write_report(latest, manifest)
        save()
        started = time.monotonic()
        wall_started = time.time()
        p.write_report(directory / ("progressive-" + run_id + "-preflight.json"), before)
        try:
            command = ["k6", "run", "--summary-export", str(summary),
                       "-e", "PERF_RUN_ID=" + run_id, "-e", "PERF_VUS=" + str(vus),
                       "performance/k6/progressive.js"]
            import sys
            import os
            if sys.platform == "darwin":
                command = ["caffeinate", "-i", "-s", *command]
            env = {k: v for k, v in os.environ.items() if not k.startswith("K6_")}
            result = subprocess.run(command, cwd=p.ROOT, env=env, check=False, timeout=450)
            manifest["k6_exit_code"] = result.returncode
            manifest["benchmark_seconds"] = time.monotonic() - started
            manifest["wall_seconds"] = time.time() - wall_started
            if abs(manifest["wall_seconds"] - manifest["benchmark_seconds"]) > 5:
                raise ValueError("Wall-clock discontinuity or host sleep detected")
            if result.returncode:
                raise ValueError(f"k6 returned {result.returncode}")
            if manifest["benchmark_seconds"] < MIN_SECONDS:
                raise ValueError("Benchmark shorter than configured 300 seconds")
            gate = validate_summary(json.loads(summary.read_text())["metrics"], vus)
            report = p.reconcile_run(run_id, gate["completed"], p.COMPOSE, p.ROOT, p.environment())
            if report.get("result") != "PASS":
                raise ValueError("Run-scoped ERP reconciliation failed")
            p.write_report(report_file, report)
            after = health_metrics()
            gate.update(validate_health(before, after))
            gate["result"] = "PASS"
            p.write_report(gates_file, gate)
            manifest["completed"] = gate["completed"]
            manifest["acceptance"] = "PASS"
            manifest["state"] = "passed"
            print("PROGRESSIVE GATES:", json.dumps(gate, sort_keys=True), flush=True)
            print("PROGRESSIVE RECONCILIATION:", json.dumps(report, sort_keys=True), flush=True)
        except (KeyboardInterrupt, subprocess.TimeoutExpired) as exc:
            manifest.update(state="interrupted", acceptance="FAIL", reason=type(exc).__name__)
            raise SystemExit("PROGRESSIVE INTERRUPTED") from exc
        except (OSError, KeyError, TypeError, ValueError, subprocess.CalledProcessError,
                json.JSONDecodeError) as exc:
            manifest.update(state="failed", acceptance="FAIL", reason=str(exc))
            raise SystemExit("PROGRESSIVE FAIL: " + str(exc)) from exc
        finally:
            manifest.setdefault("benchmark_seconds", time.monotonic() - started)
            manifest["finished"] = now()
            save()

def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--vus", type=int, required=True, choices=LEVELS)
    run(parser.parse_args().vus)

if __name__ == "__main__":
    main()
