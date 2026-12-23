"""Checkpointed review. All state, approvals and expense references stay in the demo DB."""
import json
from contextlib import contextmanager, closing
from time import monotonic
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


def observe(db, run, tool):
    if tool == "receipt":
        if not run["receipt"]:
            return False, "A receipt reference is required."
        return True, "Receipt reference supplied. The document itself is unverified."
    if tool == "ledger":
        if duplicate(db, run):
            return False, "This vendor and receipt already have an approved claim."
        return True, "No matching approval in the local ledger."
    if tool == "refer":
        return False, "Unclear category. Ask a reviewer to clarify the expense."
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


def step(path, run_id, version):
    with transaction(path) as db:
        snapshot = get(db, run_id)
    if snapshot["version"] != version or snapshot["status"] != "running":
        raise ValueError("Review changed. Reload before continuing.")
    # Never keep a database lock during inference. Stale responses cannot write a checkpoint.
    start = monotonic()
    try:
        tool = policy.choose(snapshot)
    except policy.PlannerUnavailable:
        tool = "planner_error"

    with transaction(path, write=True) as db:
        run = get(db, run_id)
        if run["version"] != version or run["status"] != "running":
            raise ValueError("Review changed during planning. Reload the current result.")
        if tool == "planner_error":
            ok, detail = False, "No valid model response. Review manually or start a new run."
        else:
            ok, detail = observe(db, run, tool)
        run["trace"].append({"tool": tool, "result": detail, "ok": ok,
                             "elapsed_ms": round((monotonic() - start) * 1000, 2)})
        if not ok:
            return save(db, run, "blocked", detail)
        seen = {item["tool"] for item in run["trace"]}
        if {"receipt", "ledger"} <= seen and seen.intersection(policy.LIMITS):
            return save(db, run, "review", "All checks passed. A person must decide.")
        if len(run["trace"]) >= 3:
            return save(db, run, "blocked", "Tool budget exhausted.")
        return save(db, run, "running", detail)


def decide(path, run_id, version, action, reviewer):
    with transaction(path, write=True) as db:
        run = get(db, run_id)
        target = {"approve": "approved", "reject": "rejected", "cancel": "cancelled"}[action]
        if run["status"] == target and run["reviewer"] == reviewer:
            return run  # replay after a dropped response
        if run["version"] != version:
            raise ValueError("Stale decision. Reload the review.")
        if action == "cancel":
            if run["status"] not in ("running", "review"):
                raise ValueError("This review is already closed")
        elif run["status"] != "review":
            raise ValueError("Only a fully checked expense can be decided")
        if action == "approve" and duplicate(db, run):
            return save(db, run, "blocked", "Another review already approved this receipt.")
        return save(db, run, target, "Local record " + target + ". No payment issued.",
                    actor=reviewer, reviewer=reviewer)
