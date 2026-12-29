"""PostgreSQL is authoritative for review state, scheduling and audit history."""
from collections import Counter
from dataclasses import dataclass
import os
from pathlib import Path
from uuid import uuid4

from opentelemetry.trace import SpanKind
import psycopg
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb

from .. import ai, expense_metrics, expenses
from .telemetry import carrier, span

TENANTS = ("north", "south")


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
    result = {k: v for k, v in row.items() if k not in {"request_key", "lease", "signal_after", "scan_id"}}
    if row.get("receipt_scan") is not None:
        result["receipt_checks"] = expenses.receipt_checks(row)
    parent = result.pop("trace_parent", None)
    if parent:
        result["trace_id"] = parent.split("-")[1]
    result["id"] = str(row["id"])
    return result


@dataclass(frozen=True)
class Account:
    sub: str
    name: str
    role: str
    tenant: str


# Apply this scope before limiting results or aggregating metrics. The original
# anonymous simulator cannot access a signed-in user's record, even by ID.
VISIBLE = """(owner_sub IS NOT DISTINCT FROM %s OR (owner_sub IS NOT NULL AND
              (%s OR (%s AND status IN ('review', 'approved', 'rejected')))))"""


def event(db, row, action, actor=None):
    db.execute("""INSERT INTO expense_job_events (run_id,version,action,detail,actor_sub,actor_name)
                  VALUES (%s,%s,%s,%s,%s,%s)""",
               (row["id"], row["version"], action, row["detail"],
                actor.sub if actor else None, actor.name if actor else None))


def duplicate(db, run):
    return db.execute("""SELECT 1 FROM expense_jobs
        WHERE vendor=%s AND receipt=%s AND status='approved' AND id<>%s""",
        (run["vendor"], run["receipt"], run["id"])).fetchone() is not None


