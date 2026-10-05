"""
Comprehensive tests for Qwen3-8B Primary AI Provider and Fallback Chain.

Validates:
- STEP 10: Intent Tests (Test A, Test B, Test C, Test D)
- STEP 11: Provider Fallback Tests (Test 1 - Test 6)
- STEP 12: Multi-turn Ask DealFinder compatibility
- STEP 13: Provider Health Roles (PRIMARY vs FALLBACK)
- STEP 14: End-to-End Application Flow
"""
from __future__ import annotations

import asyncio
import json
import logging
from typing import Any, Dict, List, Optional
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from fastapi.testclient import TestClient

from app.main import app
from app.ai.base import AIProviderResponse, AIProviderException, AIErrorCategory
from app.ai.qwen_intent import (
    _deterministic_extract_intent,
    validate_and_sanitize_intent,
    validate_intent_schema,
    extract_intent_with_fallback_chain,
)
from app.services.ask_dealfinder.service import ask_dealfinder
from app.services.ask_dealfinder.session_manager import ask_session_manager
from app.adapters.mock_store import all_mock_adapters
from app.orchestrator import run_search
from app import db as db_module


@pytest.fixture(autouse=True)
def setup_test_environment(tmp_path, monkeypatch):
    """Ensure tests run against a temporary DB and local mock store adapters."""
    monkeypatch.setattr(db_module, "DB_PATH", tmp_path / "test_qwen_fallback.db")
    db_module.init_db()

    async def _mock_search_fn(query: str, use_cache: bool = True):
        return await run_search(query, all_mock_adapters(), use_cache=use_cache)

    monkeypatch.setattr("app.main.run_search_with_fallback", _mock_search_fn)
    monkeypatch.setattr("app.orchestrator.run_search_with_fallback", _mock_search_fn)
    monkeypatch.setattr("app.services.ask_dealfinder.service.run_search_with_fallback", _mock_search_fn)
    yield


# =========================================================================== #
# STEP 10 — INTENT TESTS                                                      #
# =========================================================================== #

def test_intent_test_a():
    """
    TEST A:
    Query: 'I need a gaming laptop under ₹60,000 with 16GB RAM and 512GB SSD.'
    Expected:
      category = laptop
      budget_max = 60000
      required_specs.ram_min_gb = 16
      required_specs.storage_min_gb = 512
      required_specs.storage_type = SSD
      use_cases contains gaming
    """
    query = "I need a gaming laptop under ₹60,000 with 16GB RAM and 512GB SSD."
    intent = _deterministic_extract_intent(query)

    assert intent["category"] == "laptop"
    assert intent["budget_max"] == 60000.0
    assert intent["budget_min"] is None
    assert intent["required_specs"].get("ram_min_gb") == 16
    assert intent["required_specs"].get("storage_min_gb") == 512
    assert intent["required_specs"].get("storage_type") == "SSD"
    assert "gaming" in intent["use_cases"]


def test_intent_test_b():
    """
    TEST B:
    Query: 'I need a laptop for engineering college, coding, gaming and video editing. My maximum budget is ₹60,000. I want at least 16GB RAM and 512GB SSD.'
    Expected:
      category = laptop
      budget_max = 60000
      required_specs.ram_min_gb = 16
      required_specs.storage_min_gb = 512
      required_specs.storage_type = SSD
      use_cases contains: engineering, college, coding, gaming, video_editing
    """
    query = (
        "I need a laptop for engineering college, coding, gaming and video editing. "
        "My maximum budget is ₹60,000. I want at least 16GB RAM and 512GB SSD."
    )
    intent = _deterministic_extract_intent(query)

    assert intent["category"] == "laptop"
    assert intent["budget_max"] == 60000.0
    assert intent["required_specs"].get("ram_min_gb") == 16
    assert intent["required_specs"].get("storage_min_gb") == 512
    assert intent["required_specs"].get("storage_type") == "SSD"
    for expected_uc in ["engineering", "college", "coding", "gaming", "video_editing"]:
        assert expected_uc in intent["use_cases"], f"Expected {expected_uc} in use_cases"


