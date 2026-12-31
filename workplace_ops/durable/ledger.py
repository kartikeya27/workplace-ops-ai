"""PostgreSQL is authoritative for review state, scheduling and audit history."""
from collections import Counter
from dataclasses import dataclass
from datetime import date
import os
import time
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
        checks = result["receipt_checks"] = expenses.receipt_checks(row)
        if (row["status"] == "blocked" and row["job"] == "complete" and not row.get("correction_id")
                and len(row["trace"]) == 1 and row["trace"][0]["tool"] == "receipt"
                and not row["trace"][0]["ok"] and "unreadable" not in checks.values()):
            result["correction_fields"] = [key for key, value in checks.items() if value == "mismatch"]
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
        # A live worker may hold a row lock during a rolling restart.
        # Retry the entire rolled-back transaction, never partial DDL.
        for attempt in range(5):
            try:
                return self._initialize_once()
            except psycopg.errors.DeadlockDetected:
                if attempt == 4:
                    raise
                time.sleep(0.25 * 2 ** attempt)

    def _initialize_once(self):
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

    def policies(self):
        """Read the current policy of this organization."""
        if not self.tenant:
            raise PermissionError("Organization policy requires sign-in.")
        with self.connect() as db:
            return self._current_policy(db)

    def _current_policy(self, db):
        row = db.execute("""SELECT version, travel_yen, software_yen, supplies_yen,
                                  updated_at, updated_by FROM expense_policy_versions
                            ORDER BY version DESC LIMIT 1""").fetchone()
        if row is None:
            raise RuntimeError("Missing organization expense policy.")
        return dict(row)

    def update_policy(self, expected_version, limits):
        if self.actor is None or self.actor.role != "administrator":
            raise PermissionError("Only the organization administrator can change policies.")
        if type(expected_version) is not int or expected_version < 1:
            raise ValueError("Invalid policy version.")
        from ..expense_policy import LIMITS
        if set(limits) != set(LIMITS) or any(
            type(value) is not int or not 1 <= value <= 10_000_000 for value in limits.values()
        ):
            raise ValueError("Invalid expense policy limits.")
        with self.connect() as db:
            db.execute("SELECT pg_advisory_xact_lock(92104051)")
            current = self._current_policy(db)
            if expected_version != current["version"]:
                raise ValueError("Policy changed. Reload before saving.")
            result = db.execute("""INSERT INTO expense_policy_versions
                (version,travel_yen,software_yen,supplies_yen,updated_by)
                VALUES (%s,%s,%s,%s,%s)
                RETURNING version, travel_yen, software_yen, supplies_yen,
                          updated_at,updated_by""",
                (expected_version + 1, limits["travel"], limits["software"],
                 limits["supplies"], self.actor.name)).fetchone()
            return dict(result)

    def policy_history(self):
        if self.actor is None or self.actor.role != "administrator":
            raise PermissionError("Only an administrator can view policy changes.")
        with self.connect() as db:
            return db.execute("""SELECT version,travel_yen,software_yen,supplies_yen,
                                  updated_at,updated_by FROM expense_policy_versions
                                  ORDER BY version DESC LIMIT 20""").fetchall()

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
        with self.connect() as db:
            scan_id = claim.get("scan_id")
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
                scan = staged["result"]
            return self._insert(db, key, claim, scan, draft=draft)

    def _insert(self, db, key, claim, scan, *, draft=False, correction=False):
        use_llm = use_expense_llm()
        job, detail = ("draft", "Saved for later.") if draft else ("queued", "Waiting for a worker.")
        if correction:
            detail = "Submitter confirmed the printed fields. All checks will run again."
        policy = None
        if self.tenant:
            current = self._current_policy(db)
            policy = {key: current[key] for key in ("version", "travel_yen",
                                                      "software_yen", "supplies_yen")}
        row = db.execute("""
            INSERT INTO expense_jobs(id,request_key,vendor,receipt,purpose,yen,
                                     planner,model,job,detail,trace_parent,owner_sub,owner_name,
                                     scan_id,purchase_date,receipt_scan,policy_snapshot,deadline)
            VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,
                    CASE WHEN %s THEN NULL ELSE now() + %s * interval '1 second' END)
            ON CONFLICT (request_key) DO NOTHING RETURNING *""",
            (uuid4(), key, claim["vendor"], claim["receipt"], claim["purpose"], claim["yen"],
             "ollama" if use_llm else "local", ai.model_name() if use_llm else "naive-bayes",
             job, detail, carrier().get("traceparent"), self.owner,
             self.actor.name if self.actor else None, claim.get("scan_id"), claim.get("purchase_date"),
             Jsonb(scan) if scan is not None else None, Jsonb(policy) if policy is not None else None,
             draft, self.deadline_seconds)).fetchone()
        if not row:
            row = db.execute("SELECT * FROM expense_jobs WHERE request_key=%s", (key,)).fetchone()
            return self._replay(row, claim)
        event(db, row, "resubmitted" if correction else "submitted", self.actor)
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

    @span("api", "expense.correct", parent={}, kind=SpanKind.PRODUCER)
    def correct(self, run_id, version):
        """Confirm the saved OCR values once. No client-supplied replacement fields."""
        self.require_submitter()
        if not self.owner:
            raise PermissionError("Sign in to correct a receipt.")
        with self.connect() as db:
            source = db.execute("""SELECT * FROM expense_jobs WHERE id=%s AND owner_sub=%s
                                   FOR UPDATE""", (run_id, self.owner)).fetchone()
            original = public(source)
            if source["correction_id"] and version in (source["version"], source["version"] - 1):
                # A retry after a lost response follows the original link, even after a decision.
                linked = db.execute("SELECT * FROM expense_jobs WHERE id=%s AND owner_sub=%s",
                                    (source["correction_id"], self.owner)).fetchone()
                return {"outcome": "linked", "claim": public(linked)}
            if version != source["version"] or not original.get("correction_fields"):
                raise ValueError("Only a current, readable receipt mismatch can be corrected.")

            scan = source["receipt_scan"]
            fields = scan["fields"]
            claim = {**fields, "purchase_date": date.fromisoformat(fields["purchase_date"]),
                     "purpose": source["purpose"], "scan_id": source["scan_id"]}
            # Separate mismatches for one receipt may be confirmed at the same time.
            db.execute("SELECT pg_advisory_xact_lock(hashtextextended(%s, 0))",
                       (fields["vendor"] + "|" + fields["receipt"],))
            existing = db.execute("""
                SELECT * FROM expense_jobs WHERE owner_sub=%s AND vendor=%s AND receipt=%s
                  AND yen=%s AND purchase_date=%s AND purpose=%s AND receipt_scan->'fields'=%s
                  AND status IN ('running','review','approved') AND job <> 'draft'
                ORDER BY (status='approved') DESC, (status='review') DESC, updated_at DESC
                LIMIT 1""", (self.owner, fields["vendor"], fields["receipt"], fields["yen"],
                             claim["purchase_date"], claim["purpose"], Jsonb(fields))).fetchone()
            if existing:
                outcome, target = "reused", public(existing)
            else:
                outcome, target = "queued", self._insert(db, uuid4(), claim, scan, correction=True)
            updated = db.execute("""UPDATE expense_jobs SET correction_id=%s, version=version+1,
                                    updated_at=now() WHERE id=%s RETURNING *""",
                                 (target["id"], run_id)).fetchone()
            changed = ", ".join(expenses.RECEIPT_LABELS[k] for k in original["correction_fields"])
            updated["detail"] = f"Confirmed {changed}. Linked claim {target['id']} ({outcome})."
            event(db, updated, "correction_linked", self.actor)
            return {"outcome": outcome, "claim": target}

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
            if status == "approved" and self.tenant and self.actor:
                payload = {"claim_id": str(row["id"]), "tenant": self.tenant,
                           "vendor": row["vendor"], "receipt": row["receipt"],
                           "yen": row["yen"], "currency": "JPY"}
                with span("api", "expense.approval.outbox", parent={"traceparent": row["trace_parent"]} if row["trace_parent"] else {}, tenant=self.tenant):
                    db.execute("""INSERT INTO expense_erp_outbox (claim_id,tenant,payload)
                        VALUES (%s,%s,%s)""", (row["id"], self.tenant, Jsonb(payload)))
            return public(row)

    def erp_status(self, run_id):
        """Only reveal ERP status after the caller can read this tenant's claim."""
        claim = self.read(run_id)
        if claim["status"] != "approved":
            return {"state": "not_applicable", "reference": None, "attempts": 0}
        if not self.tenant:
            return {"state": "not_exported", "reference": None, "attempts": 0}
        with self.connect() as db:
            row = db.execute("""SELECT state, erp_reference, attempts, last_error
                FROM expense_erp_outbox WHERE claim_id=%s AND tenant=%s""",
                             (run_id, self.tenant)).fetchone()
            if not row:
                return {"state": "not_exported", "reference": None, "attempts": 0}
            return {"state": row["state"], "reference": row["erp_reference"],
                    "attempts": row["attempts"],
                    "last_error": row["last_error"] if self.actor and
                    self.actor.role in {"reviewer", "administrator"} else None}

    def retry_erp(self, run_id):
        """Only an organization administrator can retry an escalated export."""
        if not self.actor or self.actor.role != "administrator" or not self.tenant:
            raise PermissionError("Only the organization administrator may retry ERP sync.")
        self.read(run_id)  # Verify tenant-scoped visibility before any update.
        with self.connect() as db:
            row = db.execute("""UPDATE expense_erp_outbox
                SET state='pending', attempts=0, due_at=now(), last_error=NULL
                WHERE claim_id=%s AND tenant=%s AND state='manual_review'
                RETURNING claim_id""", (run_id, self.tenant)).fetchone()
            if row is None:
                raise ValueError("Only an escalated ERP export may be retried.")
            db.execute("""INSERT INTO expense_erp_events(claim_id,action,detail)
                VALUES (%s,'manual_retry',%s)""",
                (run_id, "Administrator " + self.actor.name + " requested a new attempt."))
        return self.erp_status(run_id)

    def erp_events(self, run_id):
        """Audit events are visible only to authorized reviewers and administrators."""
        if not self.actor or self.actor.role not in {"reviewer", "administrator"}:
            raise PermissionError("Reviewer access required.")
        self.read(run_id)
        with self.connect() as db:
            return db.execute("""SELECT action,detail,happened_at
                FROM expense_erp_events WHERE claim_id=%s
                  AND EXISTS (SELECT 1 FROM expense_erp_outbox
                              WHERE claim_id=%s AND tenant=%s)
                ORDER BY happened_at,id""", (run_id, run_id, self.tenant)).fetchall()

    def history(self):
        with self.connect() as db:
            return db.execute("SELECT id,vendor,receipt,yen,status,job,version,owner_sub,owner_name,correction_id "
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
