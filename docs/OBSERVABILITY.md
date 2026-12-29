# Local operations dashboard

Start the identity stack and Prometheus first. Set OPS_GRAFANA_PASSWORD in your shell to a unique local password before starting Grafana:

```sh
docker compose -f compose.identity.yaml -f compose.observability.yaml up -d --no-deps grafana
```

Open `http://127.0.0.1:3000` and sign in as admin. The password initializes a new Grafana volume only; changing the environment does not reset an existing account. The WorkplaceOps folder contains the provisioned dashboard. The tenant selector is a display filter, not an authorization boundary. Only trusted local operators should have access to Grafana and Prometheus. Audit totals are historical gauges, not active incidents. Missing data is not zero. Stop Grafana with the same compose files and `stop grafana`; preserve volumes.

## Local alerts

Alertmanager is available at http://127.0.0.1:9093 and Prometheus rules at http://127.0.0.1:9090/alerts. The local-ui receiver intentionally has no external notification integration. Alerts are visible in the UI, not delivered by email. Failed-job alerts reflect existing failed records, not necessarily recent failures. Thresholds are demonstration defaults. Prometheus must be recreated to load the new rule mount; its volume is preserved. Grafana hardening disables automatic preinstallation and news feeds; previously installed plugins are retained. The shell password guard uses Compose dollar escaping. No external network isolation is claimed.
