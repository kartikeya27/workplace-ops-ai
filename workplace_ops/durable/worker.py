"""Redis carries only job IDs. PostgreSQL leases fence late or duplicate deliveries."""
from .runtime_metrics import observe, start_metrics
import logging
import os
import time
from uuid import UUID, uuid4

from opentelemetry.trace import SpanKind, StatusCode
import psycopg
from psycopg.types.json import Jsonb
import redis

from .. import expense_graph as graph, expense_policy as policy
from .telemetry import span
from .ledger import Ledger, duplicate, event, public

LOG = logging.getLogger("expenses.worker")
READY = "workplace:expenses:ready"
LEASE_SECONDS = 45  # Longer than the Ollama client's 30-second request timeout.
SIGNAL_SECONDS = 3


class StaleLease(Exception):
    """Another worker, cancellation or the deadline superseded this result."""


def select_policy(run):
    with span("worker", "expense.select", planner=run["planner"]) as activity:
        tool, metrics = policy.choose(run)
        activity.set_attribute("tool", tool)
        for key in ("input_tokens", "output_tokens", "server_ms"):
            if key in metrics:
                activity.set_attribute(key, metrics[key])
        if "error" in metrics:
            activity.set_status(StatusCode.ERROR)
        return tool, metrics


class Worker:
    def __init__(self, ledger, client, *, queue=READY, lease_seconds=LEASE_SECONDS):
        self.ledger = ledger
        self.redis = client
        self.queue = queue
        self.lease_seconds = lease_seconds
        mode = os.getenv("WORKPLACE_EXPENSE_TOOLS", "native")
        if mode not in ("native", "mcp"):
            raise ValueError("Choose native or mcp for WORKPLACE_EXPENSE_TOOLS")
        self.policies = None
        if mode == "mcp":
            from .policy_client import PolicyClient
            self.policies = PolicyClient()
        self.workflow = graph.compile_graph(self.checkpoint, choose=select_policy)

    def dispatch(self):
        """Sweep expired work and issue bounded, repeatable notifications.

        Claim publication slots under a short lock. A process crash or Redis
        outage after commit only costs one notification interval.
        """
        with self.ledger.connect() as db:
            exhausted = db.execute("""
                WITH stale AS (
                    SELECT id FROM expense_jobs WHERE status='running' AND job<>'draft'
                    AND (deadline <= now() OR (attempts >= %s AND lease_until <= now()))
                    ORDER BY deadline LIMIT 100 FOR UPDATE SKIP LOCKED
                )
                UPDATE expense_jobs j SET status='blocked',lease=NULL,lease_until=NULL,
                    job=CASE WHEN deadline <= now() THEN 'expired' ELSE 'failed' END,
                    detail=CASE WHEN deadline <= now() THEN 'Review deadline expired.'
                                ELSE 'Worker retry limit reached.' END,
                    version=version+1,updated_at=now()
                FROM stale WHERE j.id=stale.id RETURNING j.*""", (graph.MAX_ATTEMPTS,)).fetchall()
            for row in exhausted:
                event(db, row, row["job"])
            due = db.execute("""
                WITH due AS (
                    SELECT id FROM expense_jobs WHERE status='running' AND job<>'draft'
                    AND due_at <= now() AND signal_after <= now() AND deadline > now()
                    AND attempts < %s AND (lease IS NULL OR lease_until <= now())
                    ORDER BY due_at,id LIMIT 100 FOR UPDATE SKIP LOCKED
                )
                UPDATE expense_jobs j SET signal_after=now()+%s * interval '1 second'
                FROM due WHERE j.id=due.id
                RETURNING j.id,extract(epoch FROM j.due_at) AS priority""",
                (graph.MAX_ATTEMPTS, SIGNAL_SECONDS)).fetchall()
        if due:
            # One sorted-set member per claim, including during a long backlog.
            self.redis.zadd(self.queue, {str(r["id"]): float(r["priority"]) for r in due}, nx=True)
        return len(due)

    def acquire(self, run_id):
        token = uuid4()
        with self.ledger.connect() as db:
            row = db.execute("""
                WITH candidate AS (
                    SELECT id,lease IS NOT NULL AS recovered FROM expense_jobs
                    WHERE id=%s AND status='running' AND job<>'draft' AND due_at <= now()
                      AND deadline > clock_timestamp() AND attempts < %s
                      AND (lease IS NULL OR lease_until <= clock_timestamp())
                    FOR UPDATE SKIP LOCKED
                )
                UPDATE expense_jobs j SET job='active',attempts=attempts+1,lease=%s,
                    recoveries=recoveries + candidate.recovered::int,
                    lease_until=least(deadline,clock_timestamp()+%s * interval '1 second'),
                    version=version+1,updated_at=now(),
                    detail=CASE WHEN candidate.recovered THEN 'Worker resumed after an expired lease.'
                                ELSE 'Worker started.' END
                FROM candidate WHERE j.id=candidate.id RETURNING j.*,candidate.recovered""",
                (run_id, graph.MAX_ATTEMPTS, token, self.lease_seconds)).fetchone()
            if not row:
                return None
            event(db, row, "recovered" if row.pop("recovered") else "acquired")
            return {"run": public(row), "lease": str(token), "remaining": 3,
                    "trace_parent": row["trace_parent"]}

    def checkpoint(self, state, tool):
        with span("worker", "expense." + tool) as activity:
            result = self._persist_check(state, tool)
            activity.set_attribute("result", result["status"])
            if result["job"] in ("retry_wait", "failed"):
                activity.set_status(StatusCode.ERROR)
            return result

    def _persist_check(self, state, tool):
        """Commit one graph step with its audit event and next scheduling decision."""
        previous = state["run"]
        mcp = None
        if tool in policy.LIMITS and not policy.selection_error(previous["purpose"], tool):
            if self.policies is not None:
                # Do not hold a database lock while waiting for the policy server.
                mcp = self.policies.check(tool, previous["yen"],
                    previous["policy_snapshot"][tool + "_yen"] if previous.get("policy_snapshot") else policy.LIMITS[tool])
            elif previous["trace"][-1].get("mcp", {}).get("error"):
                mcp = {"error": "disabled", "name": "check_" + tool}
        with self.ledger.connect() as db:
            row = db.execute("""SELECT * FROM expense_jobs WHERE id=%s AND version=%s
                AND lease=%s AND job='active' AND lease_until > clock_timestamp() FOR UPDATE""",
                (previous["id"], previous["version"], state["lease"])).fetchone()
            if row is None:
                raise StaleLease()
            run = public(row)
            status, detail = graph.record_step(state, tool, run, mcp=mcp,
                                               duplicate_found=tool == "ledger" and duplicate(db, run))
            delay = 0
            if tool == "planner_error" or (mcp and "error" in mcp):
                if status == "running" and run["attempts"] < graph.MAX_ATTEMPTS:
                    delay = 2 ** (run["attempts"] - 1)
                    job = "retry_wait"
                    detail = f"Checks saved. Retrying in {delay} seconds."
                else:
                    status, job = "blocked", "failed"
                    detail = ("MCP policy check failed. Review manually." if mcp
                              else "Model unavailable. Review manually.")
            else:
                job = "active" if status == "running" else "complete"
            active = job == "active"
            saved = db.execute("""
                UPDATE expense_jobs SET trace=%s, status=%s, detail=%s, job=%s,
                    version=version+1, updated_at=now(), signal_after=now(),
                    due_at=now()+%s * interval '1 second',
                    lease=CASE WHEN %s THEN lease ELSE NULL END,
                    lease_until=CASE WHEN %s THEN least(deadline,clock_timestamp()+%s * interval '1 second') END
                WHERE id=%s AND lease=%s AND lease_until > clock_timestamp() RETURNING *""",
                (Jsonb(run["trace"]), status, detail, job, delay, active, active,
                 self.lease_seconds, run["id"], state["lease"])).fetchone()
            if saved is None:
                raise StaleLease()
            action = "mcp_error" if mcp and "error" in mcp else tool
            event(db, saved, "retry_scheduled" if delay else action)
            return public(saved)

    @observe("worker_delivery")
    def deliver(self, run_id):
        state = self.acquire(run_id)
        if state is None:
            return None
        parent = state.pop("trace_parent")
        with span("worker", "expense.process", parent={"traceparent": parent} if parent else {},
                  kind=SpanKind.CONSUMER, attempt=state["run"]["attempts"]) as activity:
            try:
                result = self.workflow.invoke(state, config={"recursion_limit": 10})["run"]
            except StaleLease:
                activity.set_attribute("job", "stale")
                return None
            activity.set_attribute("job", result["job"])
            if result["job"] in ("retry_wait", "failed"):
                activity.set_status(StatusCode.ERROR)
            return result

    def tick(self, *, wait=True):
        self.dispatch()
        if wait:
            result = self.redis.bzpopmin(self.queue, timeout=1)
            if not result:
                return None
            member = result[1]
        else:
            result = self.redis.zpopmin(self.queue)
            if not result:
                return None
            member = result[0][0]
        try:
            run_id = UUID(member.decode("ascii") if isinstance(member, bytes) else member)
        except (ValueError, TypeError):
            LOG.warning("Discarded invalid notification")
            return None
        return self.deliver(run_id)


def main():
    logging.basicConfig(level=logging.INFO)
    start_metrics()
    ledger = Ledger(os.environ["WORKPLACE_PG_DSN"], tenant=os.getenv("WORKPLACE_EXPENSE_TENANT"))
    client = redis.Redis.from_url(os.environ["WORKPLACE_REDIS_URL"], socket_connect_timeout=2,
                                  socket_timeout=3, retry_on_error=[])
    ledger.initialize()
    worker = Worker(ledger, client)
    LOG.info("Expense worker ready")
    while True:
        try:
            worker.tick()
        except (psycopg.Error, redis.RedisError) as exc:
            LOG.warning("Dependency unavailable (%s). Retrying.", type(exc).__name__)
            time.sleep(1)
        except Exception as exc:
            # Don't acknowledge an incomplete claim. The lease will expire.
            LOG.error("Worker step interrupted (%s). Lease recovery scheduled.", type(exc).__name__)
            time.sleep(1)


if __name__ == "__main__":
    main()