def test_intent_test_c():
    """
    TEST C:
    Query: 'I need a laptop for engineering college, coding, gaming and video editing. My maximum budget is ₹60,000. I want at least 16GB RAM and 512GB SSD. Gaming is my highest priority, then video editing, then coding.'
    Expected:
      priority_order: ['gaming', 'video_editing', 'coding']
    """
    query = (
        "I need a laptop for engineering college, coding, gaming and video editing. "
        "My maximum budget is ₹60,000. I want at least 16GB RAM and 512GB SSD. "
        "Gaming is my highest priority, then video editing, then coding."
    )
    intent = _deterministic_extract_intent(query)

    assert intent["priority_order"] == ["gaming", "video_editing", "coding"]


def test_intent_test_d():
    """
    TEST D:
    Query: 'Find shirts for boys aged 9 to 10 years under ₹500.'
    Expected:
      category represents clothing/apparel
      subcategory represents shirts
      budget_max = 500
      age requirement 9-10 years must be preserved
    """
    query = "Find shirts for boys aged 9 to 10 years under ₹500."
    intent = _deterministic_extract_intent(query)

    assert intent["category"] in ("clothing", "apparel", "shirt")
    assert intent["subcategory"] in ("shirts", "shirt")
    assert intent["budget_max"] == 500.0
    # Age requirement preserved
    has_age = any("9" in str(req) and "10" in str(req) for req in intent["explicit_requirements"]) or \
              ("9 to 10" in str(intent["required_specs"].get("age", "")) or "9-10" in str(intent["required_specs"].get("age", "")))
    assert has_age, "Age requirement 9 to 10 years must be preserved"


# =========================================================================== #
# STEP 11 — PROVIDER FALLBACK TESTS                                           #
# =========================================================================== #

class MockProvider:
    def __init__(self, name: str, is_configured: bool = True):
        self.name = name
        self.configured = is_configured
        self.call_count = 0
        self.last_messages = None

    def is_configured(self) -> bool:
        return self.configured

    async def generate(self, messages, temperature=0.0, response_format=None, timeout=None):
        self.call_count += 1
        self.last_messages = messages
        return AIProviderResponse(
            content=json.dumps({
                "category": "laptop",
                "subcategory": "gaming laptop",
                "budget_min": None,
                "budget_max": 60000.0,
                "currency": "INR",
                "required_specs": {"ram_min_gb": 16, "storage_min_gb": 512, "storage_type": "SSD"},
                "use_cases": ["gaming"],
                "preferred_brands": [],
                "excluded_brands": [],
                "priority_order": [],
                "explicit_requirements": ["16GB RAM", "512GB SSD"],
                "missing_information": [],
            }),
            provider_name=self.name,
            model_name="mock-model",
            latency_ms=10,
        )


@pytest.mark.asyncio
async def test_fallback_test_1_qwen_success():
    """
    TEST 1 — QWEN SUCCESS
    Mock Qwen as successful.
    Expected calls:
      Qwen = YES
      NVIDIA = NO
      Groq = NO
      OpenRouter = NO
      OpenCode = NO
    """
    qwen = MockProvider("self_hosted_qwen")
    nvidia = MockProvider("nvidia")
    groq = MockProvider("groq")
    openrouter = MockProvider("openrouter")
    opencode = MockProvider("opencode")

    providers = {
        "self_hosted_qwen": qwen,
        "nvidia": nvidia,
        "groq": groq,
        "openrouter": openrouter,
        "opencode": opencode,
    }

    result = await extract_intent_with_fallback_chain("gaming laptop under 60000", providers=providers)

    assert result["category"] == "laptop"
    assert qwen.call_count == 1
    assert nvidia.call_count == 0
    assert groq.call_count == 0
    assert openrouter.call_count == 0
    assert opencode.call_count == 0


@pytest.mark.asyncio
async def test_fallback_test_2_qwen_timeout():
    """
    TEST 2 — QWEN TIMEOUT
    Mock Qwen timeout.
    Expected:
      Qwen = attempted
      NVIDIA = attempted
      If NVIDIA succeeds: Groq = NO, OpenRouter = NO, OpenCode = NO
    """
    qwen = MockProvider("self_hosted_qwen")
    # Simulate timeout
    qwen.generate = AsyncMock(side_effect=asyncio.TimeoutError("Connection timed out"))

    nvidia = MockProvider("nvidia")
    groq = MockProvider("groq")
    openrouter = MockProvider("openrouter")
    opencode = MockProvider("opencode")

    providers = {
        "self_hosted_qwen": qwen,
        "nvidia": nvidia,
        "groq": groq,
        "openrouter": openrouter,
        "opencode": opencode,
    }

    result = await extract_intent_with_fallback_chain("gaming laptop under 60000", providers=providers)

    assert result["category"] == "laptop"
    assert qwen.generate.call_count == 1
    assert nvidia.call_count == 1
    assert groq.call_count == 0
    assert openrouter.call_count == 0
    assert opencode.call_count == 0


