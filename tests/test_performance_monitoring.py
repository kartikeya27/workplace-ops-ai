from pathlib import Path

from scripts import performance_monitoring as monitoring

ROOT = Path(__file__).resolve().parents[1]


def test_performance_only_compose_project():
    assert monitoring.COMPOSE[:4] == [
        "docker", "compose", "-p", "workplace-expense-performance"]
    assert monitoring.COMPOSE[-1] == "compose.performance-monitoring.yaml"
    assert monitoring.SERVICES == ("dependency-metrics", "ops-metrics", "prometheus", "grafana", "alertmanager")


def test_monitoring_overlay_scoped_volumes_and_ports():
    config = (ROOT / "compose.performance-monitoring.yaml").read_text()
    for port in ("9190:9090", "3100:3000", "9193:9093"):
        assert "127.0.0.1:" + port in config
    for name in ("perf_prometheus", "perf_grafana", "perf_alertmanager"):
        assert name in config
    assert "external: true" not in config
    assert 'restart: "no"' in config
    assert "--no-deps" in (ROOT / "scripts/performance_monitoring.py").read_text()


def test_monitoring_config_is_separate_and_tenant_scoped():
    config = (ROOT / "config/performance-monitoring/prometheus.yml").read_text()
    assert 'targets: ["ops-metrics:9108"]' in config
    dashboard = (ROOT / "config/performance-monitoring/grafana/dashboards/performance.json").read_text()
    assert '"uid": "workplace-performance"' in dashboard
    assert '"north,south"' in dashboard
    datasource = (ROOT / "config/performance-monitoring/grafana/datasources/prometheus.yaml").read_text()
    assert "http://prometheus:9090" in datasource
