# Phase 3 — performance-only local monitoring

This optional overlay extends only the isolated performance Compose project:
`workplace-expense-performance`. Never run it using the identity demo project.
The start action targets four monitoring services with `--no-deps` and does not
recreate, stop or update any existing API, worker, ERP, PostgreSQL or Redis
containers. All volumes are project-scoped, and all three UI ports bind to loopback.

## Start

From the repository root with the virtual environment active:

    python -m pytest -q tests/test_performance_monitoring.py
    python -m scripts.performance_monitoring config

In zsh, set an interactive nonempty password without printing it:

    read -rs 'OPS_GRAFANA_PASSWORD?Local Grafana admin password: '
    export OPS_GRAFANA_PASSWORD
    echo

Then run:

    python -m scripts.performance_monitoring start
    python -m scripts.performance_monitoring status

Once Prometheus has completed its first scrape:

    python -m scripts.performance_monitoring verify

Local interfaces (not Internet-facing):
- Prometheus: http://127.0.0.1:9190
- Grafana: http://127.0.0.1:3100/d/workplace-performance
- Alertmanager: http://127.0.0.1:9193

Grafana login: admin and the locally exported `OPS_GRAFANA_PASSWORD`.
A pre-existing performance Grafana data volume may retain its previous password.
Do not share credentials or turn on HTTP traffic debug logging.

## Metric scope and limitations

This deliberately reuses the established aggregate-only exporter, six tested
Prometheus rules and local-only Alertmanager receiver. Metrics cover tenant
PostgreSQL availability, per-tenant expense job-state counts, ERP
pending/synchronized/manual-review counts, oldest pending age and audit totals.
The Grafana tenant selector is an operations filter, not an access-control
boundary. Grafana is authenticated but Prometheus and Alertmanager are loopback
UI services without separate authentication. The exporter uses the existing
database owner connections in read-only transaction mode, not dedicated SQL
read-only identities. These are local-only limitations, not production controls.

API duration histograms, request rates, container resource exporters, Redis
memory, PG connection pools, and worker attempt timings are **not implemented**
in this Phase 3 subset. The prior k6 CLI report has API p95/p99 but is not an
ongoing Prometheus measurement. Do not claim these are shown in Grafana.

Prometheus/Alertmanager/Grafana images may be downloaded by Docker. Pulling
them uses Internet bandwidth but no paid API or subscription. Docker Desktop
currently has about 7.75 GiB total memory allocated: monitor resource usage
and do not change Docker memory settings without approval. Alert delivery
stays in the local UI; no email, messaging, or external webhooks.

## Stop without data loss

    python -m scripts.performance_monitoring stop

Stops only the four monitoring services and preserves all project volumes.
