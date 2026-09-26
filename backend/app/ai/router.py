"""
Centralized Multi-Provider AI Router for DealFinder.
Orchestrates intelligent role-based routing:
Groq (Fast) -> NVIDIA (Reasoning) -> Gemini (Multimodal) -> OpenRouter (Multi-Model Safety) -> OpenCode.
Integrates health tracking, circuit breaker, cooldowns, and retries.
"""
from __future__ import annotations

import asyncio
import json
import logging
import re
import time
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional

from ..config import settings
from .base import (
    AIErrorCategory,
    AIProviderException,
    AIProviderResponse,
    BaseAIProvider,
    is_retryable_category,
)
from .health_manager import ProviderStatus, provider_health_manager
from .provider_manager import provider_manager

logger = logging.getLogger("dealfinder.ai.router")


@dataclass
class GatewayResult:
    success: bool
    data: Optional[Dict[str, Any]] = None
    raw_content: Optional[str] = None
    provider_used: Optional[str] = None
    model_used: Optional[str] = None
    latency_ms: int = 0
    fallback_chain_used: List[str] = field(default_factory=list)
    attempts: List[Dict[str, Any]] = field(default_factory=list)
    error_message: Optional[str] = None


def repair_and_parse_json(raw_text: str) -> Optional[Dict[str, Any]]:
    """
    Safely sanitizes and repairs LLM output to extract a valid JSON object.
    Strips markdown code fences, isolates JSON substrings, and fixes common syntax flaws.
    """
    if not raw_text or not raw_text.strip():
        return None

    cleaned = raw_text.strip()

    # 1. Strip markdown code fences (```json ... ``` or ``` ... ```)
    fence_pattern = r"^```(?:json)?\s*([\s\S]*?)\s*```$"
    fence_match = re.search(fence_pattern, cleaned, re.IGNORECASE | re.MULTILINE)
    if fence_match:
        cleaned = fence_match.group(1).strip()

    # 2. Direct JSON parse attempt
    try:
        parsed = json.loads(cleaned)
        if isinstance(parsed, dict):
            return parsed
    except json.JSONDecodeError:
        pass

    # 3. Extract outermost { ... } brace pair
    start_brace = cleaned.find("{")
    end_brace = cleaned.rfind("}")
    if start_brace != -1 and end_brace != -1 and end_brace > start_brace:
        candidate = cleaned[start_brace : end_brace + 1].strip()
        try:
            parsed = json.loads(candidate)
            if isinstance(parsed, dict):
                return parsed
        except json.JSONDecodeError:
            pass

        # 4. Safe heuristic repair: remove trailing commas before closing braces/brackets
        repaired = re.sub(r",\s*([\]}])", r"\1", candidate)
        try:
            parsed = json.loads(repaired)
            if isinstance(parsed, dict):
                return parsed
        except json.JSONDecodeError:
            pass

    return None


