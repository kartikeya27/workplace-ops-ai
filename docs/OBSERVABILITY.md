# Local operations dashboard

Start the identity stack and Prometheus first. Set OPS_GRAFANA_PASSWORD in your shell to a unique local password before starting Grafana:

```sh
docker compose -f compose.identity.yaml -f compose.observability.yaml up -d --no-deps grafana
```

Open `http://127.0.0.1:3000` and sign in as admin. The password initializes a new Grafana volume only; changing the environment does not reset an existing account. The WorkplaceOps folder contains the provisioned dashboard. The tenant selector is a display filter, not an authorization boundary. Only trusted local operators should have access to Grafana and Prometheus. Audit totals are historical gauges, not active incidents. Missing data is not zero. Stop Grafana with the same compose files and `stop grafana`; preserve volumes.
