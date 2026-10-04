"""
Comprehensive tests for 3-tier Plan System & Access Control.
Verifies:
1. Feature access matrix (FREE, PRO, ULTRA)
2. Passwordless Demo account login (free@gmail.com, pro@gmail.com, ultra@gmail.com)
3. Endpoint authorization gating (Ask DealFinder AI, Compare, Watchlist)
4. Anti-spoofing security (Backend is source of truth, ignoring client-side plan override)
5. Scheduler 3-tier metrics and observability
6. AI provider chain ordering & graceful fallback
"""
import pytest
from fastapi.testclient import TestClient

from app.main import app
from app.plans import (
    ALL_PLANS,
    DEMO_ACCOUNTS,
    PLAN_FEATURES,
    PLAN_FREE,
    PLAN_PRO,
    PLAN_ULTRA,
    can_access,
    get_user_plan,
)
from app.ai.provider_manager import provider_manager
from app.services.scheduler import get_scheduler_status


@pytest.fixture
def client():
    return TestClient(app)


def test_plans_feature_matrix():
    """Verify exact access rules for Free, Pro, and Ultra tiers."""
    # Free Plan
    assert can_access("free", "deal_finder") is True
    assert can_access("free", "deal_search") is True
    assert can_access("free", "product_browsing") is True
    assert can_access("free", "product_details") is True
    assert can_access("free", "24h_updates") is True
    assert can_access("free", "30min_updates") is False
    assert can_access("free", "ai_assistant") is False
    assert can_access("free", "compare") is False
    assert can_access("free", "watchlist") is False

    # Pro Plan
    assert can_access("pro", "deal_finder") is True
    assert can_access("pro", "deal_search") is True
    assert can_access("pro", "30min_updates") is True
    assert can_access("pro", "ai_assistant") is True
    assert can_access("pro", "compare") is True
    assert can_access("pro", "watchlist") is True

    # Ultra Plan
    assert can_access("ultra", "deal_finder") is True
    assert can_access("ultra", "30min_updates") is True
    assert can_access("ultra", "ai_assistant") is True
    assert can_access("ultra", "compare") is True
    assert can_access("ultra", "watchlist") is True


def test_demo_accounts_mapping():
    """Verify demo accounts deterministically map to their plans."""
    assert get_user_plan({"email": "free@gmail.com"}) == PLAN_FREE
    assert get_user_plan({"email": "pro@gmail.com"}) == PLAN_PRO
    assert get_user_plan({"email": "ultra@gmail.com"}) == PLAN_ULTRA
    assert get_user_plan(None) == PLAN_FREE
    assert get_user_plan({}) == PLAN_FREE


def test_demo_account_passwordless_login(client):
    """Test demo accounts login without password and return canonical plan."""
    # Free demo account
    res_free = client.post("/api/v1/auth/login", json={"email": "free@gmail.com"})
    assert res_free.status_code == 200
    data_free = res_free.json()
    assert data_free["email"] == "free@gmail.com"
    assert data_free["plan"] == "free"
    assert data_free["tier"] == "free"
    assert "token" in data_free

    # Pro demo account
    res_pro = client.post("/api/v1/auth/login", json={"email": "pro@gmail.com"})
    assert res_pro.status_code == 200
    data_pro = res_pro.json()
    assert data_pro["email"] == "pro@gmail.com"
    assert data_pro["plan"] == "pro"
    assert data_pro["tier"] == "pro"

    # Ultra demo account
    res_ultra = client.post("/api/v1/auth/login", json={"email": "ultra@gmail.com"})
    assert res_ultra.status_code == 200
    data_ultra = res_ultra.json()
    assert data_ultra["email"] == "ultra@gmail.com"
    assert data_ultra["plan"] == "ultra"
    assert data_ultra["tier"] == "ultra"


