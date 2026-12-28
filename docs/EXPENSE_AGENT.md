# Expense review with LangGraph and Ollama

A reviewer submits a ¥6,800 train ticket. What happens when the same receipt arrives twice, or the model becomes unavailable halfway through a different claim? This local FastAPI app lets you inspect each saved check before you decide.

[Watch the captioned demo](media/expense-review.mp4?raw=true) · [Inspect the evaluation](BENCHMARK.md) · [Read the graph](../workplace_ops/expense_graph.py)

[![Recorded expense review, human approval and duplicate detection](media/expense-review.webp)](media/expense-review.mp4?raw=true)

For automatic retries and recovery across worker processes, see the [separate PostgreSQL and Redis walkthrough](BACKGROUND_REVIEWS.md). The following steps use SQLite.

## Run the project

Use Python 3.11 or 3.12. From the repository root, run the following commands.

```bash
python3.12 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements-dev.txt
python -m pytest -q
```

If your environment already exists, activate it and repeat the install step to pick up LangGraph.

**Start with a local LLM.** Launch [Ollama](https://ollama.com/download) or run `ollama serve` in a separate terminal. Then start the app in the activated environment.

```bash
ollama pull llama3.2
WORKPLACE_AI_MODE=ollama WORKPLACE_OLLAMA_MODEL=llama3.2 python -m workplace_ops
```

**Run without a model download.** Start the same graph with the built-in Naive Bayes classifier.

```bash
WORKPLACE_AI_MODE=deterministic python -m workplace_ops
```

Open [Expense review](http://127.0.0.1:8000/expenses). The top label shows the configured route for new claims. A saved claim retains its original planner and model. Confirm a live call by inspecting the tokens and latency after a new, complete claim.

Use fictional data. A reviewer label is for the local audit history only. This simulation has no payment connection or production authentication. Keep it on loopback.

## Reproduce the demo

1. Choose **Train fare** and click **Run review**. The ¥6,800 claim should reach **Ready for human review**. Use a fresh receipt reference if you already approved the sample.
2. Click **Approve locally**. Submit the same vendor and reference again. The ledger stops the duplicate before another model call.
3. Choose **Over limit**. The software tool compares ¥13,000 with the ¥12,000 ceiling. **Missing receipt** stops at the first check.
4. Try **Mixed items**. The expense needs clarification. A disagreement between the model and the local classifier also stops review.
5. To inspect individual steps, choose a new receipt and click **Save for later**, then **One step**. Refresh the page, reopen the claim in **Recent reviews** and select **Resume checks**.

## How the graph makes decisions

```mermaid
flowchart TD
    R[Read the last SQLite checkpoint] --> C{Next check}
    C -->|Reference missing| B[Stop for clarification]
    C -->|Reference supplied| D{Already approved?}
    D -->|Yes| B
    D -->|No| P[Select a policy using Ollama or Naive Bayes]
    P -->|Travel, software or supplies| V{Policy agrees and amount fits?}
    P -->|Refer or invalid output| B
    P -->|Model unavailable| W[Pause and save failure]
    W -->|Explicit retry, up to three attempts| R
    V -->|No| B
    V -->|Yes| H[Wait for a person]
    H -->|Approve| L[Recheck ledger and save local decision]
```

The [compiled graph](../workplace_ops/expense_graph.py) uses conditional edges to call read-only checks. It resumes at the first missing check. An invocation of `POST /api/expenses/{id}/run` can advance through three checks. The `/step` endpoint advances by one. All revisions, including failures, commit to SQLite with their audit events.

The [Ollama adapter](../workplace_ops/expense_policy.py) sends a scrubbed description to the loopback generation API. Only travel, software, supplies or referral are valid replies. The model receives no separate vendor, amount, reference or reviewer field. Scrubbing is best effort. Use a local model and keep sensitive information out of the description.

The [service](../workplace_ops/expenses.py) checks for a reference, without authenticating a receipt image. It flags instructions and common out-of-scope purchases for clarification even when both selectors agree. It applies fixed ceilings in whole yen of ¥20,000 for travel, ¥12,000 for software and ¥5,000 for supplies. Model output cannot change those limits or approve a claim.

## Retry a model outage

In an isolated demo, start the app in Ollama mode with the model service offline. Run a claim with a fresh receipt. Its first two checks survive the failure. Restart the app with the same database and restore Ollama. Reopen that record and click **Retry model**. You should see the first two checks exactly once. The [recorded recovery test](evidence/recovery.json) also verifies that an early approval was rejected and replaying the final decision recorded one approval.

Timeouts, connection failures and missing models require explicit retries. The third unsuccessful attempt closes the claim. Invalid model output or inconsistent policy selection closes it immediately. Correct the problem and start a fresh claim. There is no automatic fallback to a more permissive decision.

## Inspect the evidence

- [Local API reference](http://127.0.0.1:8000/docs) and [aggregate metrics](http://127.0.0.1:8000/api/expenses/metrics)
- [208-case evaluation, offline report and live instructions](BENCHMARK.md)
- [Original 48-case pilot and recovery experiment](EVALUATION.md)
- [Workflow and failure tests](../tests/test_expenses.py)

The dashboard aggregates the 100 most recently updated reviews. Model calls count saved attempts, including failures. Latency is client wall time around the Ollama request. Token counts come from model responses. Sliding-window summaries omit abandoned responses that lost a revision race. The browser shows the 30 most recent reviews.
