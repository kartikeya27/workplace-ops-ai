import pytest
from workplace_ops.durable.runtime_metrics import observe, CALLS

def test_disabled(monkeypatch):
    monkeypatch.delenv("WORKPLACE_RUNTIME_METRICS", raising=False)
    assert observe("erp_tick")(lambda: True)() is True

def test_worker_result_and_exception(monkeypatch):
    monkeypatch.setenv("WORKPLACE_RUNTIME_METRICS", "1")
    counter = CALLS.labels("worker_delivery", "complete")
    before = counter._value.get()
    result = {"job": "complete"}
    assert observe("worker_delivery")(lambda: result)() is result
    assert counter._value.get() == before + 1
    def fail():
        raise RuntimeError("private")
    counter = CALLS.labels("erp_lookup", "error")
    before = counter._value.get()
    with pytest.raises(RuntimeError):
        observe("erp_lookup")(fail)()
    assert counter._value.get() == before + 1

def test_idle_not_counted(monkeypatch):
    monkeypatch.setenv("WORKPLACE_RUNTIME_METRICS", "1")
    counter = CALLS.labels("erp_tick", "idle")
    before = counter._value.get()
    assert observe("erp_tick")(lambda: False)() is False
    assert counter._value.get() == before