class AIRouter:
    """
    Multi-Provider AI Router with intelligent role routing and circuit-breaker fallback.
    """

    def __init__(
        self,
        providers: Optional[List[BaseAIProvider]] = None,
        max_retries: Optional[int] = None,
        backoff_base_seconds: float = 0.3,
        health_manager=None,
    ) -> None:
        self._custom_providers = providers
        self.max_retries = max_retries if max_retries is not None else getattr(settings, "ai_max_retries_per_provider", 1)
        self.backoff_base_seconds = backoff_base_seconds
        self.health_manager = health_manager or provider_health_manager

    def get_providers(self, role: str = "fast") -> List[BaseAIProvider]:
        if self._custom_providers is not None:
            return self._custom_providers
        return provider_manager.build_chain_for_role(role)

    async def generate_response(
        self,
        messages: List[Dict[str, str]],
        model: Optional[str] = None,
        temperature: float = 0.2,
        max_tokens: Optional[int] = None,
        timeout: Optional[float] = None,
        role: str = "fast",
        response_format: Optional[str] = None,
    ) -> AIProviderResponse:
        """
        Normalized internal execution interface.
        Executes request through the intelligent multi-provider fallback chain.
        """
        providers = self.get_providers(role)
        attempts = 0
        overall_start = time.perf_counter()
        last_error: Optional[Exception] = None

        for idx, provider in enumerate(providers):
            provider_label = f"{provider.provider_name}:{provider.model_name}"

            # Check configuration
            if not provider.is_configured():
                logger.debug("[AIRouter] Skipping unconfigured provider %s", provider_label)
                continue

            # Check health & cooldown
            if not self.health_manager.is_available(provider.provider_name, provider.model_name):
                logger.warning(
                    "[AIRouter] Skipping provider %s: currently in COOLDOWN or UNAVAILABLE",
                    provider_label,
                )
                continue

            logger.info("AI request started provider=%s model=%s", provider.provider_name, provider.model_name)

            # Execution loop with retry handling
            for attempt in range(self.max_retries + 1):
                attempts += 1
                try:
                    resp = await provider.generate(
                        messages=messages,
                        temperature=temperature,
                        response_format=response_format,
                    )

                    # Validate non-empty response
                    if not resp.content or not resp.content.strip():
                        raise AIProviderException(
                            "Empty response received from provider.",
                            category=AIErrorCategory.INVALID_RESPONSE,
                            status_code=200,
                            provider=provider.provider_name,
                            model=provider.model_name,
                            retryable=True,
                        )

                    # Record success in health tracker
                    self.health_manager.record_success(
                        provider=provider.provider_name,
                        model=provider.model_name,
                        latency_ms=resp.latency_ms,
                    )

                    is_fallback = idx > 0 or getattr(resp, "fallback_used", False)
                    resp.fallback_used = is_fallback
                    resp.attempt_count = attempts

                    logger.info(
                        "AI response generated provider=%s latency=%.2fs fallback_used=%s",
                        resp.provider_name,
                        resp.latency_ms / 1000.0,
                        is_fallback,
                    )

                    return resp

                except AIProviderException as exc:
                    last_error = exc
                    cooldown_sec = getattr(settings, "ai_provider_cooldown_seconds", 60.0)

                    # Record failure in health manager
                    self.health_manager.record_failure(
                        provider=provider.provider_name,
                        model=provider.model_name,
                        category=exc.category,
                        status_code=exc.status_code,
                        error_msg=exc.message,
                        cooldown_seconds=cooldown_sec,
                    )

                    logger.warning(
                        "AI provider failed provider=%s model=%s error=%s (HTTP %s): %s",
                        provider.provider_name,
                        provider.model_name,
                        exc.category.value,
                        exc.status_code,
                        exc.message,
                    )

                    # Non-retryable errors (401/403 auth, 404 not found, 429 rate limit)
                    # Auth error: provider is permanently unavailable -> break to next provider
                    if exc.category in (AIErrorCategory.AUTH_ERROR, AIErrorCategory.PERMISSION_ERROR):
                        break

                    # 404: model not found -> break to fallback provider immediately
                    if exc.status_code == 404 or exc.category == AIErrorCategory.NOT_FOUND:
                        break

                    # 429: rate limit -> placed in cooldown -> break to next provider immediately
                    if exc.status_code == 429 or exc.category == AIErrorCategory.RATE_LIMIT:
                        break

                    # Retryable errors (timeout, 5xx, network, invalid empty response)
                    if exc.retryable and attempt < self.max_retries:
                        backoff = self.backoff_base_seconds * (2 ** attempt)
                        logger.debug("[AIRouter] Retrying %s after %.2fs...", provider_label, backoff)
                        await asyncio.sleep(backoff)
                        continue
                    else:
                        break

                except Exception as exc:
                    last_error = exc
                    logger.error("[AIRouter] Unexpected error on %s: %s", provider_label, exc, exc_info=True)
                    break

            if idx < len(providers) - 1:
                next_p = providers[idx + 1]
                logger.info("Trying fallback provider=%s model=%s", next_p.provider_name, next_p.model_name)

        # All providers failed
        total_latency = int((time.perf_counter() - overall_start) * 1000)
        logger.error(
            "[AIRouter] All configured AI providers failed. Total latency: %.2fs",
            total_latency / 1000.0,
        )
        raise AIProviderException(
            "AI service temporarily unavailable. Please try again.",
            category=AIErrorCategory.UNAVAILABLE,
            provider="router",
            model="none",
            retryable=False,
        ) from last_error

    async def execute_chat(
        self,
        messages: List[Dict[str, str]],
        temperature: float = 0.2,
        response_format: Optional[str] = "json",
        query_context: str = "",
        products_count: int = 0,
        role: str = "fast",
    ) -> GatewayResult:
        """
        Executes request for Ask DealFinder and returns a structured GatewayResult.
        Provides backward compatibility with the existing AIGateway interface.
        """
        overall_start = time.perf_counter()
        attempts_log: List[Dict[str, Any]] = []
        fallback_chain_used: List[str] = []

        providers = self.get_providers(role)

        for idx, provider in enumerate(providers):
            provider_label = f"{provider.provider_name}:{provider.model_name}"
            fallback_chain_used.append(provider_label)

            # Skip unconfigured providers
            if not provider.is_configured():
                attempts_log.append({
                    "provider": provider.provider_name,
                    "model": provider.model_name,
                    "status": "SKIPPED_NOT_CONFIGURED",
                    "reason": "Missing or unconfigured credentials",
                    "latency_ms": 0,
                })
                continue

            # Skip providers in cooldown
            if not self.health_manager.is_available(provider.provider_name, provider.model_name):
                attempts_log.append({
                    "provider": provider.provider_name,
                    "model": provider.model_name,
                    "status": "SKIPPED_COOLDOWN",
                    "reason": "Circuit breaker cooldown active",
                    "latency_ms": 0,
                })
                continue

            logger.info("AI request started provider=%s model=%s", provider.provider_name, provider.model_name)

            for attempt in range(self.max_retries + 1):
                try:
                    resp = await provider.generate(
                        messages=messages,
                        temperature=temperature,
                        response_format=response_format,
                    )

                    # Validate JSON structure if requested
                    parsed_json: Optional[Dict[str, Any]] = None
                    if response_format == "json":
                        parsed_json = repair_and_parse_json(resp.content)
                        if parsed_json is None:
                            raise AIProviderException(
                                "Output failed JSON structure validation.",
                                category=AIErrorCategory.INVALID_RESPONSE,
                                status_code=200,
                                provider=provider.provider_name,
                                model=provider.model_name,
                                retryable=True,
                            )

                    # Record success in health manager
                    self.health_manager.record_success(
                        provider=provider.provider_name,
                        model=provider.model_name,
                        latency_ms=resp.latency_ms,
                    )

                    total_latency = int((time.perf_counter() - overall_start) * 1000)
                    is_fallback = idx > 0 or getattr(resp, "fallback_used", False)

                    attempts_log.append({
                        "provider": provider.provider_name,
                        "model": provider.model_name,
                        "status": "SUCCESS",
                        "status_code": 200,
                        "latency_ms": resp.latency_ms,
                    })

                    logger.info(
                        "AI response generated provider=%s latency=%.2fs fallback_used=%s",
                        resp.provider_name,
                        resp.latency_ms / 1000.0,
                        is_fallback,
                    )

                    return GatewayResult(
                        success=True,
                        data=parsed_json,
                        raw_content=resp.content,
                        provider_used=provider.provider_name,
                        model_used=provider.model_name,
                        latency_ms=total_latency,
                        fallback_chain_used=fallback_chain_used,
                        attempts=attempts_log,
                    )

                except AIProviderException as exc:
                    cooldown_sec = getattr(settings, "ai_provider_cooldown_seconds", 60.0)
                    self.health_manager.record_failure(
                        provider=provider.provider_name,
                        model=provider.model_name,
                        category=exc.category,
                        status_code=exc.status_code,
                        error_msg=exc.message,
                        cooldown_seconds=cooldown_sec,
                    )

                    attempts_log.append({
                        "provider": provider.provider_name,
                        "model": provider.model_name,
                        "status": "ERROR",
                        "status_code": exc.status_code,
                        "category": exc.category.value,
                        "message": exc.message,
                        "retryable": exc.retryable,
                    })

                    logger.warning(
                        "AI provider failed provider=%s model=%s error=%s (HTTP %s): %s",
                        provider.provider_name,
                        provider.model_name,
                        exc.category.value,
                        exc.status_code,
                        exc.message,
                    )

                    # Break immediately for auth, not found, or rate limit
                    if exc.category in (AIErrorCategory.AUTH_ERROR, AIErrorCategory.PERMISSION_ERROR) or exc.status_code in (401, 403, 404, 429):
                        break

                    if exc.retryable and attempt < self.max_retries:
                        backoff = self.backoff_base_seconds * (2 ** attempt)
                        await asyncio.sleep(backoff)
                        continue
                    else:
                        break

                except Exception as exc:
                    attempts_log.append({
                        "provider": provider.provider_name,
                        "model": provider.model_name,
                        "status": "UNEXPECTED_EXCEPTION",
                        "message": str(exc),
                        "retryable": False,
                    })
                    logger.error("[AIRouter] Unexpected error on %s: %s", provider_label, exc, exc_info=True)
                    break

            if idx < len(providers) - 1:
                next_p = providers[idx + 1]
                logger.info("Trying fallback provider=%s model=%s", next_p.provider_name, next_p.model_name)

        # All providers exhausted
        total_latency = int((time.perf_counter() - overall_start) * 1000)
        logger.error(
            "[AskDealFinder] All AI providers exhausted for query=\"%s\". Total providers attempted=%d, latency=%.2fs",
            query_context,
            len(fallback_chain_used),
            total_latency / 1000.0,
        )

        return GatewayResult(
            success=False,
            data=None,
            raw_content=None,
            provider_used=None,
            model_used=None,
            latency_ms=total_latency,
            fallback_chain_used=fallback_chain_used,
            attempts=attempts_log,
            error_message="AI service temporarily unavailable. Please try again.",
        )


# Global singleton instance
ai_router = AIRouter()
