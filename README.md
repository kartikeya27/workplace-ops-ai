# WorkplaceOps AI

**Languages represented in this repository:**
![Python](https://img.shields.io/badge/Python-3776AB?logo=python&logoColor=white) ![JavaScript](https://img.shields.io/badge/JavaScript-F7DF1E?logo=javascript&logoColor=white) ![HTML](https://img.shields.io/badge/HTML-E34F26?logo=html5&logoColor=white) ![CSS](https://img.shields.io/badge/CSS-1572B6?logo=css3&logoColor=white)

WorkplaceOps AI runs expense reviews and IT support workflows on a local FastAPI server. A reviewer can inspect each decision, pause a claim and recover its saved checks after a restart.

**Python · FastAPI · LangGraph · Ollama · MCP · PostgreSQL · Redis · OpenTelemetry · Docker**

## Signed-in expense reviews

[Run the Keycloak demo](docs/EXPENSE_IDENTITY.md) on port 8011. North and South each have a PostgreSQL ledger and worker queue. Try submitting the same receipt twice in North, then once in South. North stops the duplicate before calling the model. South can review its copy independently. Employees see their own claims, a different reviewer makes the decision and administrators can read their organization’s audit history.

[Scan a sample receipt](docs/EXPENSE_IDENTITY.md#scan-a-receipt) to compare the vendor, amount, purchase date and receipt number. Local Tesseract OCR reads the image. The worker stops on a mismatch or unreadable field before calling the model. A match still requires a human decision.

[Correct a mismatch](docs/EXPENSE_IDENTITY.md#correct-a-mismatch) from your history. Confirm the printed values to open your existing matching claim or start a fresh review. The original claim keeps its evidence and an audit link to the correction.

## Who can approve a ¥6,800 train fare?

A worker checks the receipt reference and searches for a duplicate. Llama 3.2 proposes the travel policy. If the local classifier agrees, the worker calls a read-only MCP tool to check the amount. Only a person can approve the claim. The review page links the decision to its saved evidence and a Jaeger trace.

[Watch the one-minute walkthrough](docs/media/worker-review.mp4?raw=true) · [Run the worker demo](docs/BACKGROUND_REVIEWS.md) · [Explore the evaluation](docs/BENCHMARK.md)

[![Watch the train fare, software limit and missing receipt checks](docs/media/worker-review.webp)](docs/media/worker-review.mp4?raw=true)

The recording follows three fictional purchases through two workers. The train fare reaches a reviewer. A ¥13,000 subscription exceeds the software limit by ¥1,000. A missing receipt stops the third claim before inference. The dashboard shows two model calls. All data stays in the local demo. No payments, device changes or external messages are possible.

### Run the recorded workflow

On a Mac with Docker Desktop, Ollama, `llama3.2` and the [Python environment](#step-by-step-setup-macos-linux) ready, run the following from the project directory.

```bash
python -m scripts.live_workers start --trace
open http://127.0.0.1:8010/expenses
```

Under **Recent reviews**, open the fare and choose **Open trace**. Expand `mcp.call` in Jaeger to inspect `check_travel`. The [worker guide](docs/BACKGROUND_REVIEWS.md) covers the offline alternative, retries, cancellation and shutdown. The [outage drill](docs/evidence/worker-ollama.json) shows a worker resuming after Ollama restarts.

### What changed after measuring the errors?

On 208 synthetic descriptions, Llama selected the expected route 190 times. After reviewing unnecessary holds, I expanded the local classifier’s vocabulary and replayed the same model choices. Extra holds fell from **38 to 11**. All **52** claims requiring clarification still stopped. The offline classifier alone held **9** valid claims, so it remains the default. The [evaluation](docs/BENCHMARK.md) also covers a separate [24-claim live check](docs/evidence/worker-checks.json) and a second model that missed 10 of 16 deliberately incorrect proposals.

Run `python -m benchmarks.expenses --html` and open `artifacts/expense-report.html` to inspect individual decisions without a model download. **Extra holds** filters the remaining misses.

The [original SQLite walkthrough](docs/EXPENSE_AGENT.md) runs on port 8000 with a separate history. [Watch a duplicate receipt stop before a second model call](docs/media/expense-review.mp4?raw=true).

## Available workflows

| Workflow | What works locally | Real-world boundary |
|---|---|---|
| Expense review | JPY claims, offline or live policy selection, saved evidence, latency and token tracking | Synthetic data, separate signed-in and simulated modes, no payments |
| Ticket triage | Read a fictional helpdesk ticket; classify by rules; attach fictional endpoint evidence; select an on-duty engineer; create an idempotent approval proposal; write a local simulated assignment after review | No ServiceNow/Jira integration or real ticket writes |
| AI handoff | Produce a traceable engineer handoff using rules + curated KB; optionally use locally hosted Ollama to draft from these facts | No LLM decision-making, privilege escalation, or automatic execution |
| Compliance evidence | Normalize Mac/Windows records; map illustrative controls; export JSON snapshot + SHA-256 manifest; detect tampering | No real MDM API calls, immutability, attestation, or certified compliance |
| Patching communications | Target only devices with overdue patches and preview the message | No email delivery or device change |
| Calendar cutover | Find Teams meetings still needing attention; flag recurring and external-attendee risks; draft owner-approved recreations | No real calendars accessed or automatic Teams→Zoom conversion |
| Engineering practices | OpenAPI docs, audit events, isolated tests, Docker configuration, CI checks | No production authentication, alerting or deployment |

## Architecture

```mermaid
flowchart TD
  A[Browser Dashboard] --> B[FastAPI REST API]
  B --> C[Workflow Orchestrator]
  C --> D[Local Ticket / On-duty Rota]
  C --> E[Mock Jamf / Intune Device Data]
  C --> F[Curated Knowledge Rules]
  C --> G[Optional Local Ollama]
  C --> H[Approval Gate]
  H --> I[Local-only Ticket Assignment]
  C --> J[Evidence Packager + SHA-256]
  C --> K[Migration / Patch Dry-runs]
  I --> L[(SQLite Audit Events)]
  J --> M[Local Evidence Files]
```

The rules and device facts are the source of truth. A model can draft ticket explanations or select read-only expense checks. Only the reviewer API can approve an expense. See [`docs/ARCHITECTURE.md`](docs/ARCHITECTURE.md).

## Step-by-step setup (macOS, Linux)

**Prerequisites:** Python 3.11 or 3.12, Git. A browser. Docker and Ollama are optional. No cloud account, database installation, Node.js, secrets, or paid API is required for the base demo.

1. Clone the project or open an existing checkout of the expense branch.

   ```bash
   git clone https://github.com/kartikeya27/workplace-ops-ai.git
   cd workplace-ops-ai
   ```

2. Confirm Python and Git:

   ```bash
   python3 --version
   git --version
   ```

   If Python is not installed on a Mac, install the current compatible Python 3 release from [python.org](https://www.python.org/downloads/) and reopen Terminal.

3. Create and activate a virtual environment:

   ```bash
   python3 -m venv .venv
   source .venv/bin/activate
   ```

   Your prompt should now begin with `(.venv)`.

4. Install the application and testing dependencies:

   ```bash
   python -m pip install --upgrade pip
   python -m pip install -r requirements-dev.txt
   ```

5. Run the automated tests before starting the application:

   ```bash
   python -m pytest -q
   ```

   All tests should pass. The current checked-in suite covers rules, approval idempotence, evidence tamper detection, patch targeting, and migration dry-runs.

6. Start the application:

   ```bash
   python -m workplace_ops
   ```

   Keep this Terminal open. Expected: `Uvicorn running on http://127.0.0.1:8000`.

7. Visit these addresses in a browser:

   - **Expense review:** http://127.0.0.1:8000/expenses
   - **Dashboard:** http://127.0.0.1:8000
   - **Interactive API documentation:** http://127.0.0.1:8000/docs
   - **Service health:** http://127.0.0.1:8000/api/health

8. In the dashboard, run the workflows in this order:

   - Choose **T-1001** and **Analyze selected ticket**. See the Jamf source, noncompliant state, relevant knowledge article, on-duty owner, and proposed assignment.
   - Enter `Demo Reviewer` and select **Approve simulated assignment**. Check the audit event and updated ticket counts.
   - Select **Generate evidence package**, then **Verify latest package**. Check the generated files under `artifacts/evidence/<run-id>/`.
   - Select **Preview notification plan**. See only overdue devices in the draft notification list.
   - Select **Build safe migration plan**. See flagged recurring or externally attended meetings requiring organizer approval.
   - Optionally choose **Draft AI handoff** for the currently selected ticket. Without Ollama, this is an explicitly labelled deterministic draft.

9. From a **second Terminal** in the same project folder, you can run an end-to-end API walkthrough:

   ```bash
   bash scripts/demo.sh
   ```

10. Stop the server with **Control+C**. To reset the fictional data before another interview:

    ```bash
    bash scripts/reset_local.sh --yes
    python -m workplace_ops
    ```

### Local generation through Ollama

For live expense routing and ticket handoffs, install and start [Ollama](https://ollama.com/download), then download the model.

```bash
ollama --version
ollama pull llama3.2
```

Make sure the Ollama service is running (launch the macOS app; in a terminal-only installation, run `ollama serve` if it is not already active). In the Terminal that will run the Python app:

```bash
source .venv/bin/activate
export WORKPLACE_AI_MODE=ollama
export WORKPLACE_OLLAMA_MODEL=llama3.2
python -m workplace_ops
```

Open [Expense review](http://127.0.0.1:8000/expenses) and run a new claim with a unique receipt reference to see model timing and token usage. For support tickets, choose **Draft AI handoff** on the main dashboard. The response will be labelled `ollama-local` and list the tool trace. The output is **advisory**; an engineer must review it. Running the model requires local download time, storage, and enough memory, so do not rely on it for a time-constrained demo. The endpoint sends only bounded demo data to `127.0.0.1:11434`.

To disable the model and return to the reliable offline mode:

```bash
unset WORKPLACE_AI_MODE
python -m workplace_ops
```

## Optional: Docker version

With Docker Desktop installed and running:

```bash
docker compose up --build
```

Open http://127.0.0.1:8000. Local artifacts are persisted to `./artifacts/`. When finished:

```bash
docker compose down
```

Docker uses the same deterministic demo. For optional local Ollama, prefer the Python/native setup above; Docker-to-host model networking has not been configured here.

## Repository layout

```text
workplace-ops-ai/
├── .github/workflows/ci.yml       # GitHub Actions tests on Python 3.11 + 3.12
├── workplace_ops/
│   ├── app.py                     # API endpoints, docs, web hosting
│   ├── ai.py                      # optional loopback Ollama only
│   ├── db.py                      # SQLite schema and seed initialization
│   ├── fixtures.py                # all-fictional sample data
│   ├── service.py                 # business workflows and audit events
│   └── triage.py                  # explainable routing + curated KB
├── web/
│   ├── index.html                 # dashboard
│   ├── styles.css                 # styles
│   └── app.js                     # browser interactions
├── tests/                         # automated integration + domain tests
├── scripts/demo.sh                # curl walkthrough
├── scripts/reset_local.sh         # clear demo state explicitly
├── docs/                          # design decisions, demo plan, real-API roadmap
├── Dockerfile
├── docker-compose.yml
├── requirements.txt
├── requirements-dev.txt
├── LICENSE
└── README.md
```

## API examples

Start the server, then from a separate Terminal:

```bash
# Read-only health
curl -s http://127.0.0.1:8000/api/health

# Safe ticket analysis; creates a pending LOCAL proposal
curl -s -X POST http://127.0.0.1:8000/api/tickets/T-1001/triage

# Preview patches; does not send messages
curl -s http://127.0.0.1:8000/api/patches/plan

# Preview a Teams-to-Zoom transition; no calendar edits
curl -s http://127.0.0.1:8000/api/meetings/plan

# Generate an integrity-checkable fictional evidence package
curl -s -X POST http://127.0.0.1:8000/api/evidence/runs
```

Use the Swagger interface at `/docs` to discover the other routes and perform manual requests. The approval API intentionally accepts a **demo label, not a secure identity**; do not deploy this application to a public host.

## End-to-end simulated laptop onboarding (Workflow 06)

The dashboard includes a fully local, stateful Mac/Windows employee onboarding lifecycle: **device readiness → simulated identity/MFA → role-based application plan → simulated installation → explicit time-limited privilege review**. Noncompliant devices are blocked before identity operations; standard roles never request elevation. Every stage is auditable in local SQLite and conflicting retries are rejected.

Run `python -m pytest -q`, start with `python -m workplace_ops`, then visit `http://127.0.0.1:8000`. See [docs/ONBOARDING.md](docs/ONBOARDING.md) for the complete walkthrough and curl examples.

**Scope:** No real MDM enrollment, IdP creation, application installation or privilege granting occurs. This is a fictional local portfolio demo, not production IAM/MDM/EPM automation.
