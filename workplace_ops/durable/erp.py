"""Loopback-only simulated ERP. Independent storage per tenant; no payments.

The authoritative record is keyed by the expense claim UUID. A repeated request
with the same canonical payload returns the original reference, while a changed
payload is rejected. This is safe when the client times out after a write.
"""
from hashlib import sha256
import json
import os
from pathlib import Path
import sqlite3
from threading import Lock
from uuid import UUID

from fastapi import FastAPI, Header, HTTPException
from pydantic import BaseModel, ConfigDict, Field

from .telemetry import span
from opentelemetry.trace import SpanKind

TENANTS = frozenset({"north", "south"})


class ERPEntry(BaseModel):
    model_config = ConfigDict(extra="forbid")
    claim_id: UUID
    tenant: str
    vendor: str = Field(min_length=1)
    receipt: str = Field(min_length=1)
    yen: int = Field(gt=0, strict=True)
    currency: str = "JPY"


class LocalERP:
    def __init__(self, path):
        self.path = str(path)
        self.lock = Lock()
        with self.connection() as db:
            db.execute("""CREATE TABLE IF NOT EXISTS erp_entries (
                tenant TEXT NOT NULL,
                claim_id TEXT NOT NULL,
                payload_hash TEXT NOT NULL,
                reference TEXT NOT NULL,
                payload_json TEXT NOT NULL,
                PRIMARY KEY (tenant,claim_id),
                UNIQUE (tenant,reference)
            )""")

    def connection(self):
        db = sqlite3.connect(self.path, timeout=5)
        db.row_factory = sqlite3.Row
        return db

    @staticmethod
    def normalize(entry):
        if entry.tenant not in TENANTS or entry.currency != "JPY":
            raise ValueError("Unsupported organization or currency.")
        data = entry.model_dump(mode="json")
        canonical = json.dumps(data, sort_keys=True, separators=(",", ":"))
        return canonical, sha256(canonical.encode()).hexdigest()

    def post(self, entry):
        canonical, fingerprint = self.normalize(entry)
        ref = "ERP-" + sha256((entry.tenant + ":" + str(entry.claim_id)).encode()).hexdigest()[:16].upper()
        with self.lock, self.connection() as db:
            existing = db.execute("""SELECT reference,payload_hash FROM erp_entries
                WHERE tenant=? AND claim_id=?""", (entry.tenant, str(entry.claim_id))).fetchone()
            if existing:
                if existing["payload_hash"] != fingerprint:
                    raise ValueError("Idempotency conflict: claim contents changed.")
                return {"reference": existing["reference"], "created": False}
            db.execute("""INSERT INTO erp_entries
                (tenant,claim_id,payload_hash,reference,payload_json)
                VALUES (?,?,?,?,?)""", (entry.tenant, str(entry.claim_id), fingerprint, ref, canonical))
            return {"reference": ref, "created": True}

    def read(self, tenant, claim_id):
        if tenant not in TENANTS:
            raise KeyError("Unknown organization.")
        with self.connection() as db:
            row = db.execute("""SELECT reference,payload_json FROM erp_entries
                WHERE tenant=? AND claim_id=?""", (tenant, str(claim_id))).fetchone()
            return None if row is None else {"reference": row["reference"],
                                              "entry": json.loads(row["payload_json"])}


def create_app(store=None):
    store = store or LocalERP(os.environ.get("WORKPLACE_ERP_SQLITE", "/tmp/workplace-local-erp.db"))
    app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)

    def check(secret, tenant):
        expected = os.environ.get("WORKPLACE_ERP_TOKEN_" + tenant.upper())
        if not expected or not secret or len(secret) != len(expected):
            raise HTTPException(403, "ERP service authentication required.")
        from secrets import compare_digest
        if not compare_digest(secret, expected):
            raise HTTPException(403, "ERP service authentication required.")

    @app.get("/health")
    def health():
        return {"status": "ok", "mode": "simulated"}

    @app.post("/entries")
    def create(entry: ERPEntry, x_erp_token: str | None = Header(default=None),
               traceparent: str | None = Header(default=None)):
        check(x_erp_token, entry.tenant)
        try:
            with span("erp", "erp.store.post", parent={"traceparent": traceparent} if traceparent else {}, kind=SpanKind.SERVER):
                return store.post(entry)
        except ValueError as exc:
            raise HTTPException(409, str(exc)) from exc

    @app.get("/entries/{tenant}/{claim_id}")
    def read(tenant: str, claim_id: UUID, x_erp_token: str | None = Header(default=None),
               traceparent: str | None = Header(default=None)):
        check(x_erp_token, tenant)
        try:
            with span("erp", "erp.store.lookup", parent={"traceparent": traceparent} if traceparent else {}, kind=SpanKind.SERVER):
                item = store.read(tenant, claim_id)
        except KeyError as exc:
            raise HTTPException(404, "Unknown organization.") from exc
        if item is None:
            raise HTTPException(404, "ERP record not found.")
        return item

    return app


if __name__ == "__main__":
    import uvicorn
    uvicorn.run(create_app(), host="127.0.0.1", port=8099)
