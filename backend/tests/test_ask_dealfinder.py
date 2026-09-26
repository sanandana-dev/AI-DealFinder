"""
Comprehensive test suite for Ask DealFinder (AI Shopping Assistant) feature.
Verifies all 15 required test scenarios:
1. Normal successful AI request
2. Primary provider returns 404
3. Primary provider returns 429
4. Primary provider returns 500
5. Primary provider times out
6. Primary provider fails and fallback succeeds
7. All providers fail
8. Search succeeds but AI fails
9. No products found
10. Products found but none satisfy all requirements
11. Invalid AI JSON
12. User enters an ambiguous query
13. User enters a query without a budget
14. User searches in INR
15. Existing normal product search still works
"""
import os
import sys
import json
import pytest
from fastapi.testclient import TestClient

sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))

from app.main import app
from app import db as db_module
from app.adapters.mock_store import all_mock_adapters
from app.orchestrator import run_search
from app.ai.base import AIErrorCategory, AIProviderException, AIProviderResponse
from app.ai.gateway import AIGateway, ai_gateway, repair_and_parse_json
from app.ai.providers.mock_provider import MockAIProvider
from app.services.ask_dealfinder.extractor import extract_requirements
from app.services.ask_dealfinder.ranker import filter_and_rank_products
from app.services.ask_dealfinder.models import NormalizedProduct, ShoppingRequirements
from app.services.ask_dealfinder.session_manager import ask_session_manager


@pytest.fixture(autouse=True)
def isolated_db(tmp_path, monkeypatch):
    from app.config import settings
    from app.ai.health_manager import provider_health_manager
    monkeypatch.setattr(db_module, "DB_PATH", tmp_path / "test_ask.db")
    monkeypatch.setattr(settings, "ai_test_mode", True)
    provider_health_manager.reset()
    db_module.init_db()
    yield
    provider_health_manager.reset()


@pytest.fixture(autouse=True)
def use_mock_search_pipeline(monkeypatch):
    """Ensure search queries run against the local mock store fixture without live network."""
    async def _mock_search_fn(query: str, use_cache: bool = True):
        return await run_search(query, all_mock_adapters(), use_cache=use_cache)

    monkeypatch.setattr("app.main.run_search_with_fallback", _mock_search_fn)
    monkeypatch.setattr("app.orchestrator.run_search_with_fallback", _mock_search_fn)
    monkeypatch.setattr("app.services.ask_dealfinder.service.run_search_with_fallback", _mock_search_fn)


client = TestClient(app)


# ---------------------------------------------------------------------------
# Test 1: Normal successful AI request
# ---------------------------------------------------------------------------
def test_ask_normal_success(monkeypatch):
    # Ensure default mock provider is used
    mock_p = MockAIProvider(model_name="test-mock")
    gw = AIGateway(providers=[mock_p], max_retries=1)
    monkeypatch.setattr("app.services.ask_dealfinder.service.ai_gateway", gw)

    resp = client.post(
        "/api/v1/ask",
        json={"query": "Find me a gaming laptop under ₹60,000 with 16GB RAM and a dedicated GPU"},
    )
    assert resp.status_code == 200
    data = resp.json()
    assert data["session_id"] is not None
    assert data["query"] == "Find me a gaming laptop under ₹60,000 with 16GB RAM and a dedicated GPU"
    assert data["requirements"]["budget_max"] == 60000.0
    assert data["requirements"]["currency"] == "INR"
    assert "gpu" in data["requirements"]["required_specs"]
    assert data["ai_status"] in ("success", "fallback_used")
    assert data["ai_analysis"] is not None
    assert data["ai_analysis"]["summary"] != ""
    assert data["ai_analysis"]["best_match"] != ""
    assert isinstance(data["products"], list)
    assert len(data["products"]) > 0


# ---------------------------------------------------------------------------
# Test 2: Primary provider returns 404 -> Failover succeeds
# ---------------------------------------------------------------------------
def test_ask_primary_404_failover(monkeypatch):
    primary = MockAIProvider(model_name="failing-404", simulated_status_code=404)
    fallback = MockAIProvider(model_name="fallback-success")
    gw = AIGateway(providers=[primary, fallback], max_retries=1)
    monkeypatch.setattr("app.services.ask_dealfinder.service.ai_gateway", gw)

    resp = client.post("/api/v1/ask", json={"query": "iPhone 16 128GB under 80000"})
    assert resp.status_code == 200
    data = resp.json()
    assert data["ai_status"] == "fallback_used"
    assert data["provider_used"] == "mock"
    assert data["model_used"] == "fallback-success"
    assert data["ai_analysis"] is not None


# ---------------------------------------------------------------------------
# Test 3: Primary provider returns 429 -> Retries, then failovers
# ---------------------------------------------------------------------------
def test_ask_primary_429_failover(monkeypatch):
    primary = MockAIProvider(model_name="rate-limited-429", simulated_status_code=429)
    fallback = MockAIProvider(model_name="fallback-after-429")
    gw = AIGateway(providers=[primary, fallback], max_retries=1, backoff_base_seconds=0.01)
    monkeypatch.setattr("app.services.ask_dealfinder.service.ai_gateway", gw)

    resp = client.post("/api/v1/ask", json={"query": "Sony WH-1000XM5 headphones"})
    assert resp.status_code == 200
    data = resp.json()
    assert data["ai_status"] == "fallback_used"
    assert data["model_used"] == "fallback-after-429"


