"""The background API persists work before acknowledging a submission."""
from uuid import UUID

from fastapi import APIRouter, HTTPException
import psycopg

from ..expense_api import Claim, Decision, Revision, call


def invoke(fn, *args):
    try:
        return call(fn, *args)
    except psycopg.OperationalError as exc:
        raise HTTPException(503, "Expense storage unavailable. Retry with the same request ID.") from exc


def router(ledger):
    api = APIRouter(prefix="/api/expenses", tags=["Background expense review"])

    @api.post("", status_code=202)
    def submit(body: Claim, draft: bool = False):
        return invoke(ledger.submit, body.request_id, body.model_dump(exclude={"request_id"}), draft)

    @api.get("")
    def recent():
        return invoke(ledger.history)

    @api.get("/metrics")
    def metrics():
        return invoke(ledger.metrics)

    @api.get("/{run_id}")
    def read(run_id: UUID):
        return invoke(ledger.read, run_id)

    @api.get("/{run_id}/events")
    def events(run_id: UUID):
        return invoke(ledger.events, run_id)

    @api.post("/{run_id}/run", status_code=202)
    def start(run_id: UUID, body: Revision):
        return invoke(ledger.start, run_id, body.version)

    @api.post("/{run_id}/decision")
    def decision(run_id: UUID, body: Decision):
        return invoke(ledger.decide, run_id, body.version, body.action, body.reviewer)

    return api
