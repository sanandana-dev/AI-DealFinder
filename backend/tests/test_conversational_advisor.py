"""
Comprehensive Multi-Turn Conversational Tests for Ask DealFinder.
Validates:
TEST 1: Gaming laptop -> Better for gaming -> HP -> Compare 1 & 2 -> College recommendation
TEST 2: Phone under 25k -> Samsung -> Better battery -> Is cheaper worth buying
TEST 3: Shirt for 9-10 boy under 500 -> Better quality -> Black
TEST 4: Laptop under 50k -> Actually make it 60k
TEST 5: First recommendation identification from session state
"""
import pytest
from starlette.testclient import TestClient

from app.main import app
from app.services.ask_dealfinder.session_manager import ask_session_manager
from app.adapters.mock_store import all_mock_adapters
from app.orchestrator import run_search

client = TestClient(app)


@pytest.fixture(autouse=True)
def use_mock_search_pipeline(monkeypatch):
    """Ensure search queries run against the local mock store fixture without live network."""
    async def _mock_search_fn(query: str, use_cache: bool = True):
        return await run_search(query, all_mock_adapters(), use_cache=use_cache)

    monkeypatch.setattr("app.main.run_search_with_fallback", _mock_search_fn)
    monkeypatch.setattr("app.orchestrator.run_search_with_fallback", _mock_search_fn)
    monkeypatch.setattr("app.services.ask_dealfinder.service.run_search_with_fallback", _mock_search_fn)


def test_scenario_1_laptop_multi_turn():
    """
    TEST 1:
    User: "I need a gaming laptop for engineering and coding under ₹60,000 with 16GB RAM and 512GB SSD."
    Then: "Is there a better one for gaming?"
    Then: "What about HP?"
    Then: "Compare the first and second one."
    Then: "Which one would you personally recommend for college?"
    Every answer must retain context.
    """
    # Turn 1: Initial Query
    r1 = client.post(
        "/api/v1/ask",
        json={"query": "I need a gaming laptop for engineering and coding under ₹60,000 with 16GB RAM and 512GB SSD."},
    )
    assert r1.status_code == 200
    d1 = r1.json()
    sess_id = d1["session_id"]
    assert sess_id
    assert d1["conversation_id"] == sess_id
    assert d1["requirements"]["product_type"] == "laptop"
    assert d1["requirements"]["budget_max"] == 60000.0
    assert d1["requirements"]["ram_min_gb"] == 16
    assert d1["requirements"]["storage_min_gb"] == 512
    # Verify trade-off fields
    assert "why_recommended" in d1 and len(d1["why_recommended"]) > 0
    assert "what_you_get" in d1 and len(d1["what_you_get"]) > 0
    assert "what_you_sacrifice" in d1
    assert "budget_utilization" in d1
    assert d1["budget_utilization"]["budget_max"] == 60000.0

    # Turn 2: "Is there a better one for gaming?"
    r2 = client.post(
        "/api/v1/ask",
        json={"query": "Is there a better one for gaming?", "session_id": sess_id},
    )
    assert r2.status_code == 200
    d2 = r2.json()
    assert d2["session_id"] == sess_id
    assert d2["is_follow_up"] is True
    # Context inherited: laptop, budget 60000, RAM 16GB
    assert d2["requirements"]["product_type"] == "laptop"
    assert d2["requirements"]["budget_max"] == 60000.0
    assert "gaming" in d2["answer"].lower() or "alternative" in d2["answer"].lower()

    # Turn 3: "What about HP?"
    r3 = client.post(
        "/api/v1/ask",
        json={"query": "What about HP?", "session_id": sess_id},
    )
    assert r3.status_code == 200
    d3 = r3.json()
    assert d3["session_id"] == sess_id
    assert d3["is_follow_up"] is True
    # Inherits laptop and budget <= 60000
    assert d3["requirements"]["product_type"] == "laptop"
    assert d3["requirements"]["budget_max"] == 60000.0
    assert "hp" in d3["answer"].lower() or any("hp" in b.lower() for b in d3["requirements"]["brand_preferences"])

    # Turn 4: "Compare the first and second one."
    r4 = client.post(
        "/api/v1/ask",
        json={"query": "Compare the first and second one.", "session_id": sess_id},
    )
    assert r4.status_code == 200
    d4 = r4.json()
    assert d4["session_id"] == sess_id
    assert d4["is_follow_up"] is True
    assert "compare" in d4["answer"].lower() or "option 1" in d4["answer"].lower() or "option 2" in d4["answer"].lower()

    # Turn 5: "Which one would you personally recommend for college?"
    r5 = client.post(
        "/api/v1/ask",
        json={"query": "Which one would you personally recommend for college?", "session_id": sess_id},
    )
    assert r5.status_code == 200
    d5 = r5.json()
    assert d5["session_id"] == sess_id
    assert d5["is_follow_up"] is True
    assert "college" in d5["answer"].lower() or "recommend" in d5["answer"].lower()


