"""Control observability services only in the isolated performance Compose project."""
import argparse
import json
import os
from pathlib import Path
import socket
import subprocess
from urllib.request import urlopen

from scripts import performance

COMPOSE = [*performance.COMPOSE, "-f", "compose.performance-monitoring.yaml"]
SERVICES = ("dependency-metrics", "ops-metrics", "prometheus", "grafana", "alertmanager")
PORTS = (9190, 3100, 9193)


def environment():
    data = performance.environment()
    return data


def compose(*args):
    subprocess.run([*COMPOSE, *args], cwd=performance.ROOT, env=environment(), check=True)


def preflight():
    active = subprocess.run(["docker", "ps", "--filter",
        "label=com.docker.compose.project=workplace-expense-performance",
        "--format", "{{.Ports}}"], capture_output=True, text=True, check=True).stdout
    for port in PORTS:
        if f"127.0.0.1:{port}->" in active:
            continue
        with socket.socket() as sock:
            try:
                sock.bind(("127.0.0.1", port))
            except OSError as exc:
                raise SystemExit(f"Monitoring port {port} unavailable. No services started.") from exc


def verify():
    for url in ("http://127.0.0.1:9190/-/ready",
                "http://127.0.0.1:9193/-/ready",
                "http://127.0.0.1:3100/api/health"):
        with urlopen(url, timeout=10) as response:
            if response.status != 200:
                raise SystemExit("Monitoring health check failed")
    with urlopen("http://127.0.0.1:9190/api/v1/query?query=workplace_ledger_up", timeout=10) as response:
        data = json.load(response)
    matches = {tuple((x["metric"]["tenant"], x["value"][1])) for x in data["data"]["result"]}
    if matches != {("north", "1"), ("south", "1")}:
        raise SystemExit("Unexpected tenant database metrics: " + repr(matches))
    print("PASS: performance Prometheus, Grafana, Alertmanager; North/South ledgers UP")


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("action", choices=["config", "start", "status", "verify", "stop"])
    action = cli.parse_args().action
    if action == "config":
        compose("config", "-q")
    elif action == "start":
        if not environment().get("OPS_GRAFANA_PASSWORD"):
            raise SystemExit("Export a nonempty OPS_GRAFANA_PASSWORD before monitoring startup.")
        preflight()
        compose("up", "-d", "--no-deps", "--build", *SERVICES)
    elif action == "status":
        compose("ps", *SERVICES)
    elif action == "verify":
        verify()
    else:
        compose("stop", *SERVICES)


if __name__ == "__main__":
    main()
