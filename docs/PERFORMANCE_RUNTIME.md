# Runtime instrumentation
Optional performance monitoring overlay enables internal port 9109 on four
worker processes. No published ports or schema changes. Prometheus assigns
tenant labels from static targets. Recreate only the four performance workers
when no work is active; restart performance Prometheus and Grafana to load config.
Metrics reset on process restart. Worker delivery includes acquisition; skipped
deliveries are excluded from duration panels. ERP tick measures a processed
transaction including commit, not necessarily successful synchronization:
retry and manual review outcomes remain in existing durable audit metrics.
Lookup missing is a normal outcome. Queue panel is ledger queued state, not
Redis notification count. Queue wait and approval-to-sync timing are not yet
implemented. No latency series until operations occur. Stale snapshot alert
fires after the existing 60-second freshness window plus 30-second rule hold.
Run regression and live baseline reconciliation before merging.