# ---------------------------------------------------------------------------
# Test 4: Primary provider returns 500 -> Retries, then failovers
# ---------------------------------------------------------------------------
def test_ask_primary_500_failover(monkeypatch):
    primary = MockAIProvider(model_name="server-error-500", simulated_status_code=500)
    fallback = MockAIProvider(model_name="fallback-after-500")
    gw = AIGateway(providers=[primary, fallback], max_retries=1, backoff_base_seconds=0.01)
    monkeypatch.setattr("app.services.ask_dealfinder.service.ai_gateway", gw)

    resp = client.post("/api/v1/ask", json={"query": "laptop under 50000"})
    assert resp.status_code == 200
    data = resp.json()
    assert data["ai_status"] == "fallback_used"
    assert data["model_used"] == "fallback-after-500"


# ---------------------------------------------------------------------------
# Test 5: Primary provider times out -> Failover succeeds
# ---------------------------------------------------------------------------
def test_ask_primary_timeout_failover(monkeypatch):
    primary = MockAIProvider(model_name="timeout-408", simulated_status_code=408)
    fallback = MockAIProvider(model_name="fallback-after-timeout")
    gw = AIGateway(providers=[primary, fallback], max_retries=1, backoff_base_seconds=0.01)
    monkeypatch.setattr("app.services.ask_dealfinder.service.ai_gateway", gw)

    resp = client.post("/api/v1/ask", json={"query": "smart tv under 40000"})
    assert resp.status_code == 200
    data = resp.json()
    assert data["ai_status"] == "fallback_used"
    assert data["model_used"] == "fallback-after-timeout"


# ---------------------------------------------------------------------------
# Test 6: Primary provider fails and fallback succeeds
# ---------------------------------------------------------------------------
def test_ask_primary_fails_and_fallback_succeeds(monkeypatch):
    primary = MockAIProvider(model_name="primary-503", simulated_status_code=503)
    fallback = MockAIProvider(model_name="fallback-200")
    gw = AIGateway(providers=[primary, fallback], max_retries=1, backoff_base_seconds=0.01)
    monkeypatch.setattr("app.services.ask_dealfinder.service.ai_gateway", gw)

    resp = client.post("/api/v1/ask", json={"query": "mechanical keyboard"})
    assert resp.status_code == 200
    data = resp.json()
    assert data["ai_status"] == "fallback_used"
    assert data["model_used"] == "fallback-200"
    assert data["ai_analysis"] is not None


# ---------------------------------------------------------------------------
# Test 7: All providers fail -> Graceful response without crashing
# ---------------------------------------------------------------------------
def test_ask_all_providers_fail(monkeypatch):
    p1 = MockAIProvider(model_name="p1-500", simulated_status_code=500)
    p2 = MockAIProvider(model_name="p2-503", simulated_status_code=503)
    gw = AIGateway(providers=[p1, p2], max_retries=0)
    monkeypatch.setattr("app.services.ask_dealfinder.service.ai_gateway", gw)

    resp = client.post("/api/v1/ask", json={"query": "iPhone 16"})
    assert resp.status_code == 200
    data = resp.json()
    assert data["ai_status"] == "unavailable"
    assert data["ai_analysis"] is None
    assert "temporarily unavailable" in data["ai_message"]
    # Crucial: Search results MUST NOT disappear!
    assert len(data["products"]) > 0


# ---------------------------------------------------------------------------
# Test 8: Search succeeds but AI fails -> Products preserved
# ---------------------------------------------------------------------------
def test_search_succeeds_but_ai_fails(monkeypatch):
    failing_p = MockAIProvider(model_name="fail", simulated_status_code=500)
    gw = AIGateway(providers=[failing_p], max_retries=0)
    monkeypatch.setattr("app.services.ask_dealfinder.service.ai_gateway", gw)

    resp = client.post("/api/v1/ask", json={"query": "gaming laptop RTX 4050 under 60000"})
    assert resp.status_code == 200
    data = resp.json()
    assert data["ai_status"] == "unavailable"
    assert len(data["products"]) > 0
    # Every product is normalized properly
    for p in data["products"]:
        assert "name" in p
        assert "price" in p
        assert "store" in p
        assert "url" in p


# ---------------------------------------------------------------------------
# Test 9: No products found
# ---------------------------------------------------------------------------
def test_ask_no_products_found(monkeypatch):
    mock_p = MockAIProvider(model_name="mock")
    gw = AIGateway(providers=[mock_p], max_retries=0)
    monkeypatch.setattr("app.services.ask_dealfinder.service.ai_gateway", gw)

    resp = client.post("/api/v1/ask", json={"query": "xyznonexistentproduct999999"})
    assert resp.status_code == 200
    data = resp.json()
    assert data["total_found"] == 0
    assert len(data["products"]) == 0
    assert len(data["warnings"]) > 0


