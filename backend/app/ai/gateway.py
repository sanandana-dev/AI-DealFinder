"""
Centralized Multi-Provider AI Gateway for DealFinder.
Orchestrates Primary -> Fallback 1 -> Fallback 2 -> Fallback 3 failover chain,
retry backoff, JSON sanitization, and structured observability logging.
"""
from __future__ import annotations

import asyncio
import json
import logging
import re
import time
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Tuple

from ..config import settings
from .base import (
    AIErrorCategory,
    AIProviderException,
    AIProviderResponse,
    BaseAIProvider,
    is_retryable_category,
)
from .providers import create_provider

logger = logging.getLogger("dealfinder.ai.gateway")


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


class AIGateway:
    """
    Fault-tolerant AI Gateway that orchestrates multi-provider execution.
    """

    def __init__(
        self,
        providers: Optional[List[BaseAIProvider]] = None,
        max_retries: int = 1,
        backoff_base_seconds: float = 0.4,
    ) -> None:
        self.max_retries = max_retries
        self.backoff_base_seconds = backoff_base_seconds

        if providers is not None:
            self.providers = providers
        else:
            self.providers = self._build_default_chain()

    def _resolve_api_key(self, provider_name: str) -> str:
        """Resolve API keys from application settings without exposing them."""
        norm = (provider_name or "").lower()
        if norm == "openai":
            return settings.openai_api_key
        elif norm == "gemini":
            return settings.gemini_api_key
        elif norm == "groq":
            return settings.groq_api_key
        elif norm == "anthropic":
            return settings.anthropic_api_key
        elif norm == "ollama":
            return ""
        elif norm == "mock":
            return "mock-key"
        return ""

    def _build_default_chain(self) -> List[BaseAIProvider]:
        """Build the 4-tier provider failover chain from system configuration."""
        chain_specs: List[Tuple[str, str]] = [
            (settings.primary_ai_provider, settings.primary_ai_model),
            (settings.fallback_ai_provider_1, settings.fallback_ai_model_1),
            (settings.fallback_ai_provider_2, settings.fallback_ai_model_2),
            (settings.fallback_ai_provider_3, settings.fallback_ai_model_3),
        ]

        chain: List[BaseAIProvider] = []
        for prov_name, model_name in chain_specs:
            if not prov_name:
                continue
            key = self._resolve_api_key(prov_name)
            provider = create_provider(
                provider_name=prov_name,
                model_name=model_name,
                api_key=key,
                timeout_seconds=settings.ai_timeout_seconds,
                base_url=settings.ollama_base_url if prov_name == "ollama" else None,
            )
            chain.append(provider)

        # Guarantee at least the mock provider exists in chain for offline safety
        if not any(p.provider_name == "mock" for p in chain):
            chain.append(create_provider("mock", "dealfinder-mock-v1", "mock-key"))

        return chain

    async def execute_chat(
        self,
        messages: List[Dict[str, str]],
        temperature: float = 0.2,
        response_format: Optional[str] = "json",
        query_context: str = "",
        products_count: int = 0,
    ) -> GatewayResult:
        """
        Execute request through the provider chain until a provider succeeds
        or all fallbacks are exhausted.
        """
        overall_start = time.perf_counter()
        attempts: List[Dict[str, Any]] = []
        fallback_chain: List[str] = []

        for idx, provider in enumerate(self.providers):
            provider_label = f"{provider.provider_name}:{provider.model_name}"
            fallback_chain.append(provider_label)

            # Check if provider is configured with credentials (except mock/ollama which don't require external keys)
            if not provider.is_configured():
                attempts.append({
                    "provider": provider.provider_name,
                    "model": provider.model_name,
                    "status": "SKIPPED_NOT_CONFIGURED",
                    "reason": "Missing API Key",
                    "latency_ms": 0,
                })
                logger.debug("[AIGateway] Skipping %s: No API key configured", provider_label)
                continue

            # Attempt provider execution with retry backoff for retryable errors
            for attempt in range(self.max_retries + 1):
                try:
                    logger.debug("[AIGateway] Trying provider %s (attempt %d/%d)...", provider_label, attempt + 1, self.max_retries + 1)
                    resp: AIProviderResponse = await provider.generate(
                        messages=messages,
                        temperature=temperature,
                        response_format=response_format,
                    )

                    # Validate and parse JSON response if requested
                    parsed_json: Optional[Dict[str, Any]] = None
                    if response_format == "json":
                        parsed_json = repair_and_parse_json(resp.content)
                        if parsed_json is None:
                            # Invalid JSON received -> attempt 1 prompt retry or fail to next provider
                            raise AIProviderException(
                                "Output failed JSON structure validation.",
                                category=AIErrorCategory.INVALID_RESPONSE,
                                status_code=200,
                                provider=provider.provider_name,
                                model=provider.model_name,
                                retryable=False,
                            )

                    total_latency = int((time.perf_counter() - overall_start) * 1000)
                    attempts.append({
                        "provider": provider.provider_name,
                        "model": provider.model_name,
                        "status": "SUCCESS",
                        "status_code": 200,
                        "latency_ms": resp.latency_ms,
                    })

                    # Observability log
                    is_fallback = idx > 0
                    logger.info(
                        "[AskDealFinder] query=\"%s\" products_found=%d primary_provider=%s provider_selected=%s model_selected=%s latency=%.2fs fallback_used=%s status=200",
                        query_context,
                        products_count,
                        f"{self.providers[0].provider_name}:{self.providers[0].model_name}",
                        provider.provider_name,
                        provider.model_name,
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
                        fallback_chain_used=fallback_chain,
                        attempts=attempts,
                    )

                except AIProviderException as exc:
                    attempts.append({
                        "provider": provider.provider_name,
                        "model": provider.model_name,
                        "status": "ERROR",
                        "status_code": exc.status_code,
                        "category": exc.category.value,
                        "message": exc.message,
                        "retryable": exc.retryable,
                    })

                    logger.warning(
                        "[AskDealFinder] Provider %s failed with %s (HTTP %s): %s",
                        provider_label,
                        exc.category.value,
                        exc.status_code,
                        exc.message,
                    )

                    # Only retry if error category is retryable and attempts remain
                    if exc.retryable and attempt < self.max_retries:
                        backoff = self.backoff_base_seconds * (2 ** attempt)
                        logger.debug("[AIGateway] Backing off %.2fs before retry on %s...", backoff, provider_label)
                        await asyncio.sleep(backoff)
                        continue
                    else:
                        # Break retry loop and proceed to next provider in fallback chain
                        break

                except Exception as exc:
                    attempts.append({
                        "provider": provider.provider_name,
                        "model": provider.model_name,
                        "status": "UNEXPECTED_EXCEPTION",
                        "category": "INTERNAL",
                        "message": str(exc),
                        "retryable": False,
                    })
                    logger.error("[AIGateway] Unexpected error on %s: %s", provider_label, exc, exc_info=True)
                    break

        # All providers in chain failed
        total_latency = int((time.perf_counter() - overall_start) * 1000)
        logger.error(
            "[AskDealFinder] All AI providers exhausted for query=\"%s\". Total providers attempted=%d, latency=%.2fs",
            query_context,
            len(fallback_chain),
            total_latency / 1000.0,
        )

        return GatewayResult(
            success=False,
            data=None,
            raw_content=None,
            provider_used=None,
            model_used=None,
            latency_ms=total_latency,
            fallback_chain_used=fallback_chain,
            attempts=attempts,
            error_message="All configured AI providers temporarily failed or are unavailable.",
        )


# Global gateway instance
ai_gateway = AIGateway()
