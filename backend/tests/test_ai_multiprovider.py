"""
Comprehensive multi-provider architecture tests for DealFinder AI Gateway & Router.
Verifies all 12 required failure/fallback scenarios:
1. Groq success
2. Groq 404 -> NVIDIA fallback
3. Groq 429 -> NVIDIA fallback
4. NVIDIA timeout -> Gemini fallback
5. Gemini failure -> OpenRouter fallback
6. OpenRouter model 1 failure -> model 2
7. All providers unavailable
8. Invalid API key (401/403 -> UNAVAILABLE, no repeated retry)
9. Empty AI response -> Retry then fallback
10. Provider cooldown (skips provider while in cooldown)
11. Provider recovery (probe request restores HEALTHY status)
12. Mock provider only allowed when AI_TEST_MODE=true
"""
from __future__ import annotations

import json
import time
from typing import Any, Dict, List, Optional
import pytest

from app.config import settings
from app.ai.base import (
    AIErrorCategory,
    AIProviderException,
    AIProviderResponse,
    BaseAIProvider,
)
from app.ai.health_manager import ProviderHealthManager, ProviderStatus
from app.ai.router import AIRouter, GatewayResult
from app.ai.providers.groq_provider import GroqProvider
from app.ai.providers.nvidia_provider import NvidiaProvider
from app.ai.providers.gemini_provider import GeminiProvider
from app.ai.providers.openrouter_provider import OpenRouterProvider
from app.ai.providers.opencode_provider import OpenCodeProvider
from app.ai.providers.mock_provider import MockAIProvider


class StubProvider(BaseAIProvider):
    """Configurable stub provider for deterministic unit testing."""

    def __init__(
        self,
        provider_name: str,
        model_name: str,
        configured: bool = True,
        status_code: int = 200,
        content: str = '{"summary": "Valid test response", "best_match": "Test Deal"}',
        latency_ms: int = 150,
        empty_content: bool = False,
    ) -> None:
        super().__init__(provider_name, model_name, api_key="test-key" if configured else "")
        self._is_configured = configured
        self.status_code = status_code
        self.content = "" if empty_content else content
        self.latency_ms = latency_ms
        self.call_count = 0

    def is_configured(self) -> bool:
        return self._is_configured

    async def generate(
        self,
        messages: List[Dict[str, str]],
        temperature: float = 0.2,
        response_format: Optional[str] = "json",
    ) -> AIProviderResponse:
        self.call_count += 1

        if self.status_code == 401:
            raise AIProviderException("Unauthorized API key", AIErrorCategory.AUTH_ERROR, 401, self.provider_name, self.model_name, retryable=False)
        elif self.status_code == 403:
            raise AIProviderException("Forbidden quota", AIErrorCategory.PERMISSION_ERROR, 403, self.provider_name, self.model_name, retryable=False)
        elif self.status_code == 404:
            raise AIProviderException("Model not found", AIErrorCategory.NOT_FOUND, 404, self.provider_name, self.model_name, retryable=False)
        elif self.status_code == 408:
            raise AIProviderException("Request timeout", AIErrorCategory.TIMEOUT, 408, self.provider_name, self.model_name, retryable=True)
        elif self.status_code == 429:
            raise AIProviderException("Rate limit exceeded", AIErrorCategory.RATE_LIMIT, 429, self.provider_name, self.model_name, retryable=False)
        elif self.status_code >= 500:
            raise AIProviderException("Server internal error", AIErrorCategory.SERVER_ERROR, self.status_code, self.provider_name, self.model_name, retryable=True)

        return AIProviderResponse(
            content=self.content,
            provider_name=self.provider_name,
            model_name=self.model_name,
            latency_ms=self.latency_ms,
            raw_response={"test": True},
        )


# ---------------------------------------------------------------------------
# Test 1: Groq success
# ---------------------------------------------------------------------------
@pytest.mark.asyncio
async def test_scenario_1_groq_success():
    health = ProviderHealthManager()
    groq = StubProvider("groq", "llama-3.3-70b-versatile")
    nvidia = StubProvider("nvidia", "meta/llama-3.3-70b-instruct")

    router = AIRouter(providers=[groq, nvidia], max_retries=1, health_manager=health)
    res = await router.execute_chat([{"role": "user", "content": "Find gaming laptop"}])

    assert res.success is True
    assert res.provider_used == "groq"
    assert res.model_used == "llama-3.3-70b-versatile"
    assert res.data["best_match"] == "Test Deal"
    assert groq.call_count == 1
    assert nvidia.call_count == 0  # Did not need to call NVIDIA


