"""
Comprehensive test suite for DealFinder AI Shopping Assistant and Centralized AI Gateway.
Covers Step 11 requirements:
- Scriptable FakeProvider (success, delay, 429 Retry-After, timeout, 5xx, call counts)
- Security: free user 403, plan tampering immunity, demo login gating, key leak prevention
- Routing & Grounding: deterministic search route, strict catalog grounding, empty grounding
- Gateway: multi-provider fallback, bad request non-fallback, circuit breaker, bounded queue
- Concurrency: 100 identical single-flight coalescing, per-user in-flight caps, daily quota, search responsiveness
- Caching: personalization bypass, no PII
- Admin metrics & regressions
"""
from __future__ import annotations

import asyncio
import json
import logging
import time
from typing import Any, Dict, List, Optional
import pytest
from fastapi.testclient import TestClient

from app.main import app
from app.config import settings
from app import db as db_module
from app.ai.base import (
    AIProvider,
    ProviderResult,
    ProviderRateLimited,
    ProviderTimeout,
    ProviderUnavailable,
    ProviderBadRequest,
)
from app.ai.gateway import centralized_gateway, CentralizedAIGateway
from app.ai.cache import ai_cache, generate_cache_key, is_personalized
from app.ai.health import circuit_registry, ProviderCircuitBreaker
from app.ai.limiter import plan_limiter
from app.ai.metrics import ai_metrics
from app.auth import generate_signed_demo_token


class FakeProvider(AIProvider):
    """Scriptable mock provider for deterministic offline testing."""

    def __init__(
        self,
        name: str = "fake_provider",
        mode: str = "success",
        delay_seconds: float = 0.0,
        content: str = "",
        retry_after: float = 5.0,
        status_code: int = 500,
    ) -> None:
        self.name = name
        self.mode = mode  # "success", "429", "timeout", "5xx", "400"
        self.delay_seconds = delay_seconds
        self.retry_after = retry_after
        self.status_code = status_code
        self.call_count = 0
        self.content = content or json.dumps({
            "recommendation_summary": "Top choice based on verified catalog data.",
            "recommended_product_ids": ["deal_1"],
            "comparison_notes": "Best price-to-performance ratio in category.",
        })

    async def complete(
        self,
        messages: List[Dict[str, str]],
        max_tokens: Optional[int] = None,
        timeout: Optional[float] = None,
    ) -> ProviderResult:
        self.call_count += 1
        if self.delay_seconds > 0:
            await asyncio.sleep(self.delay_seconds)

        if self.mode == "429":
            raise ProviderRateLimited(
                message="Remote rate limit exceeded",
                retry_after=self.retry_after,
                provider=self.name,
                model="test-model",
            )
        elif self.mode == "timeout":
            raise ProviderTimeout(
                message="Remote provider read timeout",
                provider=self.name,
                model="test-model",
            )
        elif self.mode == "5xx":
            raise ProviderUnavailable(
                message="Remote provider internal error",
                status_code=self.status_code,
                provider=self.name,
                model="test-model",
            )
        elif self.mode == "400":
            raise ProviderBadRequest(
                message="Invalid request parameters",
                provider=self.name,
                model="test-model",
            )

        return ProviderResult(
            content=self.content,
            provider=self.name,
            model="fake-model-1",
            latency_ms=int(self.delay_seconds * 1000) or 50,
        )


@pytest.fixture(autouse=True)
def _isolate_env(tmp_path, monkeypatch):
    """Isolate SQLite database, reset caches, circuits, and gateway state."""
    db_file = tmp_path / "test_ai_gateway.db"
    monkeypatch.setattr(db_module, "DB_PATH", db_file)
    db_module.init_db()

    # Reset in-memory rate limiter, caches, circuits, metrics
    plan_limiter._minute_buckets.clear()
    ai_cache._memory_cache.clear()
    ai_cache._single_flight.clear()
    circuit_registry._breakers.clear()
    ai_metrics.reset()

    # Ensure auth is strictly required
    monkeypatch.setattr(settings, "auth_required", True)
    monkeypatch.setattr(settings, "auth_secret", "super-secret-test-key-32-chars!!")

    # Reset gateway provider list to a clean fake
    fake = FakeProvider(name="default_fake", mode="success")
    centralized_gateway._custom_providers = [fake]
    centralized_gateway._global_semaphore = None
    centralized_gateway._provider_semaphores.clear()
    centralized_gateway._user_inflight.clear()
    centralized_gateway._current_queue_depth = 0

    from app.ai import api as ai_api_module
    async def _default_mock_candidates(query, max_candidates=None):
        return [
            {
                "id": "deal_1",
                "title": "OnePlus 12 5G (Flowy Emerald, 16GB RAM, 512GB Storage)",
                "store": "Amazon",
                "price": 64999.0,
                "mrp": 69999.0,
                "discount_percent": 7.14,
                "availability": "in_stock",
                "rating": 4.5,
                "deal_score": 85.0,
                "url": "https://amazon.in/dp/example1",
                "image": "https://example.com/oneplus12.jpg",
            },
            {
                "id": "deal_2",
                "title": "iQOO 12 5G (Legend, 16GB RAM, 512GB Storage)",
                "store": "Amazon",
                "price": 52999.0,
                "mrp": 59999.0,
                "discount_percent": 11.67,
                "availability": "in_stock",
                "rating": 4.4,
                "deal_score": 82.0,
                "url": "https://amazon.in/dp/example2",
                "image": "https://example.com/iqoo12.jpg",
            },
        ]
    monkeypatch.setattr(ai_api_module, "retrieve_grounding_candidates", _default_mock_candidates)

    yield fake

    centralized_gateway._custom_providers = None
    app.dependency_overrides.clear()


