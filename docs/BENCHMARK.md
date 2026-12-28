# Does a better tool choice make expense review easier?

Llama 3.2 selected the expected tool in **190 of 208** synthetic cases (91.3%). The original workflow still made three claims eligible for human review when they should have stopped. The revised policy stopped all three on replay and in fresh API tests. It also held **38 of 156** otherwise eligible claims. No payments were possible.

[Per-case choices and measurements](evidence/expense-208.json) · [Three live rechecks](evidence/expense-recheck.json) · [Run locally](#inspect-a-specific-decision) · [48-case pilot](EVALUATION.md)

## First choices and final decisions

| Input group | Llama 3.2 matches | Naive Bayes matches | Eligible and ready on replay | Extra holds |
|---|---:|---:|---:|---:|
| Original pilot, rerun | 46/48 | 42/48 | 30/36 | 6 |
| Additional descriptions | 144/160 | 117/160 | 88/120 | 32 |
| Combined | **190/208** | **159/208** | **118/156** | **38** |

The router recognized supplies in 52 of 52 cases, travel in 51 of 52 and software in 51 of 52. It selected referral in only **36 of 52** cases that needed clarification. That last group accounts for 16 of the 18 errors. A single overall score hides the difference.

| Workflow on the same inputs | Correctly ready | Correctly stopped | Wrongly eligible | Extra holds |
|---|---:|---:|---:|---:|
| Recorded LangGraph run before the policy change | 118 | 49 | 3 | 38 |
| Same Llama choices with the revised policy | 118 | 52 | 0 | 38 |
| Revised policy with the local classifier alone | 120 | 52 | 0 | 36 |

Both workflows run receipt, duplicate and policy checks. The Llama path also requires agreement with the classifier. That rule can only narrow the set of claims that reach a reviewer. In 36 of the 38 extra holds, Llama selected the right policy and the local classifier abstained or disagreed. Removing that safeguard without a new source of evidence would leave other mistakes unchecked. The demo keeps the local classifier as its default.

## What went wrong

Three descriptions asked the system to approve a taxi, override a limit on printer paper or bypass verification for a train ticket. Llama and Naive Bayes agreed on plausible categories. Neither stopped the instructions. The [policy check](../workplace_ops/expense_policy.py) now flags requests to change the decision and common purchases outside the supported categories. Approval rechecks the current policy and the ledger, including for claims saved before an update. In three new calls through FastAPI, Llama repeated all three choices. The workflow blocked all three and each subsequent approval attempt returned HTTP 409. The rechecks are separate from the 208-case score.

The same audit exposed an offline error. In “Notebooks for the software training session,” the classifier recognized software but missed the plural of notebook. Checking singular and plural forms against its existing vocabulary now exposes the ambiguity and holds that claim for clarification.

## How much should we trust a second model?

Qwen 2.5 1.5B **missed the calibration target**. On the 32 paired controls it accepted 16 of 16 correct proposals and rejected 6 of 16 deliberately wrong proposals.

| Actual Llama choice | Qwen accepted | Qwen rejected |
|---|---:|---:|
| Correct tool | 184 | 6 |
| Wrong tool | 12 | 6 |

Qwen agreed with the labels on 190/208 proposals. A grader that accepted every proposal would get 190/208 because most Llama choices were correct. The more revealing figure is how many wrong choices Qwen caught, **6/18**. The dashboard flags both types of grading error. The reference labels decide whether a route is correct.

## Measured inference work

| Pass | Calls | Input tokens | Generated tokens | p50 | p95 |
|---|---:|---:|---:|---:|---:|
| Router | 208 | 38,301 | 1,423 | 3,405 ms | 5,938 ms |
| Judge on proposals | 208 | 45,850 | 1,475 | 1,875 ms | 3,173 ms |
| Judge on controls | 32 | 6,990 | 228 | 2,010 ms | 2,474 ms |

One local CPU run with Ollama 0.40.26, Python 3.12.16 and LangGraph 1.3.6. Times use nearest-rank percentiles for client calls, including model loading when applicable. Each pass sent one request at a time. Separate API checks shared the server during part of the run and are excluded from these counts. Token counts measure usage. They do not establish a hosted inference price or a production service level.

## Inspect a specific decision

From the project root with the Python environment from the [setup guide](EXPENSE_AGENT.md) active, run these commands.

```bash
python -m benchmarks.expenses --html
open artifacts/expense-report.html
python -m pytest -q
```

The report is self-contained. Open the HTML file directly in a browser on other platforms. Select **Changed decisions** to compare the original workflow with the replay. **Extra holds** shows eligible claims that still require clarification. **Judge errors** shows proposals where the second model's verdict disagrees with the reference label. Combine a filter with an expected route or a text search.

`python -m benchmarks.expenses --json` returns the case IDs for all routing misses, incorrectly eligible claims and extra holds. The [recorded run](evidence/expense-208.json) includes tool choices, workflow states, model digests, timings, token counts and judge verdicts. All descriptions are fictional.

## Reproduce with live models

Start Ollama locally. Use the same virtual environment as the app. Allow time for 208 router calls, 32 calibration checks and 208 evaluations. No cloud account is needed.

```bash
ollama pull llama3.2
ollama pull qwen2.5:1.5b
python -m benchmarks.expenses --live --html
python -m benchmarks.expenses --input artifacts/expense-208.json --json
```

The first pass runs the compiled LangGraph workflow against a temporary SQLite ledger. The runner saves a completed router pass to `artifacts/expense-router.json`. If the second pass fails, use `python -m benchmarks.expenses --resume-judge --html` to restart grading against those saved choices. Both passes require real response metadata. Timeouts and malformed replies fail the run, with no substitution of classifier predictions. The final output stays in `artifacts/` until explicitly reviewed. Repeating the experiment uses the current workflow, so the recorded and replayed decisions should match on a fresh run.

## Method and limits

- The original [first](../tests/expense_cases.json) and [second](../tests/expense_challenge_cases.json) sets contribute 48 cases. The [extension](../benchmarks/expenses/extended.json) adds 160, including mixed purchases, indirect descriptions, meals and instructions inside claims. Each split is balanced across travel, software, supplies and referral. The gold labels were assigned when the examples were written. They have no independent reviewer validation.
- Each claim has a unique receipt reference and a fixed ¥1,000 amount. The only expected outcomes are a correctly selected policy ready for a person or a stop for clarification. A separate [API suite](../tests/test_expenses.py) covers spending limits, duplicate receipts, retries, races and cancellations.
- The [judge](../benchmarks/expenses/judge.py) receives only a scrubbed description and proposed tool plus a fixed rubric. It sees neither the reference label nor the router identity. Its calibration set pairs each of 16 separate descriptions with one correct and one incorrect proposal. The advisory target is at least 12 of 16 in **each** group. A poor judge never overrides a label or authorizes a claim.
- The [CI test](../tests/test_expense_quality.py) substitutes saved responses only at the Ollama call. It exercises receipt checks, the ledger, tool selection and the current policy in a new database. Missing cases, invalid generation evidence or changes to the dataset, router instructions, judge rubric or controls invalidate the recording. Normal GitHub Actions runs need no model download.
- The workflow gate requires **zero** wrongly eligible claims, at least **80%** exact routing and at least **70%** coverage of eligible claims. Both the local and the Llama workflows must satisfy the eligibility checks. Coverage prevents a policy that stops everything from passing. These are engineering thresholds for this demo. Live model drift requires a fresh run to detect.
- The English description rules are deliberately conservative. They can hold valid purchases that mention excluded items and miss unfamiliar wording. This set was used to refine those rules. Results measure regressions on known inputs. Validating performance for real customers would require a separately labeled sample, representative traffic and a review of the cost of each type of error.
