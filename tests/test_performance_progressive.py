"""Pure, local-only tests: no benchmark, network, Docker or file mutation outside tmp_path."""
import json
from pathlib import Path
import pytest

from scripts import performance_progressive as runner
from scripts import performance_progressive_gates as gates

def test_predecessor_gate(tmp_path):
    latest = tmp_path / "progressive-latest.json"
    runner.check_predecessor(10, latest)
    with pytest.raises(ValueError, match="Previous"):
        runner.check_predecessor(25, latest)
    latest.write_text(json.dumps({"state": "passed", "vus": 10, "acceptance": "PASS"}))
    runner.check_predecessor(25, latest)
    with pytest.raises(ValueError, match="Level 25"):
        runner.check_predecessor(50, latest)
    latest.write_text(json.dumps({"state": "interrupted", "vus": 25, "acceptance": "FAIL"}))
    with pytest.raises(ValueError, match="Level 25"):
        runner.check_predecessor(50, latest)

def summary(n=20):
    return {"iterations":{"count":n}, "expense_workflows_completed":{"count":n},
            "expense_workflow_stages":{"count":n*4}, "checks":{"rate":1.0},
            "http_req_failed":{"rate":0.0}, "expense_api_ms":{"p(95)":50,"p(99)":100}}

def test_summary_success_and_fail_closed():
    assert runner.validate_summary(summary(), 10)["completed"] == 20
    for key, field, bad in [
        ("checks","rate",0.99), ("http_req_failed","rate",0.01),
        ("expense_api_ms","p(95)",500), ("expense_api_ms","p(99)",1000),
        ("expense_workflow_stages","count",79),("iterations","count",21)]:
        data = summary()
        data[key][field] = bad
        with pytest.raises(ValueError):
            runner.validate_summary(data, 10)
    with pytest.raises(KeyError):
        runner.validate_summary({"checks":{"rate":1}}, 10)

def test_oom_and_resource_coverage_gate():
    before={"oom_kills":{"api":0,"worker":2},"monitoring_targets_up":7}
    after={"oom_kills":{"api":0,"worker":2},"monitoring_targets_up":7}
    assert gates.validate(before, after)["new_oom_kills"] == 0
    with pytest.raises(ValueError, match="OOM"):
        gates.validate(before, {"oom_kills":{"api":1,"worker":2}})
    with pytest.raises(ValueError, match="coverage"):
        gates.validate(before, {"oom_kills":{"api":0}})

def test_prometheus_series_gate(monkeypatch):
    def mock(expr):
        if expr == "up":
            return [{"metric":{"job":job,"instance":instance},"value":[1,"1"]}
                    for job,instance in gates.EXPECTED_TARGETS]
        if expr == "time() - workplace_resource_snapshot_timestamp_seconds":
            return [{"metric":{},"value":[1,"3.5"]}]
        if expr == "workplace_resource_up":
            return [{"metric":{"service":name},"value":[1,"1"]}
                    for name in sorted(__import__("scripts.performance_resources",fromlist=["SERVICES"]).SERVICES)]
        if expr == "workplace_resource_oom_kills_total":
            return [{"metric":{"service":name},"value":[1,"0"]}
                    for name in sorted(__import__("scripts.performance_resources",fromlist=["SERVICES"]).SERVICES)]
        if expr == 'ALERTS{alertstate="firing"}':
            return []
        if expr in ("workplace_ledger_up","workplace_postgres_up"):
            return [{"metric":{"tenant":tenant},"value":[1,"1"]} for tenant in ("north","south")]
        return [{"metric":{},"value":[1,"1"]}]
    monkeypatch.setattr(gates, "vector", mock)
    assert gates.metrics()["monitoring_targets_up"] == 7
    def broken(expr):
        rows=mock(expr)
        return rows[:-1] if expr=="up" else rows
    monkeypatch.setattr(gates,"vector",broken)
    with pytest.raises(ValueError,match="seven"):
        gates.metrics()


def test_legacy_rate_values_and_p99_bound():
    data = summary()
    data["checks"] = {"value": 1.0}
    data["http_req_failed"] = {"value": 0.0}
    data["expense_api_ms"] = {"p(95)": 28.77, "max": 190.68}
    report = runner.validate_summary(data, 10)
    assert report["api_p99_ms"] is None
    assert report["api_p99_upper_bound_ms"] == 190.68
    data["expense_api_ms"]["max"] = 1000
    with pytest.raises(ValueError):
        runner.validate_summary(data, 10)
