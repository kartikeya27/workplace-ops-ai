"""Shared expense rules and the original SQLite storage adapter."""
import json
from contextlib import contextmanager, closing
from uuid import uuid4

from . import ai, expense_policy as policy
from .db import connect
from .service import event, now


@contextmanager
def transaction(path, *, write=False):
    with closing(connect(path)) as db, db:
        if write:
            db.execute("BEGIN IMMEDIATE")
        yield db


def initialize(path):
    with transaction(path) as db:
        db.executescript("""
        CREATE TABLE IF NOT EXISTS expense_reviews (
            id TEXT PRIMARY KEY,
            request_key TEXT UNIQUE NOT NULL,
            vendor TEXT NOT NULL,
            receipt TEXT NOT NULL,
            purpose TEXT NOT NULL,
            yen INTEGER NOT NULL CHECK(yen>0),
            planner TEXT NOT NULL,
            model TEXT NOT NULL,
            status TEXT NOT NULL DEFAULT 'running'
                CHECK(status IN ('running','review','blocked','approved','rejected','cancelled')),
            detail TEXT NOT NULL DEFAULT 'Ready to investigate',
            trace TEXT NOT NULL DEFAULT '[]',
            version INTEGER NOT NULL DEFAULT 0,
            reviewer TEXT,
            updated_at TEXT NOT NULL
        );
        CREATE UNIQUE INDEX IF NOT EXISTS approved_receipt
          ON expense_reviews (vendor, receipt) WHERE status='approved';
        """)


def decode(row):
    item = dict(row)
    item.pop("request_key")
    item["trace"] = json.loads(item["trace"])
    return item


def get(db, run_id):
    row = db.execute("SELECT * FROM expense_reviews WHERE id=?", (run_id,)).fetchone()
    if row is None:
        raise KeyError("Expense review not found")
    return decode(row)


def submit(path, key, claim):
    with transaction(path, write=True) as db:
        previous = db.execute("SELECT * FROM expense_reviews WHERE request_key=?", (key,)).fetchone()
        if previous:
            if any(previous[k] != value for k, value in claim.items()):
                raise ValueError("This request ID already belongs to a different expense")
            return decode(previous)
        run_id = str(uuid4())
        use_llm = ai.mode() == "ollama-local"
        db.execute("""INSERT INTO expense_reviews
            (id, request_key, vendor, receipt, purpose, yen, planner, model, updated_at)
            VALUES (?,?,?,?,?,?,?,?,?)""",
            (run_id, key, claim["vendor"], claim["receipt"], claim["purpose"], claim["yen"],
             "ollama" if use_llm else "local", ai.model_name() if use_llm else "naive-bayes", now()))
        event(db, "expense-agent", "EXPENSE_SUBMITTED", run_id, "Local review")
        return get(db, run_id)


def duplicate(db, run):
    return db.execute("""SELECT 1 FROM expense_reviews
        WHERE vendor=? AND receipt=? AND status='approved' AND id<>?""",
        (run["vendor"], run["receipt"], run["id"])).fetchone() is not None


def observe(run, tool, *, duplicate_found=False):
    if tool == "receipt":
        if not run["receipt"]:
            return False, "A receipt reference is required."
        return True, "Receipt reference supplied. The document itself is unverified."
    if tool == "ledger":
        if duplicate_found:
            return False, "This vendor and receipt already have an approved claim."
        return True, "No matching approval in the local ledger."
    if tool == "refer":
        return False, "Unclear category. Ask a reviewer to clarify the expense."
    reason = policy.clarification_reason(run["purpose"])
    if reason:
        return False, reason
    if tool not in policy.LIMITS or tool != policy.classify(run["purpose"]):
        return False, "Policy selection is ambiguous or disagrees with local classification."
    limit = policy.LIMITS[tool]
    return run["yen"] <= limit, f"{tool.capitalize()} limit JPY {limit:,}. Claim JPY {run['yen']:,}."


def save(db, run, status, detail, actor="expense-agent", reviewer=None):
    db.execute("""UPDATE expense_reviews SET status=?,detail=?,trace=?,version=version+1,
               reviewer=?,updated_at=? WHERE id=?""",
               (status, detail, json.dumps(run["trace"]), reviewer, now(), run["id"]))
    event(db, actor, "EXPENSE_" + status.upper(), run["id"], detail)
    return get(db, run["id"])


def decision(run, version, action, reviewer, *, duplicate_found=False):
    """Validate a decision under the storage adapter's lock. None means a replay."""
    target = {"approve": "approved", "reject": "rejected", "cancel": "cancelled"}[action]
    if run["status"] == target and run["reviewer"] == reviewer:
        return None
    if run["version"] != version:
        raise ValueError("Stale decision. Reload the review.")
    if action == "cancel":
        if run["status"] not in ("running", "review"):
            raise ValueError("This review is already closed")
    elif run["status"] != "review":
        raise ValueError("Only a fully checked expense can be decided")
    if action == "approve":
        selected = run["trace"][-1]["tool"] if run["trace"] else None
        if selected not in policy.LIMITS:
            return "blocked", "A spending policy check is required."
        ok, detail = observe(run, selected)
        if not ok:
            return "blocked", detail
        if duplicate_found:
            return "blocked", "Another review already approved this receipt."
    return target, "Local record " + target + ". No payment issued."


def decide(path, run_id, version, action, reviewer):
    with transaction(path, write=True) as db:
        run = get(db, run_id)
        result = decision(run, version, action, reviewer,
                          duplicate_found=action == "approve" and duplicate(db, run))
        if result is None:
            return run
        status, detail = result
        if status == "blocked":
            return save(db, run, status, detail)
        return save(db, run, status, detail, actor=reviewer, reviewer=reviewer)
