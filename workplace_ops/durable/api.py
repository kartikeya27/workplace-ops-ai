"""The background API persists work before acknowledging a submission."""
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException
import psycopg

from ..expense_api import Claim, Decision, SignedDecision, Revision, call


def invoke(fn, *args):
    try:
        return call(fn, *args)
    except PermissionError as exc:
        raise HTTPException(403, str(exc)) from exc
    except psycopg.OperationalError as exc:
        raise HTTPException(503, "Expense storage unavailable. Retry with the same request ID.") from exc


def router(ledger, *, authorized_ledger=None):
    api = APIRouter(prefix="/api/expenses", tags=["Background expense review"])

    access = authorized_ledger or (lambda: ledger)
    decision_body = SignedDecision if authorized_ledger else Decision

    @api.post("", status_code=202)
    def submit(body: Claim, draft: bool = False, db=Depends(access)):
        return invoke(db.submit, body.request_id, body.model_dump(exclude={"request_id"}), draft)

    @api.get("")
    def recent(db=Depends(access)):
        return invoke(db.history)

    @api.get("/metrics")
    def metrics(db=Depends(access)):
        return invoke(db.metrics)

    @api.get("/{run_id}")
    def read(run_id: UUID, db=Depends(access)):
        return invoke(db.read, run_id)

    @api.get("/{run_id}/events")
    def events(run_id: UUID, db=Depends(access)):
        return invoke(db.events, run_id)

    @api.post("/{run_id}/run", status_code=202)
    def start(run_id: UUID, body: Revision, db=Depends(access)):
        return invoke(db.start, run_id, body.version)

    @api.post("/{run_id}/decision")
    def decision(run_id: UUID, body: decision_body, db=Depends(access)):
        return invoke(db.decide, run_id, body.version, body.action,
                      None if authorized_ledger else body.reviewer)

    return api
