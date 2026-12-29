"""Local aggregate-only metrics; no claim identifiers or personal data."""
import os
from concurrent.futures import ThreadPoolExecutor

import psycopg
from fastapi import FastAPI
from fastapi.responses import PlainTextResponse

STATES = ("pending", "synchronized", "manual_review")
JOBS = ("draft", "queued", "active", "retry_wait", "complete", "cancelled", "expired", "failed")


def collect(dsn, tenant):
    labels = 'tenant="' + tenant + '"'
    try:
        with psycopg.connect(dsn, connect_timeout=3,
                             options="-c default_transaction_read_only=on -c statement_timeout=3000") as db:
            states = dict(db.execute("SELECT state,count(*) FROM expense_erp_outbox WHERE tenant=%s GROUP BY state", (tenant,)).fetchall())
            jobs = dict(db.execute("SELECT job,count(*) FROM expense_jobs GROUP BY job").fetchall())
            events = dict(db.execute("""SELECT e.action,count(*) FROM expense_erp_events e
                JOIN expense_erp_outbox o ON o.claim_id=e.claim_id
                WHERE o.tenant=%s GROUP BY e.action""", (tenant,)).fetchall())
            age = db.execute("""SELECT coalesce(extract(epoch FROM now()-min(created_at)),0)
                FROM expense_erp_outbox WHERE tenant=%s AND state='pending'""", (tenant,)).fetchone()[0]
        lines = [f"workplace_ledger_up{{{labels}}} 1"]
        for state in STATES:
            lines.append(f'workplace_erp_records{{{labels},state="{state}"}} {states.get(state, 0)}')
        for job in JOBS:
            lines.append(f'workplace_expense_jobs{{{labels},state="{job}"}} {jobs.get(job, 0)}')
        for action in ("retry", "manual_review", "manual_retry", "synchronized"):
            lines.append(f'workplace_erp_audit_events{{{labels},action="{action}"}} {events.get(action, 0)}')
        lines.append(f"workplace_erp_oldest_pending_seconds{{{labels}}} {max(0, float(age))}")
        return lines
    except psycopg.Error:
        return [f"workplace_ledger_up{{{labels}}} 0"]


app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)


@app.get("/metrics", response_class=PlainTextResponse)
def metrics():
    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(lambda t: collect(os.environ["OPS_" + t.upper() + "_DSN"], t), ("north", "south")))
    lines = ["# TYPE workplace_ledger_up gauge", "# TYPE workplace_erp_records gauge",
             "# TYPE workplace_expense_jobs gauge", "# TYPE workplace_erp_audit_events gauge",
             "# TYPE workplace_erp_oldest_pending_seconds gauge"]
    return PlainTextResponse("\n".join(lines + results[0] + results[1]) + "\n",
                             media_type="text/plain; version=0.0.4")
