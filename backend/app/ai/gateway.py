"""
Centralized AI Gateway for DealFinder.
Orchestrates concurrency limiting, bounded queueing, provider fallback chains,
circuit breaking, and graceful degradation.

Preserves backward compatibility for legacy AIGateway callers and test fixtures.
"""
from __future__ import annotations

import asyncio
import logging
import random
import time
from collections import defaultdict
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Tuple

from ..config import settings
from .base import (
    AIProvider,
    ProviderResult,
    ProviderRateLimited,
    ProviderTimeout,
    ProviderUnavailable,
    ProviderBadRequest,
    ProviderAuthError,
    BaseAIProvider,
)
from .health import circuit_registry
from .health_manager import provider_health_manager
from .providers.openai_compat import get_configured_providers
from .router import AIRouter, GatewayResult, repair_and_parse_json

logger = logging.getLogger("dealfinder.ai.gateway")


class GatewayQueueFull(Exception):
    """Raised when the bounded AI queue depth is exceeded."""
    def __init__(self, message: str = "AI request queue is full", retry_after: int = 5) -> None:
        super().__init__(message)
        self.retry_after = retry_after


class GatewayQueueTimeout(Exception):
    """Raised when a request waits in the queue longer than maximum allowed seconds."""
    def __init__(self, message: str = "Timed out waiting in AI queue", retry_after: int = 5) -> None:
        super().__init__(message)
        self.retry_after = retry_after


class UserInflightExceeded(Exception):
    """Raised when a single user exceeds their simultaneous active AI request limit."""
    def __init__(self, message: str = "Too many simultaneous AI requests in flight", retry_after: int = 2) -> None:
        super().__init__(message)
        self.retry_after = retry_after


class GatewayServiceUnavailable(Exception):
    """Raised when all configured providers are unavailable or fail."""
    def __init__(self, message: str = "AI Shopping Assistant is temporarily unavailable. You can still search products normally.") -> None:
        super().__init__(message)


