"""Managed local progressive benchmark; one level per invocation."""
import argparse
from datetime import datetime, timezone
import json
import os
import secrets
import subprocess
import time
from scripts import performance as p

LEVELS = (10, 25, 50)

def now():
    return datetime.now(timezone.utc).isoformat()

def run(vus):
    if vus not in LEVELS:
        raise ValueError("Unsupported concurrency")
    with p.benchmark_lock():
        p.ready()
        p.credentials()
        directory = p.ACCOUNTS.parent
        latest = directory / "progressive-latest.json"
        if latest.exists():
            previous = json.loads(latest.read_text())
            if previous["state"] == "running":
                raise SystemExit("Unfinished previous run; inspect before proceeding")
        if vus != 10:
            prior = LEVELS[LEVELS.index(vus)-1]
            if not latest.exists() or previous["state"] != "passed" or previous["vus"] != prior:
                raise SystemExit("Previous concurrency level must pass first")
        run_id = secrets.token_hex(8)
        manifest = dict(run_id=run_id, vus=vus, duration_seconds=300, started=now(), state="running")
        metadata = directory / ("progressive-" + run_id + "-manifest.json")
        summary = directory / ("progressive-" + run_id + "-summary.json")
        def save():
            p.write_report(metadata, manifest)
            p.write_report(latest, manifest)
        save()
        started = time.monotonic()
        try:
            env = {k:v for k,v in os.environ.items() if not k.startswith("K6_")}
            result = subprocess.run(["k6", "run", "--summary-export", str(summary),
                "-e", "PERF_RUN_ID=" + run_id, "-e", "PERF_VUS=" + str(vus),
                "performance/k6/progressive.js"], cwd=p.ROOT, env=env, timeout=450, check=False)
            manifest["k6_exit_code"] = result.returncode
            manifest["benchmark_seconds"] = time.monotonic()-started
            if result.returncode or manifest["benchmark_seconds"] < 300:
                raise ValueError("Failed or shortened k6 execution")
            expected = p.completed_count(json.loads(summary.read_text())["metrics"])
            report = p.reconcile_run(run_id, expected, p.COMPOSE, p.ROOT, p.environment())
            p.write_report(directory / ("progressive-" + run_id + "-reconcile.json"), report)
            print("PROGRESSIVE RECONCILIATION:", json.dumps(report), flush=True)
            manifest["state"] = "passed"
        except (KeyboardInterrupt, subprocess.TimeoutExpired) as exc:
            manifest.update(state="interrupted", reason=type(exc).__name__)
            raise SystemExit("Progressive run interrupted") from exc
        except Exception as exc:
            manifest.update(state="failed", reason=type(exc).__name__)
            raise
        finally:
            manifest.setdefault("benchmark_seconds", time.monotonic()-started)
            manifest["finished"] = now()
            save()

def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--vus", type=int, choices=LEVELS, required=True)
    run(parser.parse_args().vus)

if __name__ == "__main__":
    main()
