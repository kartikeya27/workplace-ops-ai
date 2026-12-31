# Phase 4A: progressive isolated load

Run exclusively in the existing `workplace-expense-performance` Docker Compose project. No paid API, network-facing port, real payment or deployment is introduced. Existing 583 ERP records are **not** deleted; subsequent synthetic records append to the isolated ERP dataset. Never run against the original demo project.

## Preconditions

- Review the local 5-VU baseline and the monitored 173-workflow run.
- Use the performance branch and Python venv.
- Verify `python -m pytest -q`, `python -m scripts.performance verify`, `python -m scripts.performance reconcile`, `python -m scripts.performance_monitoring verify`.
- Confirm the existing host collector `pgrep -fl scripts.performance_resources`; it is not self-supervised.
- The isolated API, Keycloak, both ledgers, Redis, ERP simulator and seven Prometheus scrape targets must remain running.

## Execute one safe step at a time

After local tests and CI pass, use `python -m scripts.performance_progressive --vus 10` **once**. Do **not** launch the next level until inspecting the run-specific manifest, gates and reconciliation JSON in `artifacts/performance`. Then 25 and finally 50 VUs, each five minutes, only after a fully passed predecessor. All commands run on the Mac, not GitHub CI.

The runner acquires a nonblocking local flock shared with managed smoke/baseline/start/stop commands, writes immutable run-specific summary/manifest/reconcile/gate paths and a mutable `progressive-latest.json`; it never starts/stops containers. Direct `k6 run` does **not** acquire the lock. Avoid parallel manual runs. SIGKILL/power loss can leave the latest manifest in `running`, requiring manual inspection before resumption; do not delete the record to bypass it.

## Acceptance and evidence

Each level requires k6 exit 0, at least 300 elapsed seconds, all iterations completed, 100% checks, unexpected HTTP errors below 1%, API p95 under 500 ms and p99 under 1000 ms, and four stage-count samples per complete workflow. Read-only reconciliation confirms exact North/South approved and synchronized ledger rows, matching tenant+claim+ERP references, unique receipt keys and both tenants present. Monitoring gates require seven target UP values, ledger/PG/Redis healthy, a current resource snapshot, no firing alerts and no increase in OOM kill counters between snapshots. The gates sample resource health before and after each level; they are not continuous peak-memory/CPU guarantees. Review the Grafana workload dashboard for queue, CPU, memory, DB, Redis and worker metrics, which are not yet enforceable as numeric budgets.

Run-specific vendor uses the existing `PERF-BASE-<runid>` namespace for compatibility with the existing read-only reconciler. This is synthetic and uses a unique run ID, so no baseline dataset is modified. Stage metrics are one `submitted`, `review`, `approved` and `synchronized` counter per completed workflow. A failed or interrupted iteration may already have persisted its submission; the runner does **not** silently approve or delete those records.

For a failed/interrupted run, preserve manifests and report the underlying issue. Never mark failures passed manually. Keep the feature PR in draft until local and GitHub CI verification is successful. All work is local and zero additional services cost.