def test_scenario_2_phone_multi_turn():
    """
    TEST 2:
    User: "I need a phone under ₹25,000 with a good camera."
    Then: "What about Samsung?"
    Then: "Which has better battery?"
    Then: "Is the cheaper one worth buying?"
    """
    # Turn 1
    r1 = client.post(
        "/api/v1/ask",
        json={"query": "I need a phone under ₹25,000 with a good camera."},
    )
    assert r1.status_code == 200
    d1 = r1.json()
    sess_id = d1["session_id"]
    assert d1["requirements"]["product_type"] == "smartphone"
    assert d1["requirements"]["budget_max"] == 25000.0
    assert "camera" in d1["requirements"]["use_case"]

    # Turn 2: "What about Samsung?"
    r2 = client.post(
        "/api/v1/ask",
        json={"query": "What about Samsung?", "session_id": sess_id},
    )
    assert r2.status_code == 200
    d2 = r2.json()
    assert d2["session_id"] == sess_id
    assert d2["requirements"]["product_type"] == "smartphone"
    assert "samsung" in d2["answer"].lower() or any("samsung" in b.lower() for b in d2["requirements"]["brand_preferences"])

    # Turn 3: "Which has better battery?"
    r3 = client.post(
        "/api/v1/ask",
        json={"query": "Which has better battery?", "session_id": sess_id},
    )
    assert r3.status_code == 200
    d3 = r3.json()
    assert d3["session_id"] == sess_id
    assert "battery" in d3["answer"].lower()

    # Turn 4: "Is the cheaper one worth buying?"
    r4 = client.post(
        "/api/v1/ask",
        json={"query": "Is the cheaper one worth buying?", "session_id": sess_id},
    )
    assert r4.status_code == 200
    d4 = r4.json()
    assert d4["session_id"] == sess_id
    assert "worth" in d4["answer"].lower() or "cheaper" in d4["answer"].lower() or "price" in d4["answer"].lower()


def test_scenario_3_fashion_boy_shirt_multi_turn():
    """
    TEST 3:
    User: "I need a shirt for a 9-10 year old boy under ₹500."
    Then: "Show me better quality."
    Then: "What about black?"
    The category MUST remain boys' shirts/clothing.
    """
    # Turn 1
    r1 = client.post(
        "/api/v1/ask",
        json={"query": "I need a shirt for a 9-10 year old boy under ₹500."},
    )
    assert r1.status_code == 200
    d1 = r1.json()
    sess_id = d1["session_id"]
    assert d1["requirements"]["category"] == "Fashion"
    assert d1["requirements"]["budget_max"] == 500.0

    # Turn 2: "Show me better quality."
    r2 = client.post(
        "/api/v1/ask",
        json={"query": "Show me better quality.", "session_id": sess_id},
    )
    assert r2.status_code == 200
    d2 = r2.json()
    assert d2["session_id"] == sess_id
    assert d2["requirements"]["category"] == "Fashion"

    # Turn 3: "What about black?"
    r3 = client.post(
        "/api/v1/ask",
        json={"query": "What about black?", "session_id": sess_id},
    )
    assert r3.status_code == 200
    d3 = r3.json()
    assert d3["session_id"] == sess_id
    assert d3["requirements"]["category"] == "Fashion"
    assert d3["requirements"]["color"] == "black" or "black" in d3["query"].lower()


def test_scenario_4_budget_change_only():
    """
    TEST 4:
    User: "I need a laptop under ₹50,000."
    Then: "Actually make it ₹60,000."
    Only budget should change. Category remains laptop.
    """
    # Turn 1
    r1 = client.post(
        "/api/v1/ask",
        json={"query": "I need a laptop under ₹50,000."},
    )
    assert r1.status_code == 200
    d1 = r1.json()
    sess_id = d1["session_id"]
    assert d1["requirements"]["product_type"] == "laptop"
    assert d1["requirements"]["budget_max"] == 50000.0

    # Turn 2
    r2 = client.post(
        "/api/v1/ask",
        json={"query": "Actually make it ₹60,000.", "session_id": sess_id},
    )
    assert r2.status_code == 200
    d2 = r2.json()
    assert d2["session_id"] == sess_id
    assert d2["requirements"]["product_type"] == "laptop"
    assert d2["requirements"]["budget_max"] == 60000.0


def test_scenario_5_first_recommendation_retrieval():
    """
    TEST 5:
    User: "I need a laptop under ₹55,000 for coding."
    Then: "Which one did you recommend first?"
    The system must correctly identify the first recommendation from conversation state.
    """
    # Turn 1
    r1 = client.post(
        "/api/v1/ask",
        json={"query": "I need a laptop under ₹55,000 for coding."},
    )
    assert r1.status_code == 200
    d1 = r1.json()
    sess_id = d1["session_id"]
    first_title = d1["best_match"]["name"]

    # Turn 2
    r2 = client.post(
        "/api/v1/ask",
        json={"query": "Which one did you recommend first?", "session_id": sess_id},
    )
    assert r2.status_code == 200
    d2 = r2.json()
    assert d2["session_id"] == sess_id
    assert "first" in d2["answer"].lower()
    # The first recommendation title or snippet should be present in the answer
    first_word = first_title.split()[0]
    assert first_word.lower() in d2["answer"].lower()


def test_api_ask_dealfinder_route_aliases():
    """Validates that POST /api/ask-dealfinder and conversation_id alias work."""
    resp = client.post(
        "/api/ask-dealfinder",
        json={"message": "laptop under 40000", "conversation_id": "test-alias-conv"},
    )
    assert resp.status_code == 200
    data = resp.json()
    assert data["session_id"] == "test-alias-conv"
    assert data["conversation_id"] == "test-alias-conv"
    assert data["answer"]
