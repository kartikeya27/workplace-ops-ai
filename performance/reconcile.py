"""Read-only, run-scoped verification against both PostgreSQL ledgers and ERP SQLite.

The Docker services are selected exclusively by the isolated performance Compose project.
Data extracted or persisted here is synthetic and excludes credentials and request bodies.
"""
import json
import re
import subprocess

RUN_RE = re.compile(r"^[0-9a-f]{16}$")
LEDGER_QUERY = """
SELECT j.id::text, j.status, j.job, o.state, o.erp_reference
FROM expense_jobs AS j
LEFT JOIN expense_erp_outbox AS o ON o.claim_id = j.id
WHERE j.vendor = %s
ORDER BY j.id
"""
LEDGER_SCRIPT = """
import json,os,psycopg,sys
vendor=sys.argv[1]
out=[]
for tenant,env in [('north','WORKPLACE_PG_DSN'),('south','WORKPLACE_SOUTH_PG_DSN')]:
    with psycopg.connect(os.environ[env], connect_timeout=5,
                         options='-c default_transaction_read_only=on -c statement_timeout=5000') as db:
        for cid,status,job,state,ref in db.execute(""" + repr(LEDGER_QUERY) + """, (vendor,)).fetchall():
            out.append([tenant,cid,status,job,state,ref])
print(json.dumps(out))
"""
ERP_SCRIPT = """
import json,sqlite3,sys
vendor=sys.argv[1]
db=sqlite3.connect('file:/data/erp.sqlite?mode=ro',uri=True)
assert db.execute('PRAGMA integrity_check').fetchone()[0]=='ok'
rows=[]
for tenant,claim,ref,raw in db.execute('SELECT tenant,claim_id,reference,payload_json FROM erp_entries'):
    p=json.loads(raw)
    if p.get('vendor')==vendor:
        rows.append([tenant,claim,ref,p.get('receipt')])
print(json.dumps(rows))
"""


def evaluate(run_id, ledger_rows, erp_rows, expected):
    """Pure verification: require exact counts and exact tenant+claim+reference matches."""
    if not RUN_RE.fullmatch(run_id):
        raise ValueError("Invalid baseline run ID")
    vendor = "PERF-BASE-" + run_id.upper()
    if not isinstance(expected, int) or expected < 5:
        raise ValueError("Baseline must complete at least five workflows")
    if len(ledger_rows) != expected or len(erp_rows) != expected:
        raise ValueError(f"Run-scoped record mismatch: completed={expected} "
                         f"ledger={len(ledger_rows)} erp={len(erp_rows)}")
    ledger = {}
    for tenant, claim, status, job, state, reference in ledger_rows:
        key = (tenant, claim)
        if tenant not in ("north", "south") or key in ledger or status != "approved" \
                or job != "complete" or state != "synchronized" or not reference:
            raise ValueError("Ledger claim, approval, or outbox mismatch")
        ledger[key] = reference
    erp = {}
    receipts = set()
    for tenant, claim, reference, receipt in erp_rows:
        key = (tenant, claim)
        if tenant not in ("north", "south") or key in erp or (tenant, receipt) in receipts \
                or not reference or not receipt:
            raise ValueError("Duplicate or invalid ERP record")
        erp[key] = reference
        receipts.add((tenant, receipt))
    if ledger != erp:
        raise ValueError("Ledger-to-ERP claim/reference mismatch")
    counts = {t: sum(1 for key in ledger if key[0] == t) for t in ("north", "south")}
    if min(counts.values()) < 1:
        raise ValueError("Both tenants must be covered")
    return {"run_id": run_id, "vendor": vendor, "completed": expected, "ledger": len(ledger),
            "erp": len(erp), "north": counts["north"], "south": counts["south"],
            "duplicate_erp": 0, "missing_erp": 0, "result": "PASS"}


def reconcile(run_id, expected, compose, cwd, env):
    if not RUN_RE.fullmatch(run_id):
        raise ValueError("Invalid baseline run ID")
    vendor = "PERF-BASE-" + run_id.upper()
    def query(service, script):
        r = subprocess.run([*compose, "exec", "-T", service, "python", "-c", script, vendor],
                           cwd=cwd, env=env, capture_output=True, text=True, check=True, timeout=60)
        return json.loads(r.stdout.strip())
    return evaluate(run_id, query("api", LEDGER_SCRIPT), query("erp", ERP_SCRIPT), expected)
