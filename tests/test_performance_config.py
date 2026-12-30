import json
from pathlib import Path
from scripts import performance

ROOT = Path(__file__).resolve().parents[1]

def test_isolated_project_and_ports():
    assert performance.COMPOSE[3] == "workplace-expense-performance"
    assert performance.ACCOUNTS == ROOT / "artifacts/performance/accounts.json"
    config = (ROOT / "compose.performance.yaml").read_text()
    assert "127.0.0.1:18221:8000" in config
    assert "127.0.0.1:8288:8080" in config
    assert "ports: !override" in config
    assert "external: true" not in config

def test_realm_preserves_security_contract():
    original = json.loads((ROOT / "config/expenses-realm.json").read_text())
    isolated = json.loads((ROOT / "config/performance-realm.json").read_text())
    assert isolated == json.loads(json.dumps(original).replace("127.0.0.1:8011","127.0.0.1:18221"))
    assert isolated["clients"][0]["directAccessGrantsEnabled"] is False
    assert isolated["clients"][0]["attributes"]["pkce.code.challenge.method"] == "S256"

def test_credentials_are_separate_and_persistent(tmp_path, monkeypatch):
    monkeypatch.setattr(performance, "ACCOUNTS", tmp_path / "accounts.json")
    first = performance.credentials()
    assert first == performance.credentials()
    assert len(set(first.values())) == len(performance.USERS)
    assert performance.ACCOUNTS.stat().st_mode & 0o777 == 0o600