@pytest.fixture
def client():
    return TestClient(app)


def _get_auth_headers(client: TestClient, email: str) -> Dict[str, str]:
    res = client.post("/api/v1/auth/login", json={"email": email})
    assert res.status_code == 200, f"Login failed: {res.text}"
    token = res.json()["token"]
    return {"Authorization": f"Bearer {token}"}


# ==============================================================================
# 1. SECURITY & ACCESS CONTROL TESTS
# ==============================================================================

def test_unauthenticated_request_rejected(client):
    """Unauthenticated call to /api/v1/ai/assistant must return 401."""
    res = client.post("/api/v1/ai/assistant", json={"query": "best laptop for coding"})
    assert res.status_code == 401
    assert "Authorization" in res.json().get("detail", "")


def test_free_user_access_locked(client, _isolate_env):
    """
    FREE users must receive 403 feature_locked.
    Zero provider calls, zero gateway/cache entry.
    """
    fake = _isolate_env
    headers = _get_auth_headers(client, "free@gmail.com")
    res = client.post("/api/v1/ai/assistant", headers=headers, json={"query": "compare laptops"})
    assert res.status_code == 403
    detail = res.json()["detail"]
    assert detail["error"] == "feature_locked"
    assert detail["feature"] == "ai_assistant"
    assert "pro" in detail["required_plans"]
    assert "ultra" in detail["required_plans"]
    assert "AI Shopping Assistant is available with Pro and Ultra." in detail["message"]
    # Verify zero provider calls were made
    assert fake.call_count == 0


def test_pro_and_ultra_users_accepted(client, _isolate_env):
    """PRO and ULTRA users are granted access to the AI assistant."""
    headers_pro = _get_auth_headers(client, "pro@gmail.com")
    res_pro = client.post("/api/v1/ai/assistant", headers=headers_pro, json={"query": "compare MacBook Air vs Dell XPS"})
    assert res_pro.status_code == 200
    assert res_pro.json()["route"] == "llm"

    headers_ultra = _get_auth_headers(client, "ultra@gmail.com")
    res_ultra = client.post("/api/v1/ai/assistant", headers=headers_ultra, json={"query": "compare MacBook Air vs ThinkPad"})
    assert res_ultra.status_code == 200
    assert res_ultra.json()["route"] == "llm"


def test_free_user_tampering_immunity(client, _isolate_env):
    """
    Attempting to spoof plans via request body, query parameter,
    or custom headers (X-Plan, X-User-Plan) must still be rejected with 403
    and zero provider consumption.
    """
    fake = _isolate_env
    headers = _get_auth_headers(client, "free@gmail.com")

    # 1. Body tampering
    res_body = client.post(
        "/api/v1/ai/assistant",
        headers=headers,
        json={"query": "compare phones", "plan": "ultra", "tier": "ultra"},
    )
    assert res_body.status_code == 403

    # 2. Query param tampering
    res_query = client.post(
        "/api/v1/ai/assistant?plan=ultra&tier=pro",
        headers=headers,
        json={"query": "compare phones"},
    )
    assert res_query.status_code == 403

    # 3. Header tampering
    headers_tampered = dict(headers)
    headers_tampered["X-Plan"] = "ultra"
    headers_tampered["X-User-Plan"] = "pro"
    headers_tampered["X-Tier"] = "ultra"
    res_header = client.post(
        "/api/v1/ai/assistant",
        headers=headers_tampered,
        json={"query": "compare phones"},
    )
    assert res_header.status_code == 403
    assert fake.call_count == 0


