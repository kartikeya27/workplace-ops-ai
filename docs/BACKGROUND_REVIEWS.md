# Background expense reviews

A reviewer queues a claim and can close the browser. PostgreSQL saves each completed check. Redis wakes a worker when a claim is ready. If the process stops after the receipt and duplicate checks, its replacement can resume with the spending policy. A person still makes the final decision. Every claim in this demo is fictional.

[Worker](../workplace_ops/durable/worker.py) · [Ledger](../workplace_ops/durable/ledger.py) · [Integration tests](../tests/test_expense_workers.py) · [Model evaluation](BENCHMARK.md)

## Run on a Mac

Start Docker Desktop. From this checkout, run the commands below. The first build downloads the container images and Python dependencies.

```bash
docker compose -f compose.expenses.yaml up -d --build --scale worker=2 --wait
docker compose -f compose.expenses.yaml ps
python -m scripts.check_workers
open http://127.0.0.1:8010/expenses
```

The check submits a ¥6,800 fare and a ¥13,000 software purchase twice each, with fresh IDs on every run. Expect one reviewable claim and one blocked claim. Both request replays must return the original ID. The check leaves the two records in history and makes no approvals.

The header should say **PostgreSQL · Redis** and **Offline · Naive Bayes**. Compose uses the local classifier to exercise worker recovery without a model download. The [separate SQLite demo](EXPENSE_AGENT.md) and its data on port 8000 are unchanged. The two demos have independent histories. This stack starts with an empty PostgreSQL volume on first use. There is no migration of the SQLite file.

## See work survive a restart

1. Stop just the workers with `docker compose -f compose.expenses.yaml stop worker`.
2. Select **Train fare**, use a new receipt reference and choose **Queue review**. Inspect the queued state and refresh the browser. Reopen the record under **Recent reviews**.
3. Start the workers with `docker compose -f compose.expenses.yaml start worker`. The open claim updates automatically. **View audit events** lists submission, acquisition, receipt, ledger and travel in order.
4. Approve the fictional fare and submit a new claim with the same vendor and receipt. The second claim should stop at the duplicate search. No funds move.
5. For a cancellation test, save a draft with **Save for later**, then cancel it. A cancelled claim cannot return to review.

Use these commands to inspect the workers or stop this stack. The named PostgreSQL volume survives `down`.

```bash
docker compose -f compose.expenses.yaml logs --tail 40 worker
docker compose -f compose.expenses.yaml down
```

## Delivery and failure rules

| Situation | What happens |
|---|---|
| API response is lost | A unique request ID identifies a submission. Repeating the same payload returns the saved record. Changing it returns HTTP 409. |
| Redis loses a notification | The next worker scan can publish the claim ID again after the three-second notification interval. Redis contains IDs and scheduling scores only. |
| Two workers receive one ID | PostgreSQL grants one lease. A fresh lease token and revision must match at each checkpoint. No database lock is held during model inference. |
| Worker exits mid-review | A 45-second lease expires. Another worker resumes after the last committed step. An unfinished read-only call can run again. |
| Model times out or is unavailable | A worker schedules retries after one and two seconds. Three worker attempts total, including crash recoveries, are allowed. Invalid replies stop immediately. |
| Work runs out of time | A 180-second deadline starts on queueing. A worker sweep marks expired work blocked. Drafts and claims already awaiting human review have no processing timeout. |
| Claim cancelled during inference | Cancellation clears the lease. A late result cannot update the claim. A stale cancellation request returns HTTP 409. Refresh the record first. |
| Two people approve the same receipt | A transaction locks the vendor and receipt pair, rechecks the current policy and checks the ledger. A partial unique index permits one approval. |

The database is the source of truth for the queue. A claim and its due time are written in the same transaction. Each committed revision and audit event also share a transaction. Notifications use at-least-once delivery. The code does not promise exactly-once model calls. At least one worker must be available to dispatch, retry or expire work.

## API and observability

- `POST /api/expenses` returns HTTP 202 after persistence. Add `?draft=true` to save without queueing. Use `POST /api/expenses/{id}/run` with the saved version to start a draft.
- `GET /api/expenses/{id}` returns the business status, job state, version, attempts, recoveries and trace. `GET /api/expenses/{id}/events` returns the ordered audit history.
- `POST /api/expenses/{id}/decision` takes an action, reviewer label and current version. Workers cannot approve expenses.
- `GET /api/expenses/metrics` summarizes the last 100 reviews, including attempts, recovery count, tool calls and model latency. The general ticket audit endpoint continues to use SQLite.
- The local-only Compose stack exposes just the web app on loopback. The example database credentials are for this isolated demo. There is no real identity verification, payment integration or production deployment.

## Integration checks and optional Ollama

The regular `python -m pytest -q` command needs no external services. The worker suite runs only when both test variables are set. Use a dedicated test database and Redis instance with permission to create and drop isolated test schemas. Each test owns a randomly named schema and a single Redis key.

```bash
python -m pip install -r requirements-dev.txt -r requirements-worker.txt
export TEST_EXPENSE_DSN='postgresql://USER:PASSWORD@127.0.0.1:55432/expense_tests'
export TEST_EXPENSE_REDIS='redis://127.0.0.1:56379/1'
python -m pytest -q tests/test_expense_workers.py
```

These example addresses are for separate test services. The Compose demo keeps database ports private. The tests cover a real child process exiting between checkpoints, expired leases, message loss, duplicate deliveries, cancellation, concurrent approvals and 24 claims across four workers. The retry tests simulate provider replies so failures are repeatable.

For local Ollama, run the Python API and worker natively on the same host as Ollama with your own separate PostgreSQL and Redis services. Set `WORKPLACE_PG_DSN` in both processes, `WORKPLACE_REDIS_URL` for the worker, and `WORKPLACE_AI_MODE=ollama` plus `WORKPLACE_OLLAMA_MODEL=llama3.2` for the API. Start `python -m workplace_ops.durable.worker` in one terminal and `python -m workplace_ops` in the other. The worker uses the model selected at submission and contacts only its own loopback address. The default Compose containers cannot reach a Mac's Ollama server through their own loopback.