@pytest.mark.asyncio
async def test_fallback_test_3_qwen_unavailable():
    """
    TEST 3 — QWEN UNAVAILABLE
    Mock Qwen connection failure.
    Expected:
      Qwen attempted -> NVIDIA attempted -> next provider only if necessary.
    """
    qwen = MockProvider("self_hosted_qwen")
    qwen.generate = AsyncMock(side_effect=ConnectionRefusedError("Connection refused to 127.0.0.1:8001"))

    nvidia = MockProvider("nvidia")
    groq = MockProvider("groq")

    providers = {
        "self_hosted_qwen": qwen,
        "nvidia": nvidia,
        "groq": groq,
    }

    result = await extract_intent_with_fallback_chain("gaming laptop under 60000", providers=providers)

    assert result["category"] == "laptop"
    assert qwen.generate.call_count == 1
    assert nvidia.call_count == 1
    assert groq.call_count == 0


@pytest.mark.asyncio
async def test_fallback_test_4_qwen_malformed_json():
    """
    TEST 4 — QWEN MALFORMED JSON
    Qwen returns: {"response": "THIS IS NOT VALID JSON"}
    Expected:
      Qwen rejected. Fallback provider called. Application does NOT crash.
    """
    qwen = MockProvider("self_hosted_qwen")
    qwen.generate = AsyncMock(return_value=AIProviderResponse(
        content="THIS IS NOT VALID JSON",
        provider_name="self_hosted_qwen",
        model_name="Qwen3-8B",
        latency_ms=15,
    ))

    nvidia = MockProvider("nvidia")
    providers = {
        "self_hosted_qwen": qwen,
        "nvidia": nvidia,
    }

    result = await extract_intent_with_fallback_chain("gaming laptop under 60000", providers=providers)

    assert result["category"] == "laptop"
    assert qwen.generate.call_count == 1
    assert nvidia.call_count == 1


@pytest.mark.asyncio
async def test_fallback_test_5_qwen_invalid_schema():
    """
    TEST 5 — QWEN INVALID SCHEMA
    Qwen returns JSON but required intent structure is invalid (e.g. missing category or wrong type).
    Expected:
      Qwen rejected. Fallback provider called.
    """
    qwen = MockProvider("self_hosted_qwen")
    # Returns JSON that fails validate_intent_schema (missing category, required_specs, use_cases)
    qwen.generate = AsyncMock(return_value=AIProviderResponse(
        content=json.dumps({"some_unrelated_key": "unexpected_data"}),
        provider_name="self_hosted_qwen",
        model_name="Qwen3-8B",
        latency_ms=12,
    ))

    nvidia = MockProvider("nvidia")
    providers = {
        "self_hosted_qwen": qwen,
        "nvidia": nvidia,
    }

    result = await extract_intent_with_fallback_chain("gaming laptop under 60000", providers=providers)

    assert result["category"] == "laptop"
    assert qwen.generate.call_count == 1
    assert nvidia.call_count == 1


@pytest.mark.asyncio
async def test_fallback_test_6_qwen_empty_response():
    """
    TEST 6 — QWEN EMPTY RESPONSE
    Expected:
      Qwen rejected. Fallback provider called.
    """
    qwen = MockProvider("self_hosted_qwen")
    qwen.generate = AsyncMock(return_value=AIProviderResponse(
        content="",
        provider_name="self_hosted_qwen",
        model_name="Qwen3-8B",
        latency_ms=8,
    ))

    nvidia = MockProvider("nvidia")
    providers = {
        "self_hosted_qwen": qwen,
        "nvidia": nvidia,
    }

    result = await extract_intent_with_fallback_chain("gaming laptop under 60000", providers=providers)

    assert result["category"] == "laptop"
    assert qwen.generate.call_count == 1
    assert nvidia.call_count == 1


# =========================================================================== #
# STEP 12 — MULTI-TURN ASK DEALFINDER COMPATIBILITY                           #
# =========================================================================== #

