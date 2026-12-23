# Expense review agent

A reviewer can enter a fictional purchase, see why it passed or stopped, and resume an unfinished check after restarting the app. Only a reviewer can record approval. All entries stay in the local demo. There is no payment integration.

## Run the demo

From the repository root, with Python 3.11 or 3.12 installed, run the following commands.

```bash
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements-dev.txt
python -m workplace_ops
```

Open [Expense review](http://127.0.0.1:8000/expenses). The default mode needs no model download or API key. Use fictional data only. The reviewer label supplies a name for the activity log and provides no authentication.

1. Choose **Train fare**. Keep the ¥6,800 amount and the sample reference. Click **Save for later**, then **One step**. Reload the page, pick the claim from history and click **Resume checks**. The trace should contain three different tools.
2. Click **Approve locally**. Submit the same vendor and reference again with **Run review**. The ledger check should block the second claim. Use a new reference to repeat this example on a database that already contains the first approval.
3. Select **Over limit** to test a ¥13,000 subscription against a ¥12,000 ceiling. Try **Missing receipt** to see an early stop.
4. Change the purpose to “Taxi and printer toner” and supply a new reference. The local classifier refers mixed purchases to a person for itemization.

The API is documented under **Local expense review** in [FastAPI](http://127.0.0.1:8000/docs).

## How decisions work

| Check | What the application can establish |
|---|---|
| Receipt | A reference was supplied. The demo does not read or authenticate receipts. |
| Ledger | The same normalized vendor and reference have no earlier local approval. Case and spaces are normalized. Reference hyphens are ignored. |
| Policy | Whole yen only. Fictional ceilings are ¥20,000 for travel, ¥12,000 for software and ¥5,000 for supplies. |

The [local planner](../workplace_ops/expense_policy.py) checks missing references and duplicate claims first, then uses a small multinomial Naive Bayes model to select a policy. It learns word counts from 15 labeled English examples. Unknown or mixed categories require manual clarification. Descriptions with misleading keywords may still be misclassified.

To try model-directed tool selection, start Ollama locally, install a model and restart the app with the following environment.

```bash
ollama pull llama3.2
WORKPLACE_AI_MODE=ollama WORKPLACE_OLLAMA_MODEL=llama3.2 python -m workplace_ops
```

The planner receives the scrubbed purpose, previous observations and remaining choices at each turn. The fixed loopback endpoint receives no separate vendor, reviewer or reference fields. Do not put sensitive information in the purpose. Scrubbing is best effort. The model can choose a read-only tool or request human review. The server rejects unexpected tools, repeated actions, extra arguments and policy disagreements. A malformed reply or timeout blocks the claim. A blocked record remains closed. Submit a corrected claim to investigate again.

The model never writes a ledger entry. The [review service](../workplace_ops/expenses.py) allows at most three tool calls. All three checks must pass before it accepts a reviewer decision. Model calls run outside the transaction. Version checks reject stale results, including responses that arrive after cancellation.

## Recovery and duplicate protection

The browser drives a bounded loop of requests. Each successful step saves a trace and revision in SQLite. Pausing closes no outstanding job. Reopen the record to continue from the last committed step. The demo has no background queue.

- Reusing a request UUID with the same normalized claim returns the existing record. A changed payload yields HTTP 409.
- A decision uses the latest revision. The service checks the ledger again inside a write transaction and a unique index enforces one approval per normalized vendor and reference.
- Retrying the same decision with the same reviewer returns the stored result. Conflicting decisions fail. No money moves.
- The state and audit event commit together. The reviewer field is a local demonstration label. Keep the app on loopback.

## Reproduce the routing comparison

```bash
python -m pytest -q
PYTHONPATH=. python tests/test_expense_benchmark.py
```

The [24 synthetic descriptions](../tests/expense_cases.json) are split evenly among travel, software, supplies and referral. The [paired test](../tests/test_expense_benchmark.py) uses the same inputs and expected labels for both routers. It scores exact matches, including appropriate referrals.

| Router | Expected route | Unnecessary referrals | Incorrect spending policy |
|---|---:|---:|---:|
| Keyword baseline | 18/24 | 6 | 0 |
| Local classifier with abstention | 21/24 | 3 | 0 |

The local classifier recognized the subway, developer analytics and shipping envelope examples missed by the baseline. It referred the ferry, VPN and stapler cases. Keep the ability to abstain and expand the vocabulary against a separate validation set before broadening use.

These are development fixtures with known labels. The comparison measures local policy routing only. It says nothing about live LLM accuracy, customer outcomes or production savings. The [workflow tests](../tests/test_expenses.py) exercise the FastAPI application, SQLite, concurrent approval and restart recovery. The Ollama tests use simulated responses, including invalid tool requests and timeouts.
