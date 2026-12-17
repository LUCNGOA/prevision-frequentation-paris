"""API : validation des entrées, erreurs, sécurité des endpoints d'écriture (repository simulé)."""
from __future__ import annotations

from datetime import date

import pandas as pd
import pytest
from fastapi.testclient import TestClient

from udip.api import main
from udip.config import get_settings


@pytest.fixture
def client(monkeypatch: pytest.MonkeyPatch) -> TestClient:
    repo = main.repository
    monkeypatch.setattr(repo, "service_health", lambda: [{"service": "postgres", "status": "up", "detail": ""},
                                                         {"service": "mlflow", "status": "not_started", "detail": ""}])
    monkeypatch.setattr(repo, "sites", lambda eligible_only=False: pd.DataFrame(
        [{"site_id": "100003096", "name": "97 av", "lat": 48.8, "lon": 2.3, "mean_daily": float("nan")}]))
    monkeypatch.setattr(repo, "site", lambda sid: None if sid != "100003096" else
                        {"site_id": sid, "name": "97 av", "first_day": date(2024, 1, 1),
                         "counters": [{"counter_id": "a"}]})
    monkeypatch.setattr(repo, "forecasts", lambda site_id=None, origin=None: pd.DataFrame())
    monkeypatch.setattr(repo, "historical", lambda *a: pd.DataFrame({"day": [date(2026, 12, 1)], "footfall": [5.0]}))
    return TestClient(main.app)


def test_health_ok_even_if_optional_service_absent(client: TestClient) -> None:
    r = client.get("/health")
    assert r.status_code == 200 and r.json()["status"] == "ok"


def test_sites_nan_serialised_as_null(client: TestClient) -> None:
    assert client.get("/sites").json()[0]["mean_daily"] is None


def test_site_404_and_invalid_id(client: TestClient) -> None:
    assert client.get("/sites/999").status_code == 404
    assert client.get("/sites/bad;drop").status_code == 422
    body = client.get("/sites/100003096").json()
    assert body["first_day"] == "2024-01-01" and body["counters"][0]["counter_id"] == "a"


def test_historical_validation(client: TestClient) -> None:
    assert client.get("/historical-data", params={"start": "2026-12-10", "end": "2026-12-01"}).status_code == 422
    assert client.get("/historical-data", params={"limit": 0}).status_code == 422
    assert client.get("/historical-data").json()["count"] == 1


def test_forecasts_404_when_none(client: TestClient) -> None:
    assert client.get("/forecasts").status_code == 404


def test_write_endpoint_requires_api_key(client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(get_settings(), "api_key", "secret-key")
    assert client.post("/pipeline/run/forecast").status_code == 401
    assert client.post("/pipeline/run/forecast", headers={"X-API-Key": "nope"}).status_code == 401
    assert client.post("/pipeline/run/unknown", headers={"X-API-Key": "secret-key"}).status_code == 422


def test_openapi_documents_required_endpoints(client: TestClient) -> None:
    paths = client.get("/openapi.json").json()["paths"]
    for p in ("/health", "/sites", "/sites/{site_id}", "/historical-data", "/forecasts", "/model-performance",
              "/data-quality", "/pipeline-status"):
        assert p in paths