# ---------------------------------------------------------------------------
# Test 2: Groq 404 -> NVIDIA fallback
# ---------------------------------------------------------------------------
@pytest.mark.asyncio
async def test_scenario_2_groq_404_nvidia_fallback():
    health = ProviderHealthManager()
    groq = StubProvider("groq", "llama-3.3-70b-versatile", status_code=404)
    nvidia = StubProvider("nvidia", "meta/llama-3.3-70b-instruct", status_code=200)

    router = AIRouter(providers=[groq, nvidia], max_retries=1, health_manager=health)
    res = await router.execute_chat([{"role": "user", "content": "Find gaming laptop"}])

    assert res.success is True
    assert res.provider_used == "nvidia"
    assert groq.call_count == 1  # 404 is not retried on same model
    assert nvidia.call_count == 1


# ---------------------------------------------------------------------------
# Test 3: Groq 429 -> NVIDIA fallback
# ---------------------------------------------------------------------------
@pytest.mark.asyncio
async def test_scenario_3_groq_429_nvidia_fallback():
    health = ProviderHealthManager()
    groq = StubProvider("groq", "llama-3.3-70b-versatile", status_code=429)
    nvidia = StubProvider("nvidia", "meta/llama-3.3-70b-instruct", status_code=200)

    router = AIRouter(providers=[groq, nvidia], max_retries=1, health_manager=health)
    res = await router.execute_chat([{"role": "user", "content": "Find phone"}])

    assert res.success is True
    assert res.provider_used == "nvidia"
    assert groq.call_count == 1  # 429 should immediately failover without retrying Groq
    assert nvidia.call_count == 1
    # Check that groq is now in cooldown in health manager
    assert health.is_available("groq", "llama-3.3-70b-versatile") is False


# ---------------------------------------------------------------------------
# Test 4: NVIDIA timeout -> Gemini fallback
# ---------------------------------------------------------------------------
@pytest.mark.asyncio
async def test_scenario_4_nvidia_timeout_gemini_fallback():
    health = ProviderHealthManager()
    nvidia = StubProvider("nvidia", "meta/llama-3.3-70b-instruct", status_code=408)
    gemini = StubProvider("gemini", "gemini-2.5-flash", status_code=200)

    # 1 retry for timeout, then fallback to gemini
    router = AIRouter(providers=[nvidia, gemini], max_retries=1, backoff_base_seconds=0.01, health_manager=health)
    res = await router.execute_chat([{"role": "user", "content": "Compare deals"}])

    assert res.success is True
    assert res.provider_used == "gemini"
    assert nvidia.call_count == 2  # initial attempt + 1 retry
    assert gemini.call_count == 1


# ---------------------------------------------------------------------------
# Test 5: Gemini failure -> OpenRouter fallback
# ---------------------------------------------------------------------------
@pytest.mark.asyncio
async def test_scenario_5_gemini_failure_openrouter_fallback():
    health = ProviderHealthManager()
    gemini = StubProvider("gemini", "gemini-2.5-flash", status_code=500)
    openrouter = StubProvider("openrouter", "meta-llama/llama-3.3-70b-instruct", status_code=200)

    router = AIRouter(providers=[gemini, openrouter], max_retries=1, backoff_base_seconds=0.01, health_manager=health)
    res = await router.execute_chat([{"role": "user", "content": "Analyze deals"}])

    assert res.success is True
    assert res.provider_used == "openrouter"
    assert openrouter.call_count == 1


# ---------------------------------------------------------------------------
# Test 6: OpenRouter model 1 failure -> model 2
# ---------------------------------------------------------------------------
@pytest.mark.asyncio
async def test_scenario_6_openrouter_multimodel_failover(monkeypatch):
    openrouter = OpenRouterProvider(
        model_name="primary-fail-model",
        fallback_models=["fallback-success-model"],
        api_key="valid-openrouter-key",
    )

    call_records = []

    async def _mock_single(target_model, messages, **kwargs):
        call_records.append(target_model)
        if target_model == "primary-fail-model":
            raise AIProviderException(
                "Model unavailable",
                category=AIErrorCategory.NOT_FOUND,
                status_code=404,
                provider="openrouter",
                model=target_model,
            )
        return AIProviderResponse(
            content='{"summary": "OpenRouter Fallback Success", "best_match": "Item"}',
            provider_name="openrouter",
            model_name=target_model,
            latency_ms=120,
        )

    monkeypatch.setattr(openrouter, "_execute_single", _mock_single)

    resp = await openrouter.generate([{"role": "user", "content": "Find deal"}])
    assert resp.model_name == "fallback-success-model"
    assert resp.fallback_used is True
    assert call_records == ["primary-fail-model", "fallback-success-model"]


# ---------------------------------------------------------------------------
# Test 7: All providers unavailable
# ---------------------------------------------------------------------------
@pytest.mark.asyncio
async def test_scenario_7_all_providers_unavailable():
    health = ProviderHealthManager()
    p1 = StubProvider("groq", "m1", status_code=500)
    p2 = StubProvider("nvidia", "m2", status_code=502)

    router = AIRouter(providers=[p1, p2], max_retries=0, health_manager=health)
    res = await router.execute_chat([{"role": "user", "content": "Search query"}])

    assert res.success is False
    assert res.provider_used is None
    assert "temporarily unavailable" in res.error_message