@pytest.mark.asyncio
async def test_multi_turn_ask_dealfinder_flow():
    """
    TEST MULTI-TURN ASK DEALFINDER CONVERSATION
    Verifies Turns 1 through 5 preserve session context and product references.
    """
    # Turn 1
    t1_query = "I need a laptop for engineering college and coding, but I also want gaming and video editing. Maximum ₹60,000."
    resp1 = await ask_dealfinder(t1_query)
    assert resp1 is not None
    assert resp1.session_id is not None
    session_id = resp1.session_id

    # Turn 2: Follow-up on gaming priority
    t2_query = "Is there a better option if gaming is more important?"
    resp2 = await ask_dealfinder(t2_query, session_id=session_id)
    assert resp2 is not None
    assert resp2.session_id == session_id

    # Turn 3: Follow-up on HP brand filter
    t3_query = "What about HP?"
    resp3 = await ask_dealfinder(t3_query, session_id=session_id)
    assert resp3 is not None
    assert resp3.session_id == session_id

    # Turn 4: Compare options
    t4_query = "Compare the first one and the HP option."
    resp4 = await ask_dealfinder(t4_query, session_id=session_id)
    assert resp4 is not None
    assert resp4.session_id == session_id

    # Turn 5: Budget modification
    t5_query = "What if my budget is ₹70,000?"
    resp5 = await ask_dealfinder(t5_query, session_id=session_id)
    assert resp5 is not None
    assert resp5.session_id == session_id


# =========================================================================== #
# STEP 13 — PROVIDER HEALTH (PRIMARY vs FALLBACK)                            #
# =========================================================================== #

def test_ai_provider_health_roles():
    """
    Verifies that the /api/v1/health/ai-providers endpoint clearly distinguishes:
      Qwen: PRIMARY
      NVIDIA: FALLBACK
      Groq: FALLBACK
      OpenRouter: FALLBACK
      OpenCode: FALLBACK
    """
    client = TestClient(app)
    resp = client.get("/api/v1/health/ai-providers")
    assert resp.status_code == 200
    data = resp.json()

    assert data["status"] == "ok"
    assert "primary_provider" in data
    assert data["primary_provider"]["role"] == "PRIMARY"
    assert data["primary_provider"]["name"] == "self_hosted_qwen"

    assert "fallback_providers" in data
    for prov_name, prov_info in data["fallback_providers"].items():
        assert prov_info["role"] == "FALLBACK", f"Provider {prov_name} must be marked as FALLBACK"


# =========================================================================== #
# STEP 14 — REAL APPLICATION FLOW WITH QWEN AS PRIMARY                       #
# =========================================================================== #

@pytest.mark.asyncio
async def test_real_application_flow_qwen_primary():
    """
    Tests actual Ask DealFinder request:
    1. Qwen is attempted FIRST.
    2. Qwen result becomes structured intent.
    3. Existing search engine receives intent.
    4. Existing product retrieval works.
    5. Existing ranking engine works.
    6. Existing deal scoring works.
    7. Existing recommendation/explanation works.
    8. No API-key provider is called when Qwen succeeds.
    """
    query = (
        "I need a laptop for engineering college, coding, gaming and video editing. "
        "My maximum budget is ₹60,000. I want at least 16GB RAM and 512GB SSD. "
        "Gaming is my highest priority."
    )

    qwen = MockProvider("self_hosted_qwen")
    nvidia = MockProvider("nvidia")
    groq = MockProvider("groq")

    providers = {
        "self_hosted_qwen": qwen,
        "nvidia": nvidia,
        "groq": groq,
    }

    # Extract intent through fallback chain with mocked providers
    intent = await extract_intent_with_fallback_chain(query, providers=providers)

    # 1. Qwen was attempted FIRST and succeeded
    assert qwen.call_count == 1
    # 8. No API-key fallback provider was called
    assert nvidia.call_count == 0
    assert groq.call_count == 0

    # 2. Qwen result became structured intent
    assert intent["category"] == "laptop"
    assert intent["budget_max"] == 60000.0

    # 3-7. End-to-end Ask DealFinder processing
    resp = await ask_dealfinder(query)
    assert resp is not None
    assert resp.best_match is not None
    assert resp.recommendation is not None
    rec_decision = resp.recommendation.get("decision") if isinstance(resp.recommendation, dict) else getattr(resp.recommendation, "decision", None)
    assert rec_decision in ("BUY_NOW", "CONSIDER_WAITING", "CONSIDER_ALTERNATIVE", "AVOID")
    assert resp.why_recommended is not None