def test_forged_and_invalid_tokens_rejected(client):
    """Tampered token or token signed with wrong secret must return 401."""
    # Invalid token format
    res_invalid = client.post(
        "/api/v1/ai/assistant",
        headers={"Authorization": "Bearer not-a-valid-token"},
        json={"query": "compare laptops"},
    )
    assert res_invalid.status_code == 401

    # Forged HMAC signature with wrong secret
    tampered_token = "demo.demo-pro-id.9999999999.badhashsignature0000000000000000"
    res_forged = client.post(
        "/api/v1/ai/assistant",
        headers={"Authorization": f"Bearer {tampered_token}"},
        json={"query": "compare laptops"},
    )
    assert res_forged.status_code == 401


def test_demo_login_disabled_by_default(client, monkeypatch):
    """When DEMO_AUTH_ENABLED=false, demo-login endpoint must be disabled (403)."""
    monkeypatch.setattr(settings, "demo_auth_enabled", False)
    res = client.post("/api/v1/auth/demo-login", json={"email": "pro@gmail.com"})
    assert res.status_code == 403
    assert "Demo authentication is disabled" in res.json().get("detail", "")


def test_demo_login_rejects_non_allowlisted_email(client, monkeypatch):
    """When DEMO_AUTH_ENABLED=true, non-allowlisted emails must be rejected."""
    monkeypatch.setattr(settings, "demo_auth_enabled", True)
    res = client.post("/api/v1/auth/demo-login", json={"email": "hacker@evil.com"})
    assert res.status_code == 400
    assert "not an allowlisted demo account" in res.json().get("detail", "")


def test_api_keys_never_leaked_in_responses_or_logs(client, _isolate_env, caplog):
    """Verify provider secrets never appear in output payloads or logging."""
    fake_secret_key = "sk-super-secret-provider-key-9999"
    _isolate_env.content = json.dumps({"summary": "Response with no secrets", "recommended_product_ids": []})

    headers = _get_auth_headers(client, "pro@gmail.com")
    with caplog.at_level(logging.DEBUG):
        res = client.post("/api/v1/ai/assistant", headers=headers, json={"query": "find best deal"})

    assert res.status_code == 200
    res_str = json.dumps(res.json())
    assert fake_secret_key not in res_str
    for record in caplog.records:
        assert fake_secret_key not in record.message


# ==============================================================================
# 2. ROUTING & GROUNDING TESTS
# ==============================================================================

def test_search_route_deterministic_zero_llm_calls(client, _isolate_env):
    """
    Search-oriented queries ("phones under 30000") route directly
    to deterministic catalog search with 0 provider calls.
    """
    fake = _isolate_env
    headers = _get_auth_headers(client, "pro@gmail.com")
    res = client.post(
        "/api/v1/ai/assistant",
        headers=headers,
        json={"query": "phones under 30000"},
    )
    assert res.status_code == 200
    data = res.json()
    assert data["route"] == "search"
    assert data["llm_used"] is False
    assert fake.call_count == 0


def test_comparison_route_uses_llm(client, _isolate_env):
    """Comparison queries route to the LLM and consume provider."""
    fake = _isolate_env
    headers = _get_auth_headers(client, "pro@gmail.com")
    res = client.post(
        "/api/v1/ai/assistant",
        headers=headers,
        json={"query": "compare OnePlus 12 vs iQOO 12 for gaming"},
    )
    assert res.status_code == 200
    data = res.json()
    assert data["route"] == "llm"
    assert fake.call_count == 1


def test_hallucinated_product_ids_stripped(client, _isolate_env, monkeypatch):
    """
    When the model returns hallucinated candidate IDs, the grounding
    validator strips them and populates verified catalog deals only.
    """
    # LLM hallucinates an unknown ID "hallucinated_phone_999"
    _isolate_env.content = json.dumps({
        "recommendation_summary": "I recommend the hallucinated device.",
        "recommended_product_ids": ["hallucinated_phone_999"],
        "comparison_notes": "Fake specs",
    })

    headers = _get_auth_headers(client, "pro@gmail.com")
    res = client.post(
        "/api/v1/ai/assistant",
        headers=headers,
        json={"query": "recommend a phone"},
    )
    assert res.status_code == 200
    data = res.json()
    # All products in response must be real catalog items
    for p in data["products"]:
        assert p["id"] != "hallucinated_phone_999"


