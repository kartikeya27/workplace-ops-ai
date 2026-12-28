"""PostgreSQL is authoritative for review state, scheduling and audit history."""
from collections import Counter
import os
from pathlib import Path
from uuid import uuid4

from opentelemetry.trace import SpanKind
import psycopg
from psycopg.rows import dict_row

from .. import ai, expense_metrics, expenses
from .telemetry import carrier, span


def use_expense_llm():
    # The Docker overlay changes only expense routing. Ticket summaries stay offline.
    mode = os.getenv("WORKPLACE_EXPENSE_MODE")
    if mode is None:
        return ai.mode() == "ollama-local"
    if mode not in {"ollama", "deterministic"}:
        raise ValueError("Choose ollama or deterministic for WORKPLACE_EXPENSE_MODE.")
    return mode == "ollama"


def public(row):
    if row is None:
        raise KeyError("Expense review not found")
    result = {k: v for k, v in row.items() if k not in {"request_key", "lease", "signal_after"}}
    parent = result.pop("trace_parent", None)
    if parent:
        result["trace_id"] = parent.split("-")[1]
    result["id"] = str(row["id"])
    return result


def event(db, row, action):
    db.execute("""INSERT INTO expense_job_events (run_id,version,action,detail)
                  VALUES (%s,%s,%s,%s)""", (row["id"], row["version"], action, row["detail"]))


def duplicate(db, run):
    return db.execute("""SELECT 1 FROM expense_jobs
        WHERE vendor=%s AND receipt=%s AND status='approved' AND id<>%s""",
        (run["vendor"], run["receipt"], run["id"])).fetchone() is not None


class Ledger:
    def __init__(self, dsn, *, deadline_seconds=180):
        self._dsn = dsn
        self.deadline_seconds = deadline_seconds

    def connect(self):
        return psycopg.connect(self._dsn, row_factory=dict_row, connect_timeout=4,
                               application_name="workplace-expenses")

    def initialize(self):
        with self.connect() as db:
            # Multiple API and worker processes may start at once.
            db.execute("SELECT pg_advisory_xact_lock(92104050)")
            db.execute(Path(__file__).with_name("schema.sql").read_text(encoding="utf-8"))

    @span("api", "expense.submit", parent={}, kind=SpanKind.PRODUCER)
    def submit(self, key, claim, draft=False):
        use_llm = use_expense_llm()
        job, detail = ("draft", "Saved for later.") if draft else ("queued", "Waiting for a worker.")
        with self.connect() as db:
            row = db.execute("""
                INSERT INTO expense_jobs(id,request_key,vendor,receipt,purpose,yen,
                                         planner,model,job,detail,trace_parent,deadline)
                VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,
                        CASE WHEN %s THEN NULL ELSE now() + %s * interval '1 second' END)
                ON CONFLICT (request_key) DO NOTHING RETURNING *""",
                (uuid4(), key, claim["vendor"], claim["receipt"], claim["purpose"], claim["yen"],
                 "ollama" if use_llm else "local", ai.model_name() if use_llm else "naive-bayes",
                 job, detail, carrier().get("traceparent"), draft, self.deadline_seconds)).fetchone()
            if row:
                event(db, row, "submitted")
            else:
                row = db.execute("SELECT * FROM expense_jobs WHERE request_key=%s", (key,)).fetchone()
                if any(row[k] != value for k, value in claim.items()):
                    raise ValueError("This request ID already belongs to a different expense")
            return public(row)

    def read(self, run_id):
        with self.connect() as db:
            return public(db.execute("SELECT * FROM expense_jobs WHERE id=%s", (run_id,)).fetchone())

    def start(self, run_id, version):
        with self.connect() as db:
            row = db.execute("""UPDATE expense_jobs SET job='queued', version=version+1,
                detail='Waiting for a worker.', updated_at=now(),
                deadline=now() + %s * interval '1 second'
                WHERE id=%s AND job='draft' AND version=%s RETURNING *""",
                (self.deadline_seconds, run_id, version)).fetchone()
            if row:
                event(db, row, "queued")
                return public(row)
            current = public(db.execute("SELECT * FROM expense_jobs WHERE id=%s", (run_id,)).fetchone())
            if current["status"] == "running" and current["job"] != "draft":
                return current  # Lost response to a successful start.
            raise ValueError("Review changed. Refresh before continuing.")

    def decide(self, run_id, version, action, reviewer):
        with self.connect() as db:
            run = public(db.execute("SELECT * FROM expense_jobs WHERE id=%s FOR UPDATE",
                                    (run_id,)).fetchone())
            if action == "approve":
                # Serialize different claims on the same receipt. The unique partial
                # index also protects the ledger against competing direct writes.
                db.execute("SELECT pg_advisory_xact_lock(hashtextextended(%s, 0))",
                           (run["vendor"] + "|" + run["receipt"],))
            result = expenses.decision(run, version, action, reviewer,
                                       duplicate_found=action == "approve" and duplicate(db, run))
            if result is None:
                return run
            status, detail = result
            row = db.execute("""UPDATE expense_jobs SET status=%s, detail=%s, reviewer=%s,
                job=%s, lease=NULL, lease_until=NULL, version=version+1, updated_at=now()
                WHERE id=%s RETURNING *""",
                (status, detail, None if status == "blocked" else reviewer,
                 "cancelled" if status == "cancelled" else "complete", run_id)).fetchone()
            event(db, row, status)
            return public(row)

    def history(self):
        with self.connect() as db:
            return db.execute("""SELECT id,vendor,receipt,yen,status,job,version FROM expense_jobs
                                 ORDER BY updated_at DESC,id LIMIT 30""").fetchall()

    def events(self, run_id):
        with self.connect() as db:
            rows = db.execute("""SELECT version,action,detail,happened_at FROM expense_job_events
                                 WHERE run_id=%s ORDER BY version""", (run_id,)).fetchall()
            if not rows:
                raise KeyError("Expense review not found")
            return rows

    def metrics(self):
        with self.connect() as db:
            rows = db.execute("""SELECT status,trace,job,recoveries,attempts FROM expense_jobs
                                 ORDER BY updated_at DESC,id LIMIT 100""").fetchall()
        return {**expense_metrics.summarize(rows, [row["trace"] for row in rows]),
                "jobs": dict(Counter(row["job"] for row in rows)),
                "worker_attempts": sum(row["attempts"] for row in rows),
                "recoveries": sum(row["recoveries"] for row in rows)}
