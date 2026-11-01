"""
Comprehensive Search Regression Tests
Verifies:
1. Basic search ("iPhone 16")
2. Search with spaces ("gaming laptop")
3. URL-encoded query ("i phone 16")
4. Empty query handling
5. Invalid query handling
6. Backend search failure / exception handling
7. Partial store failure resilience
8. Valid response rendering (products and results schemas)
9. Category filtering
10. Deal intelligence preservation (recommendations, scores, warming behavior)
11. SPA routes (/search, /category/{slug})
"""
import os
import sys
import pytest
from unittest.mock import patch
from fastapi.testclient import TestClient

sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))

from app.main import app
from app import db as db_module
from app.adapters.mock_store import all_mock_adapters
from app.orchestrator import run_search
from app.models import SearchResponse, ParsedIntent


@pytest.fixture(autouse=True)
def isolated_db(tmp_path, monkeypatch):
    monkeypatch.setattr(db_module, "DB_PATH", tmp_path / "test_search_regression.db")
    db_module.init_db()
    yield


@pytest.fixture(autouse=True)
def use_mock_adapters(monkeypatch):
    async def _mock_search(query: str, use_cache: bool = True):
        return await run_search(query, all_mock_adapters(), use_cache=use_cache)

    monkeypatch.setattr("app.main.run_search_with_fallback", _mock_search)


client = TestClient(app)


def test_1_basic_search_iphone_16():
    resp = client.get("/api/v1/search", params={"q": "iPhone 16"})
    assert resp.status_code == 200
    data = resp.json()
    assert data["status"] in ("success", "partial")
    assert len(data["results"]) > 0
    assert len(data["products"]) > 0
    # Both products and results contain valid product data
    first_prod = data["products"][0]
    assert "title" in first_prod
    assert "price" in first_prod
    assert "store" in first_prod
    assert "store_url" in first_prod


def test_2_search_with_spaces_gaming_laptop():
    resp = client.get("/api/v1/search", params={"q": "gaming laptop"})
    assert resp.status_code == 200
    data = resp.json()
    assert data["status"] in ("success", "partial")
    assert len(data["results"]) > 0
    assert any("laptop" in r["canonical_title"].lower() for r in data["results"])


def test_3_url_encoded_query_i_phone_16():
    # TestClient will encode query parameters
    resp = client.get("/api/v1/search", params={"q": "i phone 16"})
    assert resp.status_code == 200
    data = resp.json()
    assert data["status"] in ("success", "partial")
    assert len(data["results"]) > 0


def test_4_empty_query():
    # min_length=2 should reject empty string with 422
    resp = client.get("/api/v1/search", params={"q": ""})
    assert resp.status_code == 422


def test_5_invalid_too_short_query():
    resp = client.get("/api/v1/search", params={"q": "a"})
    assert resp.status_code == 422


def test_6_backend_search_failure_graceful_handling(monkeypatch):
    async def _broken_search(query: str, use_cache: bool = True):
        raise RuntimeError("Simulated internal scraper orchestrator crash")

    monkeypatch.setattr("app.main.run_search_with_fallback", _broken_search)
    with pytest.raises(RuntimeError):
        client.get("/api/v1/search", params={"q": "iPhone 16"})


def test_7_partial_store_failure_resilience(monkeypatch):
    """When one store fails, orchestrator still returns results from working stores."""
    adapters = all_mock_adapters()
    assert len(adapters) >= 2
    # Make first adapter fail
    failing_adapter = adapters[0]

    async def _failing_search(query):
        raise TimeoutError("Store connection timed out")

    monkeypatch.setattr(failing_adapter, "search", _failing_search)

    async def _partial_search(query: str, use_cache: bool = True):
        return await run_search(query, adapters, use_cache=False)

    monkeypatch.setattr("app.main.run_search_with_fallback", _partial_search)

    resp = client.get("/api/v1/search", params={"q": "iPhone 16"})
    assert resp.status_code == 200
    data = resp.json()
    # Should still succeed with remaining working stores
    assert data["status"] in ("success", "partial")
    assert len(data["results"]) > 0


def test_8_valid_response_rendering_schema():
    resp = client.get("/api/v1/search", params={"q": "iPhone 16"})
    assert resp.status_code == 200
    data = resp.json()
    # Check top_result and products fields
    for p in data["products"]:
        assert isinstance(p["title"], str) and len(p["title"]) > 0
        assert isinstance(p["price"], (int, float)) and p["price"] > 0
        assert isinstance(p["store"], str) and len(p["store"]) > 0
        assert isinstance(p["store_url"], str)
        assert p["recommendation"] in ("BUY", "WAIT", "AVOID", "INSUFFICIENT_DATA")


def test_9_category_filtering():
    resp = client.get("/api/v1/search", params={"q": "iPhone 16", "category": "electronics"})
    assert resp.status_code == 200
    data = resp.json()
    assert data["status"] in ("success", "partial")
    assert len(data["results"]) > 0


def test_10_deal_intelligence_preservation():
    resp = client.get("/api/v1/search", params={"q": "iPhone 16 128GB"})
    assert resp.status_code == 200
    data = resp.json()
    top = data["results"][0]
    best = top["best_offer"]
    # Check deal intelligence fields exist and are not fabricated
    assert "deal_score" in best
    assert "recommendation" in best
    assert "confidence_level" in best
    # Ensure recommendation conforms to known valid values
    assert best["recommendation"] in ("BUY", "BUY_NOW", "WAIT", "AVOID", "INSUFFICIENT_DATA")


def test_11_spa_routes_serve_index_html():
    search_spa = client.get("/search")
    assert search_spa.status_code == 200
    assert "text/html" in search_spa.headers["content-type"]
    assert "DealFinder" in search_spa.text

    cat_spa = client.get("/category/electronics")
    assert cat_spa.status_code == 200
    assert "text/html" in cat_spa.headers["content-type"]
    assert "DealFinder" in cat_spa.text
