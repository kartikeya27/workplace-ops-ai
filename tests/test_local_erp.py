import json
"""Free, no-Docker regression tests for the local idempotent ERP service."""
from uuid import uuid4

from fastapi.testclient import TestClient

from workplace_ops.durable.erp import ERPEntry, LocalERP, create_app


def payload(tenant="north", claim_id=None):
    return dict(tenant=tenant, claim_id=str(claim_id or uuid4()),
                vendor="Sample Rail", receipt="ERP-TEST-01",
                yen=6800, currency="JPY")


def test_idempotent_and_persistent(tmp_path):
    db = tmp_path / "erp.sqlite"
    first = LocalERP(db)
    claim = ERPEntry.model_validate_json(json.dumps(payload()))
    a = first.post(claim)
    b = first.post(claim)
    assert a["created"] is True
    assert b == {"created": False, "reference": a["reference"]}
    reloaded = LocalERP(db)
    assert reloaded.read("north", claim.claim_id)["reference"] == a["reference"]


def test_conflict_and_tenant_isolation(tmp_path):
    store = LocalERP(tmp_path / "erp.sqlite")
    entry = ERPEntry.model_validate_json(json.dumps(payload()))
    store.post(entry)
    assert store.read("south", entry.claim_id) is None
    import pytest
    with pytest.raises(ValueError, match="Idempotency conflict"):
        store.post(entry.model_copy(update={"yen": 9000}))


def test_requires_service_token(tmp_path, monkeypatch):
    monkeypatch.setenv("WORKPLACE_ERP_TOKEN_NORTH", "local-test-secret")
    monkeypatch.setenv("WORKPLACE_ERP_TOKEN_SOUTH", "local-test-south")
    app = create_app(LocalERP(tmp_path / "erp.sqlite"))
    claim = payload()
    with TestClient(app) as api:
        assert api.get("/health").status_code == 200
        assert api.post("/entries", json=claim).status_code == 403
        good = api.post("/entries", json=claim, headers={"X-ERP-Token": "local-test-secret"})
        assert good.status_code == 200 and good.json()["created"]
        assert api.post("/entries", json=claim, headers={"X-ERP-Token": "local-test-secret"}).json()["created"] is False
        assert api.get("/entries/south/" + claim["claim_id"],
                       headers={"X-ERP-Token": "local-test-secret"}).status_code == 403
        assert api.get("/entries/south/" + claim["claim_id"],
                       headers={"X-ERP-Token": "local-test-south"}).status_code == 404

