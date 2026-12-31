# Local performance testing

The performance stack runs under the isolated Docker Compose project
`workplace-expense-performance`, on loopback-only API 18221 and Keycloak 8288.
Existing project containers, networks and volumes are not modified. Synthetic
authentication uses OIDC authorization code with PKCE and session/CSRF enforcement.
No cloud, paid model, external notification, or real financial transaction is used.

## Phase 1 — one-user smoke

    python -m scripts.performance config
    python -m scripts.performance start
    python -m scripts.performance status
    python -m scripts.performance smoke
    python -m scripts.performance verify

The smoke checks signed sessions, two tenants, replay, human approval, ERP syncing and
cross-tenant denials. The original `verify` action examines accumulated isolated ERP
records and is not sufficient to prove complete run-specific reconciliation.

## Phase 2 — five-user, 60-second authenticated baseline

    python -m scripts.performance baseline
    python -m scripts.performance reconcile

Each of five k6 virtual users logs in once through PKCE, with isolated employee
and reviewer cookie jars, then performs sequential complete workflows for 60
seconds. All users run concurrently. A newly generated 16-hex-character run ID
is attached to every claim in the run as the synthetic vendor label. A 90-second
grace period allows in-flight workflows to complete; total execution can exceed
60 seconds. Each test run writes an ignored local manifest, k6 summary and a
read-only reconciliation result beneath `artifacts/performance/`. Never post credentials
or enable HTTP debug logging.

The runner compares the exact count of completed k6 workflows to:
- both PostgreSQL ledgers' approved, complete jobs and synchronized outbox records;
- ERP SQLite records with the same run-specific vendor label;
- matching tenant, claim ID and ERP reference in each store;
- unique receipt identifiers and nonzero coverage of each tenant.

All checks must pass: k6 functional checks 100%, at least five completed workflows,
expense API p95 below 500 ms, p99 below 1000 ms, HTTP failures below 1%,
and zero unmatched/duplicate ERP records. These are local provisional thresholds.
A failed run is retained for diagnosis, not marked successful. Historical isolated
ERP records do not count toward a new baseline.

A 60-second five-VU test does not establish production capacity, a 60-minute
soak result, or immunity to intermittent container networking faults.
The run uses local deterministic inference rather than Ollama.

## Operating safely

    python -m scripts.performance stop

Stop preserves all project data and does not touch other Docker Compose projects.
Do not delete the generated accounts file while the isolated Keycloak is in use.
Startup checks local port availability, subject to bind races/Docker reservations.
To change a previously imported realm, recreate only the performance identity
container. Monitoring overlays and higher-concurrency stages will be introduced
separately; do not enable them against unrelated stacks.

### Interrupted baseline runs

The runner records elapsed benchmark seconds, finish time and terminal state. Keyboard interrupts and the 180-second subprocess timeout mark the run interrupted; launch failures mark it failed. A successful exit shorter than 60 seconds is rejected. Reconciliation cannot certify a running or interrupted manifest. Existing claims are retained. Abrupt process termination (such as SIGKILL or host power loss) can still leave a running manifest; treat it as uncertified. Historical successful manifests remain compatible. No database cleanup is performed.
