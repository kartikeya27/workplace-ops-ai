import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def test_dashboard_queries_and_layout():
    dashboard = json.loads((ROOT / "config/observability/grafana/dashboards/workplace.json").read_text())
    panels = dashboard["panels"]
    assert len(panels) == 8
    assert len({p["id"] for p in panels}) == len(panels)
    for panel in panels:
        assert panel["datasource"]["uid"] == "workplace-prometheus"
        for target in panel["targets"]:
            assert target["expr"].startswith(("workplace_", "up{"))
            if target["expr"].startswith("workplace_"):
                assert 'tenant=~"$tenant"' in target["expr"]
    assert dashboard["templating"]["list"][0]["query"] == "north,south"
