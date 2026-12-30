import json
from pathlib import Path

import pytest
from performance.reconcile import evaluate

ROOT = Path(__file__).resolve().parents[1]
RUN = "abcdef1234567890"


def good():
    ledgers = [
        ["north", "claim-n", "approved", "complete", "synchronized", "ERP-A"],
        ["south", "claim-s", "approved", "complete", "synchronized", "ERP-B"],
    ]
    erp = [["north", "claim-n", "ERP-A", "receipt-n"],
           ["south", "claim-s", "ERP-B", "receipt-s"]]
    return ledgers, erp


def test_reconciliation_rejects_missing_duplicate_or_mismatched_records():
    ledgers, erp = good()
    # Minimum five are required, so expand with unique matching records.
    for i in range(3):
        tenant = "north" if i % 2 == 0 else "south"
        ledgers.append([tenant, f"claim-{i}", "approved", "complete", "synchronized", f"ERP-{i}"])
        erp.append([tenant, f"claim-{i}", f"ERP-{i}", f"receipt-{i}"])
    assert evaluate(RUN, ledgers, erp, 5)["result"] == "PASS"
    with pytest.raises(ValueError):
        evaluate(RUN, ledgers, erp[:-1], 5)
    with pytest.raises(ValueError):
        evaluate(RUN, ledgers, erp + [erp[0]], 5)
    with pytest.raises(ValueError):
        evaluate(RUN, ledgers, [*erp[:-1], ["north", "claim-2", "ERP-WRONG", "receipt-2"]], 5)
    with pytest.raises(ValueError):
        evaluate(RUN, [[*ledgers[0][:2], "review", *ledgers[0][3:]], *ledgers[1:]], erp, 5)
    with pytest.raises(ValueError):
        evaluate(RUN, ledgers, erp, 6)


def test_baseline_uses_five_users_and_60_seconds_with_run_id():
    content = (ROOT / "performance/k6/baseline.js").read_text()
    assert "constant-vus" in content and "vus: 5" in content and "duration: '60s'" in content
    assert "PERF_RUN_ID" in content and "expense_workflows_completed" in content
    assert "cross tenant denied" in content and "cross tenant ERP denied" in content
    assert "http.expectedStatuses(expected)" in content


def test_run_specific_reconciler_never_writes_to_stores():
    from performance import reconcile
    assert "default_transaction_read_only=on" in reconcile.LEDGER_SCRIPT
    assert "mode=ro" in reconcile.ERP_SCRIPT
    assert "WHERE j.vendor = %s" in reconcile.LEDGER_QUERY
    assert "PASS" == evaluate(RUN, *extended(), 5)["result"]


def extended():
    ledgers, erp = good()
    for i in range(3):
        tenant = ("north", "south")[i % 2]
        ledgers.append([tenant, str(i), "approved", "complete", "synchronized", "ERP-" + str(i)])
        erp.append([tenant, str(i), "ERP-" + str(i), "receipt-" + str(i)])
    return ledgers, erp


@pytest.mark.parametrize("nested", [False, True])
def test_summary_counter_formats(nested):
    from scripts.performance import completed_count
    def metric(n):
        return {"values": {"count": n}} if nested else {"count": n}
    metrics = {"expense_workflows_completed": metric(178), "iterations": metric(178)}
    assert completed_count(metrics) == 178
    metrics["iterations"] = metric(179)
    with pytest.raises(ValueError):
        completed_count(metrics)
    metrics["iterations"] = metric(178)
    metrics["expense_workflows_completed"] = metric(178.5)
    with pytest.raises(ValueError):
        completed_count(metrics)


def test_reconciliation_uses_canonical_vendor(monkeypatch):
    from performance import reconcile
    from types import SimpleNamespace
    ledgers, erp = extended()
    def fake_run(args, **kwargs):
        assert args[-1] == "PERF-BASE-ABCDEF1234567890"
        assert kwargs["check"] is True
        return SimpleNamespace(stdout=json.dumps(ledgers if "api" in args else erp))
    monkeypatch.setattr(reconcile.subprocess, "run", fake_run)
    result = reconcile.reconcile(RUN, 5, ["docker", "compose"], ROOT, {})
    assert result["vendor"] == "PERF-BASE-ABCDEF1234567890"
    assert result["result"] == "PASS"
