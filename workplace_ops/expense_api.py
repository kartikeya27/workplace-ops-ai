"""FastAPI endpoints for the simulated back-office reviewer."""
from typing import Literal
from uuid import UUID

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, ConfigDict, Field, field_validator

from . import expense_graph, expense_metrics, expenses


class Input(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class Claim(Input):
    request_id: UUID
    vendor: str = Field(min_length=2, max_length=64, pattern=r"^[a-zA-Z0-9][a-zA-Z0-9 .&'-]+$")
    purpose: str = Field(min_length=3, max_length=240)
    receipt: str = Field(default="", max_length=40, pattern=r"^([a-zA-Z0-9][a-zA-Z0-9 -]*)?$")
    yen: int = Field(strict=True, ge=1, le=10000000)

    @field_validator("vendor")
    @classmethod
    def normalize_vendor(cls, value):
        return " ".join(value.upper().split())

    @field_validator("receipt")
    @classmethod
    def normalize_reference(cls, value):
        return value.upper().replace(" ", "").replace("-", "")


class Revision(Input):
    version: int = Field(strict=True, ge=0)


class SignedDecision(Revision):
    action: Literal["approve", "reject", "cancel"]


class Decision(SignedDecision):
    reviewer: str = Field(min_length=2, max_length=50, pattern=r"^[a-zA-Z0-9 ._()-]+$")


def call(operation, *args):
    try:
        return operation(*args)
    except KeyError as exc:
        raise HTTPException(404, "Review not found") from exc
    except ValueError as exc:
        raise HTTPException(409, str(exc)) from exc


def router(path):
    api = APIRouter(prefix="/api/expenses", tags=["Local expense review"])

    @api.post("")
    def create(body: Claim):
        return call(expenses.submit, path, str(body.request_id),
                    body.model_dump(exclude={"request_id"}))

    @api.get("")
    def recent():
        with expenses.transaction(path) as db:
            rows = db.execute("""SELECT id, vendor, receipt, yen, status FROM expense_reviews
                                 ORDER BY updated_at DESC, rowid DESC LIMIT 30""")
            return [dict(row) for row in rows]

    @api.get("/metrics")
    def metrics():
        return expense_metrics.recent(path)

    @api.get("/{run_id}")
    def read(run_id: UUID):
        with expenses.transaction(path) as db:
            return call(expenses.get, db, str(run_id))

    @api.post("/{run_id}/step")
    def advance(run_id: UUID, body: Revision):
        return call(expense_graph.advance, path, str(run_id), body.version, True)

    @api.post("/{run_id}/run")
    def run_all(run_id: UUID, body: Revision):
        return call(expense_graph.advance, path, str(run_id), body.version)

    @api.post("/{run_id}/decision")
    def decision(run_id: UUID, body: Decision):
        return call(expenses.decide, path, str(run_id), body.version, body.action, body.reviewer)

    return api
