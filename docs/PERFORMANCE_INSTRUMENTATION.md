# Phase 3B — API instrumentation (first increment)

Only the performance profile installs the metrics middleware. The existing
identity demo does not expose this endpoint. The performance API is bound
to loopback; Prometheus scrapes its internal service address. The internal
hostname is restricted to metrics requests. Metrics contain method, route
template and HTTP status, never raw paths, query strings, bodies or identity.
Metrics are process-local and reset on restart; the current API has one
worker. Duration measures time until response headers, not streaming body
completion. Expected 404 isolation checks count as 4xx, not 5xx failures.

PromQL:
- Throughput: sum(rate(workplace_http_requests_total[5m]))
- Server errors: sum(rate(workplace_http_requests_total{status=~"5.."}[5m]))
- p95 seconds: histogram_quantile(0.95, sum by (le) (rate(workplace_http_request_duration_seconds_bucket[5m])))
- p99 seconds: histogram_quantile(0.99, sum by (le) (rate(workplace_http_request_duration_seconds_bucket[5m])))

Histogram quantiles are estimates, not identical to k6 client latency.
No tenant attribution is attempted for HTTP requests. CPU, memory, Redis,
PostgreSQL and worker/ERP duration instrumentation remain pending.
Local regression and live scrape verification are required before merge.
