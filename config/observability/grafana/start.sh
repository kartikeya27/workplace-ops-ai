#!/bin/sh
set -eu
if [ -z "${GF_SECURITY_ADMIN_PASSWORD:-}" ]; then
    echo "Set OPS_GRAFANA_PASSWORD before starting Grafana" >&2
    exit 1
fi
exec /run.sh
