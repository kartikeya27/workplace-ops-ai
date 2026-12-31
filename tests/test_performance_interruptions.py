import json
import subprocess

import pytest

from scripts import performance


@pytest.mark.parametrize("error", [KeyboardInterrupt(), subprocess.TimeoutExpired("k6", 180), FileNotFoundError("k6")])
def test_baseline_finalizes_failure(tmp_path, monkeypatch, error):
    def fail(*args, **kwargs):
        raise error
    monkeypatch.setattr(performance.subprocess, "run", fail)
    manifest = {"run_id": "0123456789abcdef", "state": "running"}
    path = tmp_path / "manifest.json"
    with pytest.raises(SystemExit):
        performance.execute_baseline(["k6"], tmp_path / "summary.json", path, manifest)
    saved = json.loads(path.read_text())
    assert saved["state"] == ("failed" if isinstance(error, OSError) else "interrupted")
    assert saved["benchmark_seconds"] >= 0
    assert saved["finished"]
    assert "k6_exit_code" not in saved


def test_short_success_is_not_certified(tmp_path, monkeypatch):
    monkeypatch.setattr(performance.subprocess, "run", lambda *a, **k: subprocess.CompletedProcess(a, 0))
    monkeypatch.setattr(performance.time, "monotonic", lambda: 10)
    path = tmp_path / "manifest.json"
    with pytest.raises(SystemExit, match="before the configured"):
        performance.execute_baseline(["k6"], tmp_path / "summary.json", path, {"run_id": "0123456789abcdef", "state": "running"})
    assert json.loads(path.read_text())["state"] == "failed"
