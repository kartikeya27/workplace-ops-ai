"""Durable ERP sync with at-least-once delivery and idempotent external writes."""
from .runtime_metrics import observe, start_metrics
import logging
import os
import time

import httpx

from .ledger import Ledger
from .telemetry import carrier, span
from opentelemetry.trace import SpanKind, StatusCode

LOG = logging.getLogger("expense.erp_sync")
MAX_ATTEMPTS = 6


class ERPClient:
    def __init__(self, base_url=None, token=None):
        self.base_url = (base_url or os.getenv("WORKPLACE_ERP_URL", "http://127.0.0.1:8099")).rstrip("/")
        self.token = token if token is not None else os.getenv("WORKPLACE_ERP_TOKEN", "")

    @property
    def headers(self):
        if not self.token:
            raise ValueError("ERP service token is not configured.")
        return {"X-ERP-Token": self.token}

    @observe("erp_post")
    def post(self, payload):
        with httpx.Client(timeout=3, trust_env=False) as client:
            response = client.post(self.base_url + "/entries", json=payload, headers={**self.headers, **carrier()})
            response.raise_for_status()
            return response.json()["reference"]

    @observe("erp_lookup")
    def lookup(self, tenant, claim_id):
        with httpx.Client(timeout=3, trust_env=False) as client:
            response = client.get(self.base_url + "/entries/" + tenant + "/" + str(claim_id),
                                  headers={**self.headers, **carrier()})
            if response.status_code == 404:
                return None
            response.raise_for_status()
            return response.json()["reference"]


class ERPSync:
    def __init__(self, ledger, client=None):
        if ledger.tenant not in {"north", "south"}:
            raise ValueError("ERP sync requires a tenant-specific signed-in ledger.")
        self.ledger = ledger
        self.client = client or ERPClient()

    @observe("erp_tick")
    def tick(self):
        # Row lock held across a short, bounded local call so two workers cannot
        # deliver one claim simultaneously. A crash releases it; ERP is idempotent.
        with self.ledger.connect() as db:
            row = db.execute("""SELECT o.*, j.trace_parent FROM expense_erp_outbox o
                JOIN expense_jobs j ON j.id=o.claim_id
                WHERE o.tenant=%s AND j.status='approved'
                  AND o.state='pending' AND o.due_at <= now()
                ORDER BY o.due_at,o.claim_id LIMIT 1 FOR UPDATE OF o SKIP LOCKED""",
                (self.ledger.tenant,)).fetchone()
            if row is None:
                return False
            with span("erp-sync", "erp.attempt", parent={"traceparent": row["trace_parent"]} if row["trace_parent"] else {}, tenant=self.ledger.tenant, attempt=row["attempts"] + 1) as attempt_span:
                try:
                    # Positive read evidence handles a previous post whose response
                    # was lost. Never overwrite another claim's ERP reference.
                    with span("erp-sync", "erp.lookup", kind=SpanKind.CLIENT):
                        reference = self.client.lookup(row["tenant"], row["claim_id"])
                    if reference is None:
                        with span("erp-sync", "erp.post", kind=SpanKind.CLIENT):
                            reference = self.client.post(row["payload"])
                    if not isinstance(reference, str) or not reference.startswith("ERP-"):
                        raise ValueError("Unexpected ERP reference.")
                    db.execute("""UPDATE expense_erp_outbox
                        SET state='synchronized',erp_reference=%s,attempts=attempts+1,
                            last_error=NULL WHERE claim_id=%s""",
                        (reference, row["claim_id"]))
                    db.execute("""INSERT INTO expense_erp_events(claim_id,action,detail)
                        VALUES (%s,'synchronized',%s)""", (row["claim_id"], reference))
                    attempt_span.set_attribute("outcome", "synchronized")
                except Exception as exc:
                    attempt_span.set_status(StatusCode.ERROR)
                    attempt = row["attempts"] + 1
                    exhausted = attempt >= MAX_ATTEMPTS
                    attempt_span.set_attribute("outcome", "manual_review" if exhausted else "retry")
                    delay = min(2 ** min(attempt, 6), 60)
                    db.execute("""UPDATE expense_erp_outbox
                        SET state=%s,attempts=%s,last_error=%s,
                            due_at=now()+(%s * interval '1 second')
                        WHERE claim_id=%s""",
                        ("manual_review" if exhausted else "pending", attempt,
                         type(exc).__name__ + ": " + str(exc)[:200], delay, row["claim_id"]))
                    db.execute("""INSERT INTO expense_erp_events(claim_id,action,detail)
                        VALUES (%s,%s,%s)""",
                        (row["claim_id"], "manual_review" if exhausted else "retry",
                         type(exc).__name__ + ": " + str(exc)[:200]))
                    LOG.warning("ERP synchronization %s for claim %s: %s",
                                "escalated" if exhausted else "scheduled for retry", row["claim_id"], type(exc).__name__)
            return True


def main():
    logging.basicConfig(level=logging.INFO)
    start_metrics()
    tenant = os.environ["WORKPLACE_EXPENSE_TENANT"]
    ledger = Ledger(os.environ["WORKPLACE_PG_DSN"], tenant=tenant)
    ledger.initialize()
    worker = ERPSync(ledger)
    LOG.info("Local simulated ERP sync ready: %s", tenant)
    while True:
        try:
            if not worker.tick():
                time.sleep(1)
        except Exception as exc:
            LOG.warning("ERP sync dependency unavailable (%s)", type(exc).__name__)
            time.sleep(2)


if __name__ == "__main__":
    main()