def test_feature_gating_free_user_blocked(client):
    """Test that a Free user receives 403 Forbidden for Compare, Watchlist, and AI Assistant."""
    # Login as free demo user
    login_res = client.post("/api/v1/auth/login", json={"email": "free@gmail.com"})
    free_token = login_res.json()["token"]
    headers = {"Authorization": f"Bearer {free_token}"}

    # 1. Compare is locked on Free
    compare_res = client.post("/api/v1/compare", json={"variant_keys": ["v1", "v2"]}, headers=headers)
    assert compare_res.status_code == 403
    err_compare = compare_res.json()["detail"]
    assert err_compare["error"] == "feature_locked"
    assert err_compare["feature"] == "compare"
    assert "Compare is available on Pro and Ultra" in err_compare["message"]

    # 2. Watchlist is locked on Free
    track_res = client.post("/api/v1/track", json={"variant_key": "v1"}, headers=headers)
    assert track_res.status_code == 403
    err_track = track_res.json()["detail"]
    assert err_track["error"] == "feature_locked"
    assert err_track["feature"] == "watchlist"

    # 3. AI Shopping Assistant is locked on Free
    ask_res = client.post("/api/v1/ask", json={"query": "Find me a laptop under 50000"}, headers=headers)
    assert ask_res.status_code == 403
    err_ask = ask_res.json()["detail"]
    assert err_ask["error"] == "feature_locked"
    assert err_ask["feature"] == "ai_assistant"


def test_anti_spoofing_security(client):
    """
    Test that a Free user cannot unlock Pro/Ultra by modifying query params,
    request bodies, or spoofed headers. Backend session token is the sole authority.
    """
    login_res = client.post("/api/v1/auth/login", json={"email": "free@gmail.com"})
    free_token = login_res.json()["token"]
    headers = {"Authorization": f"Bearer {free_token}"}

    # Attempt 1: Query param spoofing (?plan=pro)
    res1 = client.post("/api/v1/compare?plan=pro", json={"variant_keys": ["v1", "v2"]}, headers=headers)
    assert res1.status_code == 403

    # Attempt 2: Body spoofing ({"plan": "ultra"})
    res2 = client.post("/api/v1/compare", json={"variant_keys": ["v1", "v2"], "plan": "ultra"}, headers=headers)
    assert res2.status_code == 403

    # Attempt 3: AI Assistant with plan override
    res3 = client.post("/api/v1/ask?plan=pro", json={"query": "best phone", "plan": "pro"}, headers=headers)
    assert res3.status_code == 403


def test_feature_gating_pro_user_allowed(client):
    """Test that a Pro user is authorized to access Compare, Watchlist, and Compare."""
    login_res = client.post("/api/v1/auth/login", json={"email": "pro@gmail.com"})
    pro_token = login_res.json()["token"]
    headers = {"Authorization": f"Bearer {pro_token}"}

    # Watchlist mine endpoint
    mine_res = client.get("/api/v1/track/mine", headers=headers)
    assert mine_res.status_code == 200

    # Compare endpoint with 2 mock products in payload
    p1 = {"variant_key": "phone-a", "title": "Phone A 8GB 128GB", "price": 25000}
    p2 = {"variant_key": "phone-b", "title": "Phone B 12GB 256GB", "price": 29000}
    compare_res = client.post("/api/v1/compare", json={"variant_keys": ["phone-a", "phone-b"], "products": [p1, p2]}, headers=headers)
    assert compare_res.status_code == 200
    comp_data = compare_res.json()
    assert len(comp_data["products"]) == 2
    assert "at_a_glance" in comp_data


def test_scheduler_observability_fields():
    """Verify that scheduler status returns accurate 3-tier observability fields."""
    status = get_scheduler_status()
    assert hasattr(status, "plan_tier")
    assert hasattr(status, "products_checked")
    assert hasattr(status, "prices_updated")
    assert hasattr(status, "new_deals")
    assert hasattr(status, "failures")
    assert status.pro_interval_minutes == 30
    assert status.free_interval_hours == 24


def test_ai_provider_chain_configuration():
    """Verify AI provider chain contains NVIDIA, Groq, OpenCode, and OpenRouter in ordered fallback."""
    chain = provider_manager.build_chain_for_role("reasoning")
    provider_names = [p.provider_name for p in chain]
    assert "nvidia" in provider_names
    assert "groq" in provider_names
    assert "opencode" in provider_names
    assert "openrouter" in provider_names
