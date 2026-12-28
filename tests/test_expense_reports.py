"""Check the interpretation of live results without needing a model in CI."""
import json
from hashlib import sha256
from pathlib import Path
from scripts.evaluate_expenses import SETS, summarize
from workplace_ops.expense_metrics import percentile
from workplace_ops.expense_policy import TOOLS


ROOT = Path(__file__).resolve().parents[1]


def test_model_config_for_dashboard(client, monkeypatch):
    monkeypatch.setenv("WORKPLACE_AI_MODE", "ollama")
    monkeypatch.setenv("WORKPLACE_OLLAMA_MODEL", "llama3.2")
    assert client.get("/api/ai/config").json()["model"] == "llama3.2"
    monkeypatch.setenv("WORKPLACE_AI_MODE", "deterministic")
    assert client.get("/api/ai/config").json()["model"] == "naive-bayes"


def test_incorrectly_ready_and_false_blocks_are_separate():
    def outcome(expected, choice, state):
        return dict(expected=expected, local=choice, model_choice=choice, state=state,
                    inference={"latency_ms": 3})
    score = summarize([outcome("supplies", "software", "review"),
                       outcome("software", "refer", "blocked"),
                       outcome("refer", "refer", "blocked")])
    assert score["incorrectly_ready"] == 1
    assert score["unnecessary_blocks"] == 1
    assert score["model_matches"] == 1
    assert score["ollama"]["calls"] == 3


def test_nearest_rank():
    assert percentile([], .95) is None
    assert percentile(list(range(100, 0, -1)), .95) == 95
    assert percentile([3, 7, 5, 9], .50) == 5


def test_saved_benchmark_matches_inputs_and_counts():
    report = json.loads((ROOT / "docs/evidence/llama32.json").read_text())
    combined = []
    unique = set()
    for name in SETS:
        raw = (ROOT / "tests" / name).read_bytes()
        cases = json.loads(raw)
        data = report["datasets"][name]
        assert data["sha256"] == sha256(raw).hexdigest()
        rows = data["results"]
        for i, ((text, label), result) in enumerate(zip(cases, rows, strict=True), 1):
            assert text.lower() not in unique
            unique.add(text.lower())
            assert result["case"] == i
            assert result["expected"] == label
            assert label in TOOLS and result["model_choice"] in TOOLS
            assert result["inference"]["output_tokens"] > 0
            if result["state"] == "review":
                assert result["model_choice"] == result["local"] != "refer"
        assert summarize(rows) == data["summary"]
        combined.extend(rows)
    assert report["total"] == summarize(combined)
