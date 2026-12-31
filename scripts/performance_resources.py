"""Sample only running containers in the isolated performance project."""
import argparse
import json
import os
import subprocess
import time
from pathlib import Path
from scripts.performance import ROOT

PROJECT = "workplace-expense-performance"
DEST = ROOT / "artifacts/performance/resources/metrics.prom"
SERVICES = frozenset(("api", "worker", "worker-south", "erp", "erp-north",
    "erp-south", "identity", "ledger", "ledger-south", "queue", "ops-metrics",
    "dependency-metrics", "prometheus", "grafana", "alertmanager"))
PROBE = """for f in cpu.stat cpu.max memory.current memory.max memory.events memory.stat; do
printf '%s\\n' "=== $f"
cat "/sys/fs/cgroup/$f" || exit 1
done"""

def render(service, raw):
    if service not in SERVICES:
        raise ValueError("Unknown service")
    sections = {}
    for part in raw.split("=== ")[1:]:
        name, value = part.split("\n", 1)
        sections[name] = value.strip()
    def pairs(name):
        return {k: int(v) for k, v in (line.split() for line in sections[name].splitlines())}
    cpu, events, mem = pairs("cpu.stat"), pairs("memory.events"), pairs("memory.stat")
    current = int(sections["memory.current"])
    quota, period = sections["cpu.max"].split()
    limit = sections["memory.max"]
    values = {
        "cpu_seconds_total": cpu["usage_usec"] / 1e6,
        "cpu_throttled_seconds_total": cpu["throttled_usec"] / 1e6,
        "cpu_throttled_periods_total": cpu["nr_throttled"],
        "memory_bytes": current,
        "memory_working_set_bytes": max(0, current - mem["inactive_file"]),
        "oom_events_total": events["oom"],
        "oom_kills_total": events["oom_kill"],
        "cpu_limit_configured": int(quota != "max"),
        "memory_limit_configured": int(limit != "max"),
    }
    if quota != "max":
        values["cpu_limit_cores"] = int(quota) / int(period)
    if limit != "max":
        values["memory_limit_bytes"] = int(limit)
    values["up"] = 1
    return [f'workplace_resource_{key}{{service="{service}"}} {value}' for key, value in values.items()]

def docker(*args):
    return subprocess.run(["docker", *args], capture_output=True, text=True,
                          check=True, timeout=8).stdout

def sample():
    from concurrent.futures import ThreadPoolExecutor
    started = time.monotonic()
    rows = docker("ps", "--filter", "label=com.docker.compose.project=" + PROJECT,
                  "--format", '{{.ID}} {{.Label "com.docker.compose.service"}}').splitlines()
    containers = {}
    for row in rows:
        cid, service = row.split()
        if service in SERVICES:
            if service in containers:
                raise ValueError("Multiple replicas unsupported")
            containers[service] = cid
    def collect(service):
        try:
            return render(service, docker("exec", containers[service], "sh", "-c", PROBE))
        except (KeyError, ValueError, subprocess.SubprocessError, OSError):
            return [f'workplace_resource_up{{service="{service}"}} 0']
    with ThreadPoolExecutor(max_workers=5) as pool:
        lines = [line for group in pool.map(collect, sorted(SERVICES)) for line in group]
    lines += [f"workplace_resource_snapshot_timestamp_seconds {time.time()}",
              f"workplace_resource_collection_seconds {time.monotonic()-started}"]
    DEST.parent.mkdir(parents=True, exist_ok=True)
    temp = DEST.with_suffix(".tmp")
    temp.write_text("\n".join(lines)+"\n")
    os.replace(temp, DEST)

def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--watch", action="store_true")
    args = parser.parse_args()
    while True:
        sample()
        print("Resource snapshot written", flush=True)
        if not args.watch:
            break
        time.sleep(15)

if __name__ == "__main__":
    main()