# ---------------------------------------------------------------------------
# Test 8: Invalid API key (401/403) -> Mark unavailable, do not retry
# ---------------------------------------------------------------------------
@pytest.mark.asyncio
async def test_scenario_8_invalid_api_key_no_repeated_retries():
    health = ProviderHealthManager()
    groq_bad_key = StubProvider("groq", "llama", status_code=401)
    nvidia_good = StubProvider("nvidia", "meta", status_code=200)

    router = AIRouter(providers=[groq_bad_key, nvidia_good], max_retries=2, health_manager=health)
    res = await router.execute_chat([{"role": "user", "content": "Hi"}])

    assert res.success is True
    assert res.provider_used == "nvidia"
    assert groq_bad_key.call_count == 1  # Exactly 1 call, NEVER retried despite max_retries=2!
    # Status should be marked UNAVAILABLE in health manager
    status = health.get_status("groq", "llama")
    assert status["status"] == ProviderStatus.UNAVAILABLE.value


# ---------------------------------------------------------------------------
# Test 9: Empty AI response -> Retry once then fallback
# ---------------------------------------------------------------------------
@pytest.mark.asyncio
async def test_scenario_9_empty_response_retry_and_fallback():
    health = ProviderHealthManager()
    empty_p = StubProvider("groq", "llama", empty_content=True)
    fallback_p = StubProvider("nvidia", "meta", status_code=200)

    router = AIRouter(providers=[empty_p, fallback_p], max_retries=1, backoff_base_seconds=0.01, health_manager=health)
    res = await router.execute_chat([{"role": "user", "content": "Hi"}])

    assert res.success is True
    assert res.provider_used == "nvidia"
    assert empty_p.call_count == 2  # Attempted initial + 1 retry on empty response
    assert fallback_p.call_count == 1


# ---------------------------------------------------------------------------
# Test 10: Provider cooldown
# ---------------------------------------------------------------------------
def test_scenario_10_provider_cooldown():
    health = ProviderHealthManager()
    assert health.is_available("gemini", "gemini-2.5-flash") is True

    # Record 429 rate limit error
    health.record_failure("gemini", "gemini-2.5-flash", category=AIErrorCategory.RATE_LIMIT, status_code=429, cooldown_seconds=60.0)

    # Immediately in cooldown
    assert health.is_available("gemini", "gemini-2.5-flash") is False
    record = health.get_status("gemini", "gemini-2.5-flash")
    assert record["status"] == ProviderStatus.COOLDOWN.value


# ---------------------------------------------------------------------------
# Test 11: Provider recovery after cooldown
# ---------------------------------------------------------------------------
def test_scenario_11_provider_recovery():
    health = ProviderHealthManager()
    # Trigger cooldown with short 0.1s expiry
    health.record_failure("groq", "llama-3.3-70b-versatile", category=AIErrorCategory.RATE_LIMIT, status_code=429, cooldown_seconds=0.05)

    assert health.is_available("groq", "llama-3.3-70b-versatile") is False

    # Wait for cooldown duration to elapse
    time.sleep(0.06)

    # First check after cooldown should allow a PROBING attempt
    assert health.is_available("groq", "llama-3.3-70b-versatile") is True
    record = health.get_status("groq", "llama-3.3-70b-versatile")
    assert record["status"] == ProviderStatus.PROBING.value

    # Simulate successful probe request
    health.record_success("groq", "llama-3.3-70b-versatile", latency_ms=100)

    # Status should now be fully recovered to HEALTHY
    recovered = health.get_status("groq", "llama-3.3-70b-versatile")
    assert recovered["status"] == ProviderStatus.HEALTHY.value
    assert recovered["consecutive_failures"] == 0


# ---------------------------------------------------------------------------
# Test 12: Mock provider only allowed when AI_TEST_MODE=true
# ---------------------------------------------------------------------------
@pytest.mark.asyncio
async def test_scenario_12_mock_provider_gated_by_ai_test_mode(monkeypatch):
    mock = MockAIProvider(model_name="dealfinder-mock-v1")

    # Production mode: AI_TEST_MODE=False
    monkeypatch.setattr(settings, "ai_test_mode", False)
    assert mock.is_configured() is False
    with pytest.raises(AIProviderException) as exc_info:
        await mock.generate([{"role": "user", "content": "hi"}])
    assert exc_info.value.status_code == 403
    assert "AI_TEST_MODE=false" in exc_info.value.message

    # Test mode: AI_TEST_MODE=True
    monkeypatch.setattr(settings, "ai_test_mode", True)
    assert mock.is_configured() is True
    resp = await mock.generate([{"role": "user", "content": "hi"}])
    assert resp.provider_name == "mock"
    assert resp.content != ""
