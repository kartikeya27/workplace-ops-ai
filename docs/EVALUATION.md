# Expense routing pilot · 48 synthetic claims

These are the historical pilot results. The [208-case evaluation](BENCHMARK.md) repeats these inputs, adds a separate challenge set and tests an independent grader.

Across 48 synthetic descriptions, Llama 3.2 selected the expected tool 46 times. Naive Bayes selected it 42 times. Requiring agreement caught both Llama errors and also blocked six eligible claims. This tradeoff matters to a reviewer who must resolve extra cases.

[Per-case measurements](evidence/llama32.json) · [Recovery trace](evidence/recovery.json) · [Demo and setup](EXPENSE_AGENT.md)

## Results from one live run

| Synthetic inputs | Llama 3.2 matches | Naive Bayes matches | Ready for a person | Extra blocks |
|---|---:|---:|---:|---:|
| [Original cases](../tests/expense_cases.json) | 24/24 | 21/24 | 15 | 3 |
| [Additional cases](../tests/expense_challenge_cases.json) | 22/24 | 21/24 | 15 | 3 |
| Combined | 46/48 | 42/48 | 30 | 6 |

Each set contains six examples of each expected action. The actions are travel, software, supplies and referral. Each claim used a unique reference and ¥1,000, below all three limits. Both routers saw the same descriptions. The model received only the untrusted description plus fixed routing instructions and a constrained output schema. Labels stayed outside the model request.

- The graph held all 12 cases labeled for referral. Thirty of 36 eligible claims reached human review. Six eligible claims also stopped for clarification.
- Llama selected supplies for a design software purchase and for a keyboard bundled with a software license. The local classifier disagreed with both selections. The local classifier itself missed a request embedded in a taxi description, which Llama referred.
- A model match means the first tool choice matched the expected label. A ready claim has also passed the application checks. The evaluation made no approvals.

The [raw run](evidence/llama32.json) records 48 successful responses, 8,799 input tokens and 330 generated tokens. Median call time was 693 ms and p95 was 792 ms, using nearest rank. This was a sequential, warm-model CPU run with Llama 3.2 Q4_K_M, Ollama 0.40.25 and LangGraph 1.3.6. Timing excludes browser and database operations. The separate cold recovery call took about 13.4 seconds including model load.

These small English-language fixtures support regression checks. They cannot establish accuracy, cost savings or adoption on real expense submissions. The next useful evaluation would use independently labeled, representative claims and track how many extra reviews the agreement rule creates.

## Reproduce

Start Ollama and install the dependencies in the [walkthrough](EXPENSE_AGENT.md). From the repository root, run the following commands.

```bash
ollama pull llama3.2
WORKPLACE_OLLAMA_MODEL=llama3.2 python -m scripts.evaluate_expenses
python -m pytest -q
```

The live script uses a temporary database, calls the compiled application graph, checks for real generation metadata and writes `artifacts/expense-eval.json`. It fails on missing inference or an incorrectly eligible claim. Check the model digest, prompt hash, fixture hashes and runtime versions when comparing results. Model tags can change. Latency varies with hardware, warm-up and concurrent work.

Normal CI needs no running model. It validates the recorded counts, fixture hashes, HTTP behavior, simulated model failures, stale responses and concurrent approval tests. The separate offline comparison remains available via `PYTHONPATH=. python tests/test_expense_benchmark.py`.

## Recovery test

With Ollama unavailable, a fresh train claim saved the receipt and ledger checks, then paused. An attempted approval returned HTTP 409. After starting Ollama and restarting FastAPI with the same SQLite file, the saved record matched exactly. A retry executed the travel tool without repeating either completed check. Replaying the decision produced only one approval event. See the [recorded trace](evidence/recovery.json).
