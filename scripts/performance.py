"""Local-only isolated performance stack; never operate on the demo project."""
import argparse
from contextlib import contextmanager
import fcntl
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import secrets
import socket
import subprocess
import time
from urllib.request import urlopen

from performance.reconcile import reconcile as reconcile_run

ROOT = Path(__file__).resolve().parents[1]
ACCOUNTS = ROOT / "artifacts/performance/accounts.json"
USERS = ("alice", "ben", "riley", "sam", "maya", "leo", "zoe")
COMPOSE = ["docker", "compose", "-p", "workplace-expense-performance",
           "-f", "compose.identity.yaml", "-f", "compose.performance.yaml"]

def credentials():
    ACCOUNTS.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    if not ACCOUNTS.exists():
        with open(ACCOUNTS, "x", opener=lambda p, f: os.open(p, f, 0o600)) as out:
            json.dump({u: secrets.token_urlsafe(24) for u in USERS}, out)
    values = json.loads(ACCOUNTS.read_text())
    if set(values) != set(USERS) or not all(isinstance(v, str) and len(v) >= 24 for v in values.values()):
        raise SystemExit("Invalid performance credentials")
    return values

def environment():
    return {**os.environ, **{"DEMO_" + k.upper(): v for k,v in credentials().items()},
            "EXPENSE_SOUTH_TARGET": "loopback"}

def compose(*args):
    subprocess.run([*COMPOSE, *args], cwd=ROOT, env=environment(), check=True)

def preflight():
    # Existing project-owned running bindings are allowed on repeated starts.
    result = subprocess.run(["docker", "ps", "--filter",
                             "label=com.docker.compose.project=workplace-expense-performance",
                             "--format", "{{.Ports}}"], capture_output=True, text=True, check=True)
    for port in (18221, 8288):
        if f"127.0.0.1:{port}->" in result.stdout:
            continue
        with socket.socket() as sock:
            try:
                sock.bind(("127.0.0.1", port))
            except OSError as exc:
                raise SystemExit(f"Performance port {port} unavailable; no services started.") from exc

def ready():
    for _ in range(75):
        try:
            with urlopen("http://localhost:8288/realms/expenses/.well-known/openid-configuration", timeout=3) as r:
                if json.load(r)["issuer"] == "http://localhost:8288/realms/expenses":
                    return
        except (OSError, ValueError, KeyError):
            pass
        time.sleep(2)
    raise SystemExit("Performance identity not ready")

def completed_count(metrics):
    def count(name):
        metric = metrics[name]
        value = metric.get("values", metric)["count"]
        if isinstance(value, bool) or not isinstance(value, (int, float)) or value < 0 or int(value) != value:
            raise ValueError("Invalid counter: " + name)
        return int(value)
    expected = count("expense_workflows_completed")
    iterations = count("iterations")
    if expected != iterations or expected < 5:
        raise ValueError(f"Invalid workflow completion: {expected} of {iterations}")
    return expected


def execute_baseline(command, summary, metadata, manifest):
    """Finalize the manifest even on a terminal interrupt; never certify partial runs."""
    started = time.monotonic()
    try:
        process = subprocess.run(command, cwd=ROOT, check=False, timeout=180)
        manifest["k6_exit_code"] = process.returncode
        manifest["benchmark_seconds"] = time.monotonic() - started
        if process.returncode:
            raise ValueError(f"k6 did not succeed (exit {process.returncode})")
        if manifest["benchmark_seconds"] < 60:
            raise ValueError("Benchmark ended before the configured 60 seconds")
        metrics = json.loads(summary.read_text())["metrics"]
        expected = completed_count(metrics)
        run_id = manifest["run_id"]
        report = reconcile_run(run_id, expected, COMPOSE, ROOT, environment())
        write_report(ACCOUNTS.parent / ("baseline-" + run_id + "-reconcile.json"), report)
        print("BASELINE RUN RECONCILIATION:", json.dumps(report), flush=True)
        manifest["state"] = "passed"
    except (KeyboardInterrupt, subprocess.TimeoutExpired) as exc:
        manifest["state"] = "interrupted"
        manifest["reason"] = type(exc).__name__
        raise SystemExit("BASELINE INTERRUPTED") from exc
    except (OSError, KeyError, TypeError, ValueError, subprocess.CalledProcessError) as exc:
        manifest["state"] = "failed"
        manifest["reason"] = str(exc)
        raise SystemExit("BASELINE FAIL: " + str(exc)) from exc
    finally:
        manifest.setdefault("benchmark_seconds", time.monotonic() - started)
        manifest["finished"] = datetime.now(timezone.utc).isoformat()
        write_report(metadata, manifest)