class CentralizedAIGateway:
    """
    Centralized Multi-Provider AI Gateway with:
    - Global and per-provider asyncio.Semaphore concurrency controls
    - Per-user in-flight request capping
    - Bounded queue wait with depth limit
    - Fallback across configured providers
    - Jittered exponential backoff
    - Hard overall request deadline
    """

    def __init__(self, providers: Optional[List[AIProvider]] = None) -> None:
        self._custom_providers = providers
        self._global_semaphore: Optional[asyncio.Semaphore] = None
        self._provider_semaphores: Dict[str, asyncio.Semaphore] = {}
        self._user_inflight: Dict[str, int] = defaultdict(int)
        self._inflight_lock = asyncio.Lock()
        self._current_queue_depth = 0
        self._queue_lock = asyncio.Lock()

    def _get_global_semaphore(self) -> asyncio.Semaphore:
        if self._global_semaphore is None:
            self._global_semaphore = asyncio.Semaphore(
                getattr(settings, "ai_global_concurrency", 10)
            )
        return self._global_semaphore

    def _get_provider_semaphore(self, provider_name: str) -> asyncio.Semaphore:
        p_name = provider_name.lower().strip()
        if p_name not in self._provider_semaphores:
            limit = getattr(settings, f"ai_{p_name}_concurrency", 5)
            self._provider_semaphores[p_name] = asyncio.Semaphore(limit)
        return self._provider_semaphores[p_name]

    def get_active_providers(self, role: Optional[str] = None) -> List[AIProvider]:
        if self._custom_providers is not None:
            return self._custom_providers
        base_providers = get_configured_providers()
        if not role:
            return base_providers

        # Role-based ordering according to verified model registry
        try:
            from .model_registry import model_registry, AIRole
            target_role = None
            for r in AIRole:
                if r.value.lower() == str(role).lower() or r.name.lower() == str(role).lower():
                    target_role = r
                    break
            if target_role:
                models_for_role = model_registry.get_models_for_role(target_role)
                priority_providers = [m.provider for m in models_for_role]
                prov_dict = {p.name: p for p in base_providers}
                ordered: List[AIProvider] = []
                for p_name in priority_providers:
                    if p_name in prov_dict and prov_dict[p_name] not in ordered:
                        role_model = model_registry.get_primary_model(target_role)
                        if role_model and role_model.provider == p_name and hasattr(prov_dict[p_name], "default_model"):
                            prov_dict[p_name].default_model = role_model.model_id
                        ordered.append(prov_dict[p_name])
                for p in base_providers:
                    if p not in ordered:
                        ordered.append(p)
                return ordered
        except Exception as exc:
            logger.debug("[AI Gateway] Role-based provider sort failed: %s", exc)
        return base_providers

    async def execute_with_gateway(
        self,
        user_id: str,
        messages: List[Dict[str, str]],
        max_tokens: Optional[int] = None,
        deadline_seconds: Optional[float] = None,
        role: Optional[str] = "shopping_assistant",
    ) -> Tuple[ProviderResult, int, int]:
        """
        Executes an AI request through the complete gateway pipeline.
        Returns (result, queue_wait_ms, fallback_count).
        """
        deadline = deadline_seconds or getattr(settings, "ai_request_deadline_seconds", 30.0)
        overall_start = time.perf_counter()

        logger.info("[AI Gateway] Request received (user_id=%s, messages_count=%d, role=%s)", user_id, len(messages), role)

        # 1. Per-user in-flight check
        per_user_limit = getattr(settings, "ai_per_user_inflight", 2)
        async with self._inflight_lock:
            if self._user_inflight[user_id] >= per_user_limit:
                raise UserInflightExceeded()
            self._user_inflight[user_id] += 1

        try:
            # 2. Check and enter queue
            max_depth = getattr(settings, "ai_queue_max_depth", 20)
            max_wait = getattr(settings, "ai_queue_max_wait_seconds", 10.0)

            async with self._queue_lock:
                if self._current_queue_depth >= max_depth:
                    raise GatewayQueueFull()
                self._current_queue_depth += 1

            queue_start = time.perf_counter()
            global_sem = self._get_global_semaphore()
            acquired_global = False

            try:
                try:
                    await asyncio.wait_for(global_sem.acquire(), timeout=max_wait)
                    acquired_global = True
                except asyncio.TimeoutError:
                    raise GatewayQueueTimeout()
            finally:
                async with self._queue_lock:
                    self._current_queue_depth = max(0, self._current_queue_depth - 1)

            queue_wait_ms = int((time.perf_counter() - queue_start) * 1000)

            try:
                # 3. Provider selection and fallback chain with role-based routing
                providers = self.get_active_providers(role=role)
                if not providers:
                    order_str = getattr(settings, "ai_provider_order", "nvidia,groq,openrouter,opencode")
                    logger.warning(
                        "[AI Gateway] Zero active AI providers configured. Order requested: '%s'. "
                        "No valid non-empty API keys found in environment or backend/.env.",
                        order_str,
                    )
                    raise GatewayServiceUnavailable(
                        "AI Shopping Assistant is temporarily unavailable. You can still search products normally."
                    )

                prov_names = [p.name for p in providers]
                healthy_names = [p.name for p in providers if circuit_registry.is_available(p.name)]
                logger.info("[AI Gateway] Providers configured for role %s: %d (%s)", role, len(providers), ", ".join(prov_names))
                logger.info("[AI Gateway] Healthy providers: %d (%s)", len(healthy_names), ", ".join(healthy_names) if healthy_names else "none")

                if not healthy_names:
                    logger.warning("[AI Gateway] All %d configured providers have OPEN circuits (cooling down)", len(providers))
                    raise GatewayServiceUnavailable(
                        "AI Shopping Assistant is temporarily cooling down. You can still search products normally."
                    )

                fallback_count = 0
                last_error: Optional[Exception] = None

                for p_idx, provider in enumerate(providers):
                    # Check circuit breaker
                    if not circuit_registry.is_available(provider.name):
                        logger.warning("[AI Gateway] Skipping %s: circuit OPEN (cooling down)", provider.name)
                        fallback_count += 1
                        continue

                    # Per-provider concurrency
                    prov_sem = self._get_provider_semaphore(provider.name)
                    remaining_deadline = deadline - (time.perf_counter() - overall_start)
                    if remaining_deadline <= 0:
                        logger.warning("[AI Gateway] Overall request deadline exceeded before invoking %s", provider.name)
                        raise GatewayServiceUnavailable("Overall AI request deadline exceeded")

                    try:
                        await asyncio.wait_for(prov_sem.acquire(), timeout=min(remaining_deadline, 3.0))
                    except asyncio.TimeoutError:
                        logger.warning("[AI Gateway] Provider %s concurrency full, skipping to fallback", provider.name)
                        fallback_count += 1
                        continue

                    try:
                        logger.info(
                            "[AI Gateway] Selected provider: %s (model: %s, fallback_count: %d)",
                            provider.name,
                            getattr(provider, "default_model", "default"),
                            fallback_count,
                        )

                        # Attempt execution with retries
                        max_retries = getattr(settings, "ai_max_retries_per_provider", 1)
                        for attempt in range(max_retries + 1):
                            time_left = deadline - (time.perf_counter() - overall_start)
                            if time_left <= 0:
                                raise GatewayServiceUnavailable("Overall request deadline exceeded")

                            logger.debug("[AI Gateway] Provider %s request started (attempt %d/%d)", provider.name, attempt + 1, max_retries + 1)
                            try:
                                result = await provider.complete(
                                    messages=messages,
                                    max_tokens=max_tokens or getattr(settings, "ai_max_output_tokens", 800),
                                    timeout=min(time_left, 15.0),
                                )
                                # Success!
                                circuit_registry.record_success(provider.name)
                                result.fallback_used = (fallback_count > 0)
                                result.attempt_count = attempt + 1

                                # Requirement 19: Structured, safe AI logging
                                logger.info(
                                    "[AI]\nProvider: %s\nModel: %s\nRole: %s\nStatus: success\nLatency: %dms",
                                    provider.name,
                                    getattr(provider, "default_model", "unknown"),
                                    role or "shopping_assistant",
                                    result.latency_ms,
                                )

                                if fallback_count > 0:
                                    logger.info("[AI Gateway] Fallback succeeded with provider %s", provider.name)
                                else:
                                    logger.info("[AI Gateway] Provider %s succeeded (latency: %dms)", provider.name, result.latency_ms)
                                return result, queue_wait_ms, fallback_count

                            except ProviderAuthError as exc:
                                # Authentication error (401/403): DO NOT retry invalid credentials!
                                last_error = exc
                                circuit_registry.record_failure(provider.name)
                                logger.warning(
                                    "[AI]\nProvider: %s\nModel: %s\nRole: %s\nStatus: failed\nReason: authentication_error",
                                    provider.name,
                                    getattr(provider, "default_model", "unknown"),
                                    role or "shopping_assistant",
                                )
                                break  # Break to next provider immediately

                            except ProviderBadRequest as exc:
                                # Bad requests (e.g. malformed parameters) MUST NOT trigger fallback or retries
                                last_error = exc
                                logger.error("[AI Gateway] Bad request to provider %s, aborting: %s", provider.name, exc.message)
                                raise

                            except ProviderRateLimited as exc:
                                # 429 Rate limited: Skip retries, immediately fallback
                                last_error = exc
                                circuit_registry.record_failure(provider.name)
                                logger.warning(
                                    "[AI]\nProvider: %s\nModel: %s\nRole: %s\nStatus: failed\nReason: rate_limited",
                                    provider.name,
                                    getattr(provider, "default_model", "unknown"),
                                    role or "shopping_assistant",
                                )
                                break

                            except ProviderTimeout as exc:
                                last_error = exc
                                circuit_registry.record_failure(provider.name)
                                logger.warning(
                                    "[AI]\nProvider: %s\nModel: %s\nRole: %s\nStatus: failed\nReason: timeout",
                                    provider.name,
                                    getattr(provider, "default_model", "unknown"),
                                    role or "shopping_assistant",
                                )
                                if attempt < max_retries:
                                    backoff = (0.2 * (2 ** attempt)) + random.uniform(0.05, 0.2)
                                    logger.debug("[AI Gateway] Retrying %s in %.2fs...", provider.name, backoff)
                                    await asyncio.sleep(backoff)
                                else:
                                    break

                            except ProviderUnavailable as exc:
                                last_error = exc
                                circuit_registry.record_failure(provider.name)
                                logger.warning(
                                    "[AI]\nProvider: %s\nModel: %s\nRole: %s\nStatus: failed\nReason: unavailable",
                                    provider.name,
                                    getattr(provider, "default_model", "unknown"),
                                    role or "shopping_assistant",
                                )
                                if attempt < max_retries:
                                    backoff = (0.2 * (2 ** attempt)) + random.uniform(0.05, 0.2)
                                    logger.debug("[AI Gateway] Retrying %s in %.2fs...", provider.name, backoff)
                                    await asyncio.sleep(backoff)
                                else:
                                    break

                            except Exception as exc:
                                last_error = exc
                                circuit_registry.record_failure(provider.name)
                                logger.warning(
                                    "[AI]\nProvider: %s\nModel: %s\nRole: %s\nStatus: failed\nReason: %s",
                                    provider.name,
                                    getattr(provider, "default_model", "unknown"),
                                    role or "shopping_assistant",
                                    type(exc).__name__,
                                )
                                break

                        # Finished retries for this provider, try fallback
                        fallback_count += 1
                        logger.info("[AI Gateway] Trying fallback provider (current fallback count: %d)", fallback_count)

                    finally:
                        prov_sem.release()

                # All providers failed
                safe_last_err = type(last_error).__name__ if last_error else "none"
                logger.error("[AI Gateway] All providers unavailable or exhausted in fallback chain (last_error=%s)", safe_last_err)
                raise GatewayServiceUnavailable(
                    "AI Shopping Assistant is temporarily unavailable. You can still search products normally."
                )

            finally:
                if acquired_global:
                    global_sem.release()

        finally:
            async with self._inflight_lock:
                self._user_inflight[user_id] = max(0, self._user_inflight[user_id] - 1)


# Global gateway singleton
centralized_gateway = CentralizedAIGateway()


# -------------------------------------------------------------
# Backwards compatibility facade for existing callers & tests
# -------------------------------------------------------------
class AIGateway(AIRouter):
    def __init__(
        self,
        providers: Optional[List[BaseAIProvider]] = None,
        max_retries: Optional[int] = None,
        backoff_base_seconds: float = 0.3,
    ) -> None:
        super().__init__(
            providers=providers,
            max_retries=max_retries,
            backoff_base_seconds=backoff_base_seconds,
            health_manager=provider_health_manager,
        )


ai_gateway = AIGateway()

__all__ = [
    "CentralizedAIGateway",
    "centralized_gateway",
    "AIGateway",
    "ai_gateway",
    "GatewayResult",
    "repair_and_parse_json",
    "GatewayQueueFull",
    "GatewayQueueTimeout",
    "UserInflightExceeded",
    "GatewayServiceUnavailable",
]
