"""The background API persists work before acknowledging a submission."""
from datetime import date
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException
import psycopg
from pydantic import field_validator, model_validator

from ..expense_api import Claim, Decision, SignedDecision, Revision, call


class SignedClaim(Claim):
    scan_id: UUID | None = None
    purchase_date: date | None = None

    @field_validator("purchase_date", mode="before")
    @classmethod
    def printed_date(cls, value):
        if value is not None and (not isinstance(value, str) or len(value) != 10
                                  or date.fromisoformat(value).isoformat() != value):
            raise ValueError("Use YYYY-MM-DD for the purchase date.")
        return value

    @model_validator(mode="after")
    def check_attachment(self):
        if (self.scan_id is None) != (self.purchase_date is None):
            raise ValueError("Include a receipt scan and a purchase date together.")
        return self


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
    claim_body = SignedClaim if authorized_ledger else Claim

    @api.post("", status_code=202)
    def submit(body: claim_body, draft: bool = False, db=Depends(access)):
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

    if authorized_ledger:
        @api.post("/{run_id}/correct")
        def correct(run_id: UUID, body: Revision, db=Depends(access)):
            return invoke(db.correct, run_id, body.version)

    @api.post("/{run_id}/decision")
    def decision(run_id: UUID, body: decision_body, db=Depends(access)):
        return invoke(db.decide, run_id, body.version, body.action,
                      None if authorized_ledger else body.reviewer)

    return api
