from fastapi import FastAPI
from fastapi.testclient import TestClient
from workplace_ops.durable.http_metrics import install


def test_metrics_use_templates_and_exclude_scrapes():
    app = FastAPI()
    @app.get("/api/claims/{claim}")
    def claim(claim: str):
        return {"ok": True}
    install(app)
    client = TestClient(app)
    assert client.get("/api/claims/private-id?secret=private-query").status_code == 200
    assert client.get("/api/unknown-private-id").status_code == 404
    text = client.get("/metrics").text
    assert 'route="/api/claims/{claim}"' in text
    assert 'route="unmatched"' in text
    assert "private-id" not in text and "private-query" not in text
    assert 'route="/metrics"' not in text
    assert "workplace_http_request_duration_seconds_bucket" in text


def test_internal_hostname_restricted():
    app = FastAPI()
    @app.get("/api/health")
    def health():
        return {"ok": True}
    install(app)
    client = TestClient(app, base_url="http://api")
    assert client.get("/api/health").status_code == 400
    assert client.get("/metrics").status_code == 200