@contextmanager
def benchmark_lock():
    ACCOUNTS.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    with open(ACCOUNTS.parent / 'benchmark.lock', 'a', opener=lambda p, f: os.open(p, f, 0o600)) as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError as exc:
            raise SystemExit('Another managed benchmark is running') from exc
        yield


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("action", choices=["start", "status", "smoke", "verify", "stop", "config", "baseline", "reconcile"])
    action = p.parse_args().action
    if action in ('smoke', 'baseline', 'stop', 'start'):
        with benchmark_lock():
            dispatch(action)
    else:
        dispatch(action)


def dispatch(action):
    if action == "start":
        preflight()
        compose("up", "-d", "--build", "--wait", "--wait-timeout", "180")
        ready()
    elif action == "status":
        compose("ps")
    elif action == "config":
        compose("config", "-q")
    elif action == "stop":
        compose("stop")
    elif action == "smoke":
        ready()
        subprocess.run(["k6", "run", "--summary-export", str(ACCOUNTS.parent / "smoke-summary.json"),
                        "performance/k6/smoke.js"], cwd=ROOT, check=True)
    elif action == "baseline":
        ready()
        run_id = secrets.token_hex(8)
        metadata = ACCOUNTS.parent / "baseline-latest.json"
        manifest = {"run_id": run_id, "started": datetime.now(timezone.utc).isoformat(),
                    "state": "running"}
        write_report(metadata, manifest)
        summary = ACCOUNTS.parent / ("baseline-" + run_id + "-summary.json")
        command = ["k6", "run", "--summary-export", str(summary),
                   "-e", "PERF_RUN_ID=" + run_id, "performance/k6/baseline.js"]
        execute_baseline(command, summary, metadata, manifest)
    elif action == "reconcile":
        manifest = json.loads((ACCOUNTS.parent / "baseline-latest.json").read_text())
        if manifest.get("state") in ("running", "interrupted"):
            raise SystemExit("Cannot certify an unfinished or interrupted benchmark")
        if manifest.get("benchmark_seconds", 60) < 60:
            raise SystemExit("Cannot certify a shortened benchmark")
        run_id = manifest["run_id"]
        metrics = json.loads((ACCOUNTS.parent / ("baseline-" + run_id + "-summary.json")).read_text())["metrics"]
        expected = completed_count(metrics)
        report = reconcile_run(run_id, expected, COMPOSE, ROOT, environment())
        write_report(ACCOUNTS.parent / ("baseline-" + run_id + "-reconcile.json"), report)
        print("BASELINE RUN RECONCILIATION:", json.dumps(report), flush=True)
        if manifest.get("k6_exit_code") != 0:
            raise SystemExit("Reconciliation passed, but k6 success is not recorded")
        manifest["state"] = "passed"
        manifest.pop("reason", None)
        write_report(ACCOUNTS.parent / "baseline-latest.json", manifest)
    else:
        compose("exec", "-T", "erp", "python", "-c", VERIFY)

def write_report(path, data):
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    # Atomic replacement retains protected 0600 permissions even if an old report exists.
    tmp = path.with_name(path.name + ".tmp")
    with open(tmp, "w", opener=lambda p, f: os.open(p, f, 0o600)) as out:
        json.dump(data, out, indent=2)
    os.replace(tmp, path)


VERIFY = """import sqlite3,json
db=sqlite3.connect('file:/data/erp.sqlite?mode=ro',uri=True)
assert db.execute('PRAGMA integrity_check').fetchone()[0]=='ok'
rows=db.execute('SELECT tenant,claim_id,reference,payload_json FROM erp_entries').fetchall()
assert len(rows)>=2
seen=set()
for tenant,claim,ref,raw in rows:
    p=json.loads(raw)
    assert p['tenant']==tenant and p['claim_id']==claim
    key=(tenant,p['vendor'],p['receipt'])
    assert key not in seen, 'Duplicate receipt'
    seen.add(key)
assert {r[0] for r in rows}=={'north','south'}
print('PASS: ERP integrity and unique receipts; records:',len(rows))
"""

if __name__ == "__main__":
    main()