# ---------------------------------------------------------------------------
# Test 10: Products found but none satisfy budget -> Alternatives handled
# ---------------------------------------------------------------------------
def test_ask_products_found_over_budget():
    reqs = ShoppingRequirements(
        category="laptop",
        budget_max=10000.0,  # Unreasonably low budget for laptops
        currency="INR",
        required_specs={"ram": "16GB"},
    )
    products = [
        NormalizedProduct(
            name="Gaming Laptop A",
            price=55000.0,
            store="StoreA",
            url="http://example.com/1",
            source="StoreA",
            specifications={"ram": "16GB"},
        ),
        NormalizedProduct(
            name="Gaming Laptop B",
            price=60000.0,
            store="StoreB",
            url="http://example.com/2",
            source="StoreB",
            specifications={"ram": "16GB"},
        ),
    ]

    primary, alts = filter_and_rank_products(products, reqs)
    # The ranker gracefully returns products or alternatives rather than an empty screen
    assert len(primary) > 0 or len(alts) > 0


# ---------------------------------------------------------------------------
# Test 11: Invalid AI JSON with auto-repair
# ---------------------------------------------------------------------------
def test_ask_invalid_ai_json_repair():
    raw_markdown_json = """```json
    {
      "summary": "Best deal is Laptop X",
      "best_match": "Laptop X",
      "products": [{"name": "Laptop X", "price": 50000}],
      "alternatives": [],
      "warnings": [],
      "buy_now": ["Laptop X"],
      "wait": [],
      "reasoning": "Great specs for price",
    }
    ```"""
    parsed = repair_and_parse_json(raw_markdown_json)
    assert parsed is not None
    assert parsed["summary"] == "Best deal is Laptop X"
    assert parsed["best_match"] == "Laptop X"


# ---------------------------------------------------------------------------
# Test 12: User enters an ambiguous query
# ---------------------------------------------------------------------------
def test_ask_ambiguous_query(monkeypatch):
    mock_p = MockAIProvider(model_name="mock")
    gw = AIGateway(providers=[mock_p], max_retries=0)
    monkeypatch.setattr("app.services.ask_dealfinder.service.ai_gateway", gw)

    resp = client.post("/api/v1/ask", json={"query": "something good for my desk"})
    assert resp.status_code == 200
    data = resp.json()
    assert data["requirements"] is not None
    assert data["session_id"] is not None


# ---------------------------------------------------------------------------
# Test 13: User enters a query without a budget
# ---------------------------------------------------------------------------
def test_ask_query_without_budget(monkeypatch):
    mock_p = MockAIProvider(model_name="mock")
    gw = AIGateway(providers=[mock_p], max_retries=0)
    monkeypatch.setattr("app.services.ask_dealfinder.service.ai_gateway", gw)

    resp = client.post("/api/v1/ask", json={"query": "Sony noise cancelling headphones"})
    assert resp.status_code == 200
    data = resp.json()
    assert data["requirements"]["budget_max"] is None
    assert data["requirements"]["currency"] == "INR"


# ---------------------------------------------------------------------------
# Test 14: User searches in INR / ₹ / Lakh shorthand
# ---------------------------------------------------------------------------
def test_ask_inr_currency_variations():
    req1 = extract_requirements("gaming laptop under ₹60,000")
    assert req1.budget_max == 60000.0

    req2 = extract_requirements("best phone under 30k")
    assert req2.budget_max == 30000.0

    req3 = extract_requirements("laptop under 1.2 lakh")
    assert req3.budget_max == 120000.0

    req4 = extract_requirements("phone between Rs 15000 and Rs 25000")
    assert req4.budget_min == 15000.0
    assert req4.budget_max == 25000.0


# ---------------------------------------------------------------------------
# Test 15: Existing normal product search still works without regression
# ---------------------------------------------------------------------------
def test_existing_search_still_works():
    # Regular product search endpoint must continue to work 100% identically
    resp = client.get("/api/v1/search", params={"q": "iPhone 16 128GB"})
    assert resp.status_code == 200
    data = resp.json()
    assert "results" in data
    assert "parsed_intent" in data
    assert data["status"] == "success"


# ---------------------------------------------------------------------------
# Test 16: Conversational follow-up session memory
# ---------------------------------------------------------------------------
def test_ask_follow_up_session(monkeypatch):
    mock_p = MockAIProvider(model_name="mock")
    gw = AIGateway(providers=[mock_p], max_retries=0)
    monkeypatch.setattr("app.services.ask_dealfinder.service.ai_gateway", gw)

    # Turn 1
    resp1 = client.post("/api/v1/ask", json={"query": "Find me a gaming laptop under ₹60,000"})
    assert resp1.status_code == 200
    sess_id = resp1.json()["session_id"]
    assert sess_id is not None

    # Turn 2 (Follow-up)
    resp2 = client.post(
        "/api/v1/ask",
        json={"query": "Which one has the best battery?", "session_id": sess_id},
    )
    assert resp2.status_code == 200
    data2 = resp2.json()
    assert data2["session_id"] == sess_id
    assert data2["is_follow_up"] is True
    # Products preserved from previous search
    assert len(data2["products"]) > 0
