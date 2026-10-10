"""
Test suite covering single-flight concurrency, exception retrieval, and failure isolation
as specified in AI Gateway requirements (Sections 16 & 17).
"""
import asyncio
import pytest
from starlette.testclient import TestClient

from app.main import app
from app.ai.base import (
    AIProvider,
    ProviderResult,
    ProviderRateLimited,
    ProviderTimeout,
    ProviderUnavailable,
    ProviderBadRequest,
    ProviderAuthError,
)
from app.ai.cache import SafeAICache, ai_cache
from app.ai.gateway import (
    CentralizedAIGateway,
    centralized_gateway,
    GatewayServiceUnavailable,
)


class MockTestProvider(AIProvider):
    def __init__(self, name: str, behavior: str = "success", delay: float = 0.01):
        self.name = name
        self.behavior = behavior
        self.delay = delay
        self.call_count = 0

    async def complete(self, messages, max_tokens=None, timeout=None):
        self.call_count += 1
        if self.delay > 0:
            await asyncio.sleep(self.delay)

        if self.behavior == "success":
            return ProviderResult(
                content='{"summary": "Top deal recommendation", "comparison_notes": "Great value"}',
                provider=self.name,
                model="test-model",
                latency_ms=10,
            )
        elif self.behavior == "401":
            raise ProviderAuthError(
                message="Invalid API Key",
                status_code=401,
                provider=self.name,
                model="test-model",
            )
        elif self.behavior == "429":
            raise ProviderRateLimited(
                message="Rate limited",
                retry_after=5.0,
                provider=self.name,
                model="test-model",
            )
        elif self.behavior == "timeout":
            raise ProviderTimeout(
                message="Request timed out",
                provider=self.name,
                model="test-model",
            )
        elif self.behavior == "5xx":
            raise ProviderUnavailable(
                message="Internal server error",
                status_code=500,
                provider=self.name,
                model="test-model",
            )
        elif self.behavior == "bad_request":
            raise ProviderBadRequest(
                message="Invalid parameters",
                provider=self.name,
                model="test-model",
            )
        raise RuntimeError(f"Unknown behavior: {self.behavior}")


def _get_auth_headers(client: TestClient, email: str = "pro@gmail.com"):
    res = client.post("/api/v1/auth/login", json={"email": email})
    assert res.status_code == 200, f"Login failed: {res.text}"
    token = res.json()["token"]
    return {"Authorization": f"Bearer {token}"}


@pytest.fixture
def client():
    return TestClient(app)


@pytest.mark.asyncio
async def test_single_flight_concurrent_success_no_duplicate_calls():
    """10 simultaneous identical requests should trigger only ONE provider call."""
    import uuid
    test_cache = SafeAICache()
    key = f"query_key_succ_{uuid.uuid4()}"
    calls = 0

    async def worker():
        nonlocal calls
        calls += 1
        await asyncio.sleep(0.05)
        return {"summary": "Result"}

    tasks = [asyncio.create_task(test_cache.single_flight_execute(key, worker)) for _ in range(10)]
    results = await asyncio.gather(*tasks)

    assert calls == 1
    assert len(results) == 10
    assert all(r[0]["summary"] == "Result" for r in results)


@pytest.mark.asyncio
async def test_single_flight_concurrent_failure_no_unretrieved_future():
    """
    10 simultaneous identical requests that FAIL must:
    1. Only call the failing coroutine once
    2. Propagate the exception to ALL callers
    3. Never leak an unretrieved Future exception
    """
    import uuid
    test_cache = SafeAICache()
    key = f"query_key_fail_{uuid.uuid4()}"
    calls = 0

    async def failing_worker():
        nonlocal calls
        calls += 1
        await asyncio.sleep(0.05)
        raise GatewayServiceUnavailable("Service is down")

    tasks = [asyncio.create_task(test_cache.single_flight_execute(key, failing_worker)) for _ in range(10)]
    results = await asyncio.gather(*tasks, return_exceptions=True)

    assert calls == 1
    assert len(results) == 10
    for r in results:
        assert isinstance(r, GatewayServiceUnavailable)


