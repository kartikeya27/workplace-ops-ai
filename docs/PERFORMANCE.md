# Local performance smoke test

Use Python and locally installed k6. The separate Compose project uses independent
volumes and credentials under ignored artifacts/performance. It publishes only
18221 (API) and 8288 (Keycloak) on loopback. Existing demo services are untouched.
The normal identity profile remains the default; the performance profile selects
fixed alternate loopback origin and issuer. Authorization code with PKCE, signed
identity, session cookies and CSRF remain enabled. No password grant is enabled.

Run from repository root:

    python -m scripts.performance config
    python -m scripts.performance start
    python -m scripts.performance status
    python -m scripts.performance smoke
    python -m scripts.performance verify
    python -m scripts.performance stop

Stop preserves volumes. Do not delete the accounts file while reusing the stack.
The smoke uses one virtual user, two synthetic claims, separate employee and
reviewer sessions, replay checks, cross-tenant denial and ERP polling. API latency
excludes login and sleep; workflow latency includes polling and approval.
The initial p95/p99 thresholds are provisional, not capacity claims. Summary
is written locally to artifacts/performance/smoke-summary.json. Never enable HTTP
debug logging because authentication traffic contains credentials. Verification
checks accumulated ERP rows, not a full ledger-to-ERP reconciliation.
No external notifications, cloud load generation or paid inference are used.
Monitoring overlays and higher concurrency are deferred until smoke passes.

Startup checks both published ports before starting services. A port check cannot
exclude a race or a Docker-specific reservation. When upgrading from the original
8021 configuration, recreate only the performance identity container to reimport
its realm (its development database is container-local, not a named volume).
