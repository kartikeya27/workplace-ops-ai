# Phase 3C — dependency and coverage increment

Performance-only exporter reads aggregate PostgreSQL statistics and Redis INFO.
No Docker socket, host mounts, new published ports or external services.
PostgreSQL connections include monitoring sessions; probe latency includes connection
setup, not application query latency. Redis metrics are shared across both tenants.
Database owner credentials remain a local-demo limitation. Missing dependency data
is not replaced with zero. Coverage is observed samples divided by 240 expected
samples per hour at 15-second intervals; startup and sleep reduce coverage.
CPU/memory per container, queue depth and worker/ERP timing remain subsequent
increments. Live verification and CI are required before merge.
