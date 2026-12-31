"""Run-scoped monitoring gates for the isolated progressive workload.

All Prometheus queries use localhost and read-only APIs; fail closed on missing data.
"""
from datetime import datetime, timezone
import json
import math
from urllib.parse import urlencode
from urllib.request import urlopen

PROMETHEUS = "http://127.0.0.1:9190/api/v1/query"
EXPECTED_TARGETS = {
    ("workplace-api", "api:8000"),
    ("workplace-ops", "ops-metrics:9108"),
    ("workplace-dependencies", "dependency-metrics:9108"),
    ("workplace-runtime", "worker:9109"),
    ("workplace-runtime", "worker-south:9109"),
    ("workplace-runtime", "erp-north:9109"),
    ("workplace-runtime", "erp-south:9109"),
}

def vector(expression):
    url = PROMETHEUS + "?" + urlencode({"query": expression})
    with urlopen(url, timeout=12) as response:
        doc = json.load(response)
    if doc.get("status") != "success" or doc.get("data", {}).get("resultType") != "vector":
        raise ValueError("Invalid Prometheus response")
    return doc["data"]["result"]

def scalar(rows, label, expected=1):
    if len(rows) != expected:
        raise ValueError(f"{label}: expected {expected} time series, got {len(rows)}")
    values = [float(row["value"][1]) for row in rows]
    if any(not math.isfinite(value) for value in values):
        raise ValueError(f"{label}: missing or invalid numeric result")
    return values

def metrics():
    targets = vector("up")
    actual = {(item["metric"].get("job"), item["metric"].get("instance")):
              float(item["value"][1]) for item in targets}
    if set(actual) != EXPECTED_TARGETS or any(x != 1 for x in actual.values()):
        raise ValueError("Not all seven isolated monitoring targets are UP")
    for metric in ("workplace_ledger_up", "workplace_postgres_up"):
        rows = vector(metric)
        tenants = {row["metric"].get("tenant") for row in rows}
        if len(rows) != 2 or tenants != {"north", "south"}:
            raise ValueError(metric + " must cover exactly North and South")
        if any(value != 1 for value in scalar(rows, metric, 2)):
            raise ValueError(metric + " is not healthy")
    for metric in ("workplace_redis_up", "workplace_resource_snapshot_up"):
        if scalar(vector(metric), metric)[0] != 1:
            raise ValueError(metric + " is not healthy")
    resource_rows = vector("workplace_resource_up")
    services = [r["metric"].get("service") for r in resource_rows]
    if len(services) != 15 or len(set(services)) != 15:
        raise ValueError("Resource snapshot must cover exactly 15 distinct containers")
    if any(x != 1 for x in scalar(resource_rows, "resources", len(resource_rows))):
        raise ValueError("One or more performance containers have unavailable metrics")
    age = scalar(vector("time() - workplace_resource_snapshot_timestamp_seconds"), "snapshot age")[0]
    if not 0 <= age <= 60:
        raise ValueError("Resource collector snapshot is stale")
    oom_rows = vector("workplace_resource_oom_kills_total")
    if not oom_rows:
        raise ValueError("Resource OOM metrics unavailable")
    oom = {r["metric"]["service"]: n for r,n in zip(oom_rows,scalar(oom_rows,"OOM",len(oom_rows)))}
    if len(oom) != len(oom_rows) or set(oom) != set(services):
        raise ValueError("OOM monitoring lacks full unique service coverage")
    alert_rows = vector('ALERTS{alertstate="firing"}')
    if any(float(r["value"][1]) > 0 for r in alert_rows):
        raise ValueError("Prometheus has firing alerts")
    return {"checked_at": datetime.now(timezone.utc).isoformat(),
            "monitoring_targets_up": len(actual), "resources_up": len(resource_rows),
            "snapshot_age_seconds": age, "oom_kills": oom,
            "firing_alerts": 0}

def validate(before, after):
    if set(before["oom_kills"]) != set(after["oom_kills"]):
        raise ValueError("Resource monitoring coverage changed")
    increased = {name: (before["oom_kills"][name], final)
                 for name, final in after["oom_kills"].items()
                 if final > before["oom_kills"][name]}
    if increased:
        raise ValueError("OOM kills increased: " + repr(increased))
    return {"before": before, "after": after, "new_oom_kills": 0,
            "monitoring_targets_up": 7, "firing_alerts": 0}