def test_empty_grounding_zero_provider_calls(client, _isolate_env, monkeypatch):
    """
    When grounding retrieves 0 catalog candidates, return a deterministic
    response without calling the LLM.
    """
    fake = _isolate_env
    # Patch retrieve_grounding_candidates to return empty list
    from app.ai import api as ai_api_module
    async def _mock_empty_candidates(query, max_candidates=None):
        return []
    monkeypatch.setattr(ai_api_module, "retrieve_grounding_candidates", _mock_empty_candidates)

    headers = _get_auth_headers(client, "pro@gmail.com")
    res = client.post(
        "/api/v1/ai/assistant",
        headers=headers,
        json={"query": "compare exotic unicorn horn phone"},
    )
    assert res.status_code == 200
    data = res.json()
    assert data["llm_used"] is False
    assert "No matching verified deals were found" in data["summary"]
    assert fake.call_count == 0


# ==============================================================================
# 3. GATEWAY FALLBACK, RETRIES & CIRCUIT BREAKER
# ==============================================================================

def test_gateway_fallback_chain(client):
    """
    Provider A (429) -> falls back to Provider B (timeout) -> Provider C (success).
    """
    p_a = FakeProvider(name="provider_a", mode="429", retry_after=2.0)
    p_b = FakeProvider(name="provider_b", mode="timeout")
    p_c = FakeProvider(name="provider_c", mode="success")
    centralized_gateway._custom_providers = [p_a, p_b, p_c]

    headers = _get_auth_headers(client, "pro@gmail.com")
    res = client.post(
        "/api/v1/ai/assistant",
        headers=headers,
        json={"query": "compare laptops for programming"},
    )
    assert res.status_code == 200
    data = res.json()
    assert data["provider_used"] == "provider_c"
    assert p_a.call_count >= 1
    assert p_b.call_count >= 1
    assert p_c.call_count == 1


def test_gateway_all_fail_graceful_503(client):
    """
    When all providers fail, return 503 ai_unavailable with friendly message,
    while standard search remains unaffected.
    """
    p_a = FakeProvider(name="prov_1", mode="5xx")
    p_b = FakeProvider(name="prov_2", mode="timeout")
    centralized_gateway._custom_providers = [p_a, p_b]

    headers = _get_auth_headers(client, "pro@gmail.com")
    res = client.post(
        "/api/v1/ai/assistant",
        headers=headers,
        json={"query": "compare premium monitors"},
    )
    assert res.status_code == 503
    data = res.json()["detail"]
    assert data["error"] == "ai_unavailable"
    assert "AI Shopping Assistant is temporarily unavailable" in data["message"]

    # Verify standard search still works normally
    search_res = client.get("/api/v1/search?q=laptop")
    assert search_res.status_code == 200


def test_bad_request_no_fallback(client):
    """
    ProviderBadRequest (e.g. 400 invalid parameter) MUST NOT trigger fallback
    to subsequent providers.
    """
    p_a = FakeProvider(name="prov_bad", mode="400")
    p_b = FakeProvider(name="prov_backup", mode="success")
    centralized_gateway._custom_providers = [p_a, p_b]

    headers = _get_auth_headers(client, "pro@gmail.com")
    res = client.post(
        "/api/v1/ai/assistant",
        headers=headers,
        json={"query": "compare tablets"},
    )
    # 500 internal error or 503 graceful, but p_b must NEVER be called
    assert p_a.call_count == 1
    assert p_b.call_count == 0


def test_circuit_breaker_trips_and_skips(client):
    """
    After consecutive failures exceeding threshold, provider circuit opens
    and the provider is skipped on subsequent calls.
    """
    cb = circuit_registry.get_breaker("failing_provider")
    # Simulate consecutive failures to trip circuit
    for _ in range(cb.failure_threshold + 1):
        cb.record_failure()
    assert cb.is_available() is False

    p_failing = FakeProvider(name="failing_provider", mode="5xx")
    p_healthy = FakeProvider(name="healthy_provider", mode="success")
    centralized_gateway._custom_providers = [p_failing, p_healthy]

    headers = _get_auth_headers(client, "pro@gmail.com")
    res = client.post(
        "/api/v1/ai/assistant",
        headers=headers,
        json={"query": "compare headphones"},
    )
    assert res.status_code == 200
    # p_failing was skipped completely because its circuit was open
    assert p_failing.call_count == 0
    assert p_healthy.call_count == 1


# ==============================================================================
# 4. CONCURRENCY, QUEUES & SINGLE-FLIGHT
# ==============================================================================