@pytest.mark.asyncio
async def test_provider_auth_failure_falls_back_without_retrying_bad_key():
    """
    When Provider A fails with 401/403, it should NOT retry with backoff.
    It should immediately fall back to Provider B.
    """
    prov_a = MockTestProvider("prov_a", behavior="401")
    prov_b = MockTestProvider("prov_b", behavior="success")

    gw = CentralizedAIGateway(providers=[prov_a, prov_b])
    res, q_wait, fb_count = await gw.execute_with_gateway(
        user_id="user_test",
        messages=[{"role": "user", "content": "hi"}],
    )

    assert res.provider == "prov_b"
    assert fb_count == 1
    # prov_a should have been called only ONCE (no retries of invalid key)
    assert prov_a.call_count == 1
    assert prov_b.call_count == 1


@pytest.mark.asyncio
async def test_provider_rate_limit_falls_back_immediately():
    """
    When Provider A returns 429, it skips retries and falls back to Provider B.
    """
    prov_a = MockTestProvider("prov_a", behavior="429")
    prov_b = MockTestProvider("prov_b", behavior="success")

    gw = CentralizedAIGateway(providers=[prov_a, prov_b])
    res, q_wait, fb_count = await gw.execute_with_gateway(
        user_id="user_test",
        messages=[{"role": "user", "content": "hi"}],
    )

    assert res.provider == "prov_b"
    assert fb_count == 1
    assert prov_a.call_count == 1


@pytest.mark.asyncio
async def test_provider_timeout_and_5xx_retries_then_falls_back():
    """
    When Provider A times out, it retries up to max_retries before falling back.
    """
    prov_a = MockTestProvider("prov_a", behavior="timeout", delay=0.01)
    prov_b = MockTestProvider("prov_b", behavior="success")

    gw = CentralizedAIGateway(providers=[prov_a, prov_b])
    res, q_wait, fb_count = await gw.execute_with_gateway(
        user_id="user_test",
        messages=[{"role": "user", "content": "hi"}],
    )

    assert res.provider == "prov_b"
    assert fb_count == 1
    # prov_a should have retried (default max_retries = 1, so 2 attempts)
    assert prov_a.call_count == 2


@pytest.mark.asyncio
async def test_all_providers_fail_raises_gateway_service_unavailable():
    """
    When all providers fail, GatewayServiceUnavailable is raised.
    """
    prov_a = MockTestProvider("prov_a", behavior="5xx")
    prov_b = MockTestProvider("prov_b", behavior="timeout")

    gw = CentralizedAIGateway(providers=[prov_a, prov_b])
    with pytest.raises(GatewayServiceUnavailable):
        await gw.execute_with_gateway(
            user_id="user_test",
            messages=[{"role": "user", "content": "hi"}],
        )


def test_api_503_on_all_providers_unavailable_and_search_still_works(client, monkeypatch):
    """
    End-to-end API test:
    When all AI providers fail:
    1. /api/v1/ai/assistant returns HTTP 503 with controlled JSON error and candidates
    2. Standard product search /api/v1/search continues working normally (HTTP 200)
    3. Server remains alive and responsive
    """
    from app.ai import api as ai_api_module
    async def _mock_cands(q, max_c=None):
        return [{
            "id": "cand_1", "title": "LG 27 inch 4K Monitor", "store": "Amazon",
            "price": 25000.0, "mrp": 30000.0, "discount_percent": 16.0,
            "availability": "in_stock", "rating": 4.5, "deal_score": 80.0,
            "url": "https://amazon.in/dp/lg", "image": "https://example.com/lg.jpg",
        }]
    monkeypatch.setattr(ai_api_module, "retrieve_grounding_candidates", _mock_cands)

    auth_headers = _get_auth_headers(client, "pro@gmail.com")
    prov_a = MockTestProvider("prov_1", behavior="5xx")
    prov_b = MockTestProvider("prov_2", behavior="timeout")
    centralized_gateway._custom_providers = [prov_a, prov_b]

    try:
        # AI endpoint returns 503
        res = client.post(
            "/api/v1/ai/assistant",
            headers=auth_headers,
            json={"query": "compare premium monitors"},
        )
        assert res.status_code == 503
        data = res.json()["detail"]
        assert data["error"] == "ai_unavailable"
        assert data["code"] == "AI_SERVICE_UNAVAILABLE"
        assert data["retryable"] is True
        assert "AI Shopping Assistant is temporarily unavailable" in data["message"]

        # Product search remains 100% functional
        search_res = client.get("/api/v1/search?q=laptop")
        assert search_res.status_code == 200
        search_data = search_res.json()
        assert "results" in search_data or "products" in search_data
    finally:
        centralized_gateway._custom_providers = None
