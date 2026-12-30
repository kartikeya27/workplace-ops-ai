"""Local-only isolated performance stack; never operate on the demo project."""
import argparse
import json
import os
from pathlib import Path
import secrets
import socket
import subprocess
import time
from urllib.request import urlopen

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

def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("action", choices=["start", "status", "smoke", "verify", "stop", "config"])
    action = p.parse_args().action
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
    else:
        compose("exec", "-T", "erp", "python", "-c", VERIFY)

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