class Ledger:
    def __init__(self, dsn, *, deadline_seconds=180, actor=None, tenant=None):
        if tenant is not None and tenant not in TENANTS:
            raise ValueError("Unknown expense tenant.")
        if actor and (tenant is None or actor.tenant != tenant):
            raise PermissionError("Expense organization mismatch.")
        self._dsn = dsn
        self.tenant = tenant
        self.deadline_seconds = deadline_seconds
        self.actor = actor
        self.owner = actor.sub if actor else None
        self.scope = (self.owner, bool(actor and actor.role == "administrator"),
                      bool(actor and actor.role == "reviewer"))

    def as_user(self, actor):
        if not actor or not actor.sub or actor.role not in {"employee", "reviewer", "administrator"}:
            raise PermissionError("Expense access required.")
        return Ledger(self._dsn, deadline_seconds=self.deadline_seconds, actor=actor, tenant=self.tenant)

    def require_submitter(self):
        if self.actor and self.actor.role not in ("employee", "reviewer"):
            raise PermissionError("This account has read-only access.")

    def connect(self):
        return psycopg.connect(self._dsn, row_factory=dict_row, connect_timeout=4,
                               application_name="workplace-expenses")

    def initialize(self):
        with self.connect() as db:
            # Multiple API and worker processes may start at once.
            db.execute("SELECT pg_advisory_xact_lock(92104050)")
            db.execute(Path(__file__).with_name("schema.sql").read_text(encoding="utf-8"))
            if self.tenant:
                # Pin a database on first use. Only North can adopt the original
                # signed-in ledger. A miswired worker or API must stop at startup.
                db.execute("""CREATE TABLE IF NOT EXISTS expense_organization (
                    singleton boolean PRIMARY KEY DEFAULT true CHECK (singleton),
                    tenant text NOT NULL)""")
                db.execute("""INSERT INTO expense_organization (tenant)
                    SELECT CASE WHEN EXISTS (SELECT 1 FROM expense_jobs) THEN 'north' ELSE %s END
                    ON CONFLICT (singleton) DO NOTHING""", (self.tenant,))
                if db.execute("SELECT tenant FROM expense_organization").fetchone()["tenant"] != self.tenant:
                    raise RuntimeError("Expense database belongs to another organization.")

    def save_scan(self, result):
        self.require_submitter()
        if not self.owner:
            raise PermissionError("Sign in to scan a receipt.")
        scan_id = uuid4()
        with self.connect() as db:
            db.execute("DELETE FROM expense_receipt_scans WHERE expires_at <= now()")
            db.execute("INSERT INTO expense_receipt_scans(id,owner_sub,result) VALUES (%s,%s,%s)",
                       (scan_id, self.owner, Jsonb(result)))
        return {"scan_id": str(scan_id), **result}

    @span("api", "expense.submit", parent={}, kind=SpanKind.PRODUCER)
    def submit(self, key, claim, draft=False):
        self.require_submitter()
        use_llm = use_expense_llm()
        job, detail = ("draft", "Saved for later.") if draft else ("queued", "Waiting for a worker.")
        with self.connect() as db:
            scan_id = claim.get("scan_id")
            purchase_date = claim.get("purchase_date")
            scan = None
            if scan_id is not None:
                # A retry of a committed submission must still work after the scan expires.
                previous = db.execute("SELECT * FROM expense_jobs WHERE request_key=%s", (key,)).fetchone()
                if previous:
                    return self._replay(previous, claim)
                staged = db.execute("""SELECT result FROM expense_receipt_scans
                    WHERE id=%s AND owner_sub=%s AND expires_at > now()""",
                                    (scan_id, self.owner)).fetchone()
                if not staged:
                    raise KeyError("Receipt scan unavailable")
                scan = Jsonb(staged["result"])
            row = db.execute("""
                INSERT INTO expense_jobs(id,request_key,vendor,receipt,purpose,yen,
                                         planner,model,job,detail,trace_parent,owner_sub,owner_name,
                                         scan_id,purchase_date,receipt_scan,deadline)
                VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,
                        CASE WHEN %s THEN NULL ELSE now() + %s * interval '1 second' END)
                ON CONFLICT (request_key) DO NOTHING RETURNING *""",
                (uuid4(), key, claim["vendor"], claim["receipt"], claim["purpose"], claim["yen"],
                 "ollama" if use_llm else "local", ai.model_name() if use_llm else "naive-bayes",
                 job, detail, carrier().get("traceparent"), self.owner,
                 self.actor.name if self.actor else None, scan_id, purchase_date, scan,
                 draft, self.deadline_seconds)).fetchone()
            if row:
                event(db, row, "submitted", self.actor)
            else:
                row = db.execute("SELECT * FROM expense_jobs WHERE request_key=%s", (key,)).fetchone()
                return self._replay(row, claim)
            return public(row)

    def _replay(self, row, claim):
        if row["owner_sub"] != self.owner:
            raise KeyError("Expense review not found")
        if any(row[k] != claim.get(k) for k in ("vendor", "receipt", "purpose", "yen", "scan_id", "purchase_date")):
            raise ValueError("This request ID already belongs to a different expense")
        return public(row)

    def read(self, run_id):
        with self.connect() as db:
            return public(db.execute("SELECT * FROM expense_jobs WHERE id=%s AND " + VISIBLE,
                                     (run_id, *self.scope)).fetchone())

    def start(self, run_id, version):
        self.require_submitter()
        with self.connect() as db:
            row = db.execute("""UPDATE expense_jobs SET job='queued', version=version+1,
                detail='Waiting for a worker.', updated_at=now(),
                deadline=now() + %s * interval '1 second'
                WHERE id=%s AND job='draft' AND version=%s
                AND owner_sub IS NOT DISTINCT FROM %s RETURNING *""",
                (self.deadline_seconds, run_id, version, self.owner)).fetchone()
            if row:
                event(db, row, "queued", self.actor)
                return public(row)
            current = public(db.execute("""SELECT * FROM expense_jobs WHERE id=%s
                                       AND owner_sub IS NOT DISTINCT FROM %s""",
                                        (run_id, self.owner)).fetchone())
            if current["status"] == "running" and current["job"] != "draft":
                return current  # Lost response to a successful start.
            raise ValueError("Review changed. Refresh before continuing.")

    def decide(self, run_id, version, action, reviewer):
        with self.connect() as db:
            run = public(db.execute("SELECT * FROM expense_jobs WHERE id=%s AND " + VISIBLE +
                                    " FOR UPDATE", (run_id, *self.scope)).fetchone())
            if self.actor:
                self.require_submitter()
                mine = self.owner == run["owner_sub"]
                if action == "cancel":
                    if not mine:
                        raise PermissionError("Only the submitter can cancel.")
                elif mine or self.actor.role != "reviewer":
                    raise PermissionError("A different reviewer must decide.")
                reviewer = self.actor.sub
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
            row = db.execute("""UPDATE expense_jobs SET status=%s, detail=%s, reviewer=%s, reviewer_name=%s,
                job=%s, lease=NULL, lease_until=NULL, version=version+1, updated_at=now()
                WHERE id=%s RETURNING *""",
                (status, detail, None if status == "blocked" else reviewer,
                 self.actor.name if self.actor and status != "blocked" else None,
                 "cancelled" if status == "cancelled" else "complete", run_id)).fetchone()
            event(db, row, status, self.actor)
            return public(row)

    def history(self):
        with self.connect() as db:
            return db.execute("SELECT id,vendor,receipt,yen,status,job,version,owner_sub,owner_name "
                              "FROM expense_jobs WHERE " + VISIBLE +
                              " ORDER BY updated_at DESC,id LIMIT 30", self.scope).fetchall()

    def events(self, run_id):
        with self.connect() as db:
            rows = db.execute("""SELECT version,action,detail,happened_at,actor_name,actor_sub
                FROM expense_job_events WHERE run_id=%s AND run_id IN
                (SELECT id FROM expense_jobs WHERE """ + VISIBLE + ") ORDER BY version",
                              (run_id, *self.scope)).fetchall()
            if not rows:
                raise KeyError("Expense review not found")
            return rows

    def metrics(self):
        with self.connect() as db:
            rows = db.execute("SELECT status,trace,job,recoveries,attempts FROM expense_jobs WHERE "
                              + VISIBLE + " ORDER BY updated_at DESC,id LIMIT 100", self.scope).fetchall()
        return {**expense_metrics.summarize(rows, [row["trace"] for row in rows]),
                "jobs": dict(Counter(row["job"] for row in rows)),
                "worker_attempts": sum(row["attempts"] for row in rows),
                "recoveries": sum(row["recoveries"] for row in rows)}
