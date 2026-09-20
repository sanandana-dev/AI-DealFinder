"""
Tests for the 'Check This' single-verdict endpoint (GET /api/v1/check).
"""
import os
import sys
import pytest
from fastapi.testclient import TestClient

sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))

from app.main import app
from app import db as db_module
from app.adapters.mock_store import all_mock_adapters
from app.orchestrator import run_search


@pytest.fixture(autouse=True)
def isolated_db(tmp_path, monkeypatch):
    monkeypatch.setattr(db_module, "DB_PATH", tmp_path / "test.db")
    db_module.init_db()
    yield


@pytest.fixture(autouse=True)
def use_mock_adapters(monkeypatch):
    async def _mock_search(query: str, use_cache: bool = True):
        return await run_search(query, all_mock_adapters(), use_cache=use_cache)

    monkeypatch.setattr("app.main.run_search_with_fallback", _mock_search)


client = TestClient(app)


def test_check_plain_text_query():
    resp = client.get("/api/v1/check", params={"q": "iPhone 16"})
    assert resp.status_code == 200
    data = resp.json()
    assert data["total_matches"] == 1
    assert data["top_result"] is not None
    assert len(data["results"]) == 1
    assert data["top_result"]["variant_key"] == data["results"][0]["variant_key"]


def test_check_supported_retailer_url():
    url = "https://www.amazon.in/Apple-iPhone-16-128GB/dp/B0CHX1W1XY"
    resp = client.get("/api/v1/check", params={"q": url})
    assert resp.status_code == 200
    data = resp.json()
    assert data["total_matches"] <= 1
    if data["total_matches"] == 1:
        assert data["top_result"] is not None


def test_check_unsupported_retailer_url():
    url = "https://unsupported-store.com/item/12345"
    resp = client.get("/api/v1/check", params={"q": url})
    assert resp.status_code == 400
    assert "don't support this retailer" in resp.json()["detail"].lower()
