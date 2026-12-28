# Does a better tool choice make expense review easier?

Llama 3.2 proposed the expected tool on **190 of 208** synthetic claims. Expanding the local classifier’s vocabulary reduced extra holds from **38 to 11** when replaying those same choices. All **52** claims that needed clarification still stopped. On these examples, the updated offline classifier sent two more valid claims to a reviewer than the combined workflow. Every approval remains a human decision.

[Per-case choices and measurements](evidence/expense-208.json) · [Three live rechecks](evidence/expense-recheck.json) · [Run locally](#inspect-a-specific-decision) · [48-case pilot](EVALUATION.md)

## First choices and final decisions

| Input group | Llama 3.2 matches | Original Naive Bayes matches | Eligible and ready on replay | Extra holds |
|---|---:|---:|---:|---:|
| Original pilot, rerun | 46/48 | 42/48 | 35/36 | 1 |
| Additional descriptions | 144/160 | 117/160 | 110/120 | 10 |
| Combined | **190/208** | **159/208** | **145/156** | **11** |

The router recognized supplies in 52 of 52 cases, travel in 51 of 52 and software in 51 of 52. It selected referral in only **36 of 52** cases that needed clarification. That last group accounts for 16 of the 18 errors. A single overall score hides the difference.

| Workflow on the same inputs | Correctly ready | Correctly stopped | Wrongly eligible | Extra holds |
|---|---:|---:|---:|---:|
| Recorded LangGraph run before the policy change | 118 | 49 | 3 | 38 |
| Guarded replay before the vocabulary change | 118 | 52 | 0 | 38 |
| Expanded vocabulary and the same Llama choices | **145** | **52** | **0** | **11** |
| Expanded vocabulary with the offline classifier alone | 147 | 52 | 0 | 9 |

### Why the number of holds changed

In 36 of the previous 38 extra holds, Llama chose the correct category but the local classifier disagreed or abstained. For example, the classifier now recognizes “ferry” as transport and “binder clips” as stationery. It retains conflicting categories in a mixed purchase and still requires agreement before calling a spending tool. The [vocabulary mapping](../workplace_ops/expense_policy.py) changed after reviewing the errors. The 208 examples measure regressions on known inputs. The first two accuracy columns report the original recorded proposals.

### A separate live check through the workers

With the expanded vocabulary in place, two local workers processed [24 more synthetic claims](../benchmarks/expenses/extra_checks.json) using Ollama and the MCP policy server. [Saved evidence](evidence/worker-checks.json) includes each route, model call and applicable tool result. Llama matched **20/24** labels. The full workflow stopped all **10/10** claims requiring clarification, sent **13/14** eligible claims to a reviewer and held one valid antivirus purchase. No claim was incorrectly marked ready. The descriptions were written for this project and have no external validation. These counts stay separate from the 208-case replay.

After distinguishing software coverage from hardware purchases, a second live run on macOS sent all 14 eligible claims to review and stopped all 10 referrals. The model still matched 20 of 24 labels. The original recording above preserves the earlier hold on case 14.

Run `python -m scripts.check_routing --verify-saved` to check an existing `artifacts/worker-checks.json` offline. The check compares each saved result to its label, replays the selected policy and checks the model and MCP evidence. A wrong decision or an extra hold fails the check. Raw model matches are reported separately. This command leaves the file and the ledger unchanged.

To collect a new run, start [live workers](BACKGROUND_REVIEWS.md#use-ollama-on-docker-desktop-for-mac), then run `python -m scripts.check_routing`. This adds 24 records to the local ledger and replaces `artifacts/worker-checks.json`. It never submits an approval.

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