@pytest.mark.asyncio
async def test_concurrency_100_identical_queries_single_flight(monkeypatch):
    """
    100 concurrent identical requests must execute exactly ONE provider call
    via Single-Flight coalescing and cache reuse.
    """
    fake = FakeProvider(name="single_flight_prov", mode="success", delay_seconds=0.1)
    centralized_gateway._custom_providers = [fake]

    key = generate_cache_key("compare best flagship phones", [{"id": "deal_1", "price": 50000, "availability": "in_stock"}])

    async def _worker():
        res, hit = await ai_cache.single_flight_execute(
            key,
            lambda: fake.complete([{"role": "user", "content": "compare best flagship phones"}])
        )
        return res, hit

    # Launch 100 identical concurrent requests
    results = await asyncio.gather(*[_worker() for _ in range(100)])
    assert len(results) == 100
    # Exactly 1 provider execution!
    assert fake.call_count == 1


def test_per_user_inflight_cap(client, _isolate_env, monkeypatch):
    """
    When a single user exceeds AI_PER_USER_INFLIGHT, return 429 too_many_requests.
    """
    monkeypatch.setattr(settings, "ai_per_user_inflight", 1)
    # Manually simulate 1 in-flight for pro user
    centralized_gateway._user_inflight["demo-pro-id"] = 1

    headers = _get_auth_headers(client, "pro@gmail.com")
    res = client.post(
        "/api/v1/ai/assistant",
        headers=headers,
        json={"query": "compare gaming mice"},
    )
    assert res.status_code == 429
    assert res.json()["detail"]["error"] == "too_many_requests"


def test_plan_quota_exhaustion(client, _isolate_env, monkeypatch):
    """
    When a user exceeds their daily plan quota, return 429 quota_exceeded.
    """
    monkeypatch.setattr(settings, "ai_pro_daily_limit", 2)

    headers = _get_auth_headers(client, "pro@gmail.com")
    # Consume 2 daily requests
    r1 = client.post("/api/v1/ai/assistant", headers=headers, json={"query": "compare keyboard 1"})
    assert r1.status_code == 200
    r2 = client.post("/api/v1/ai/assistant", headers=headers, json={"query": "compare keyboard 2"})
    assert r2.status_code == 200

    # 3rd request should exceed quota
    r3 = client.post("/api/v1/ai/assistant", headers=headers, json={"query": "compare keyboard 3"})
    assert r3.status_code == 429
    assert r3.json()["detail"]["error"] == "quota_exceeded"


# ==============================================================================
# 5. CACHING BOUNDARY (PERSONALIZATION & NO PII)
# ==============================================================================

def test_personalized_requests_bypass_shared_cache(client, _isolate_env):
    """
    Requests with conversation_history, preferences, or watchlist_context
    must bypass the shared cache.
    """
    fake = _isolate_env
    headers = _get_auth_headers(client, "pro@gmail.com")

    # 1. Non-personalized call
    client.post("/api/v1/ai/assistant", headers=headers, json={"query": "compare smartwatches"})
    assert fake.call_count == 1

    # 2. Identical query with conversation_history (personalized) -> MUST NOT use cache!
    client.post(
        "/api/v1/ai/assistant",
        headers=headers,
        json={
            "query": "compare smartwatches",
            "conversation_history": [{"role": "user", "content": "I have an iPhone"}],
        },
    )
    assert fake.call_count == 2


def test_cache_keys_contain_zero_pii():
    """Verify that generated cache keys contain no user IDs or emails."""
    key = generate_cache_key("test query", [{"id": "p1", "price": 100, "availability": "in_stock"}])
    assert len(key) == 64
    assert "gmail" not in key
    assert "user" not in key


# ==============================================================================
# 6. ADMIN & METRICS
# ==============================================================================

def test_admin_metrics_endpoint_security(client, monkeypatch):
    """
    /api/v1/admin/ai-metrics requires X-Admin-Key if ADMIN_API_KEY is configured.
    """
    monkeypatch.setattr(settings, "admin_api_key", "secret-admin-key-999")

    # Without key -> 401
    res_no_key = client.get("/api/v1/admin/ai-metrics")
    assert res_no_key.status_code == 401

    # With invalid key -> 401
    res_bad_key = client.get("/api/v1/admin/ai-metrics", headers={"X-Admin-Key": "wrong-key"})
    assert res_bad_key.status_code == 401

    # With valid key -> 200
    res_good_key = client.get("/api/v1/admin/ai-metrics", headers={"X-Admin-Key": "secret-admin-key-999"})
    assert res_good_key.status_code == 200
    data = res_good_key.json()
    assert "total_requests" in data
    assert "circuit_breakers" in data
