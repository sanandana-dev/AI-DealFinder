"""
Provider Manager for DealFinder AI.
Initializes and coordinates provider instances according to architectural roles.
"""
from __future__ import annotations

import logging
from typing import Dict, List, Optional

from ..config import settings
from .base import BaseAIProvider
from .providers import (
    GeminiProvider,
    GroqProvider,
    MockAIProvider,
    NvidiaProvider,
    OpenCodeProvider,
    OpenRouterProvider,
    SelfHostedQwenProvider,
    create_provider,
)

logger = logging.getLogger("dealfinder.ai.provider_manager")


class ProviderManager:
    """
    Manages active provider adapters, credentials resolution, and provider role chains.
    """

    def __init__(self) -> None:
        self._providers: Dict[str, BaseAIProvider] = {}

    def get_groq_provider(self) -> GroqProvider:
        return GroqProvider(
            model_name=settings.groq_primary_model,
            fallback_model_name=settings.groq_fallback_model,
            api_key=settings.groq_api_key,
            timeout_seconds=settings.ai_timeout_seconds,
        )

    def get_nvidia_provider(self) -> NvidiaProvider:
        return NvidiaProvider(
            model_name=settings.nvidia_primary_model,
            fallback_model_name=settings.nvidia_fallback_model,
            api_key=settings.nvidia_api_key,
            timeout_seconds=settings.ai_timeout_seconds,
            base_url=settings.nvidia_base_url,
        )

    def get_gemini_provider(self) -> GeminiProvider:
        return GeminiProvider(
            model_name=settings.gemini_primary_model,
            fallback_model_name=settings.gemini_fallback_model,
            api_key=settings.gemini_api_key,
            timeout_seconds=settings.ai_timeout_seconds,
        )

    def get_openrouter_provider(self) -> OpenRouterProvider:
        return OpenRouterProvider(
            model_name=settings.openrouter_primary_model,
            fallback_models=settings.openrouter_fallback_model_list,
            api_key=settings.openrouter_api_key,
            timeout_seconds=settings.ai_timeout_seconds,
            base_url=settings.openrouter_base_url,
        )

    def get_opencode_provider(self) -> OpenCodeProvider:
        return OpenCodeProvider(
            model_name=settings.opencode_primary_model,
            fallback_model_name=settings.opencode_fallback_model,
            api_key=settings.opencode_api_key,
            timeout_seconds=settings.ai_timeout_seconds,
            base_url=settings.opencode_base_url,
        )

    def get_mock_provider(self) -> MockAIProvider:
        return MockAIProvider(
            model_name="dealfinder-mock-v1",
            api_key="mock-key",
            timeout_seconds=settings.ai_timeout_seconds,
        )

    def get_qwen_provider(self) -> SelfHostedQwenProvider:
        """Return the self-hosted Qwen3-8B provider.
        Only participates in chains when SELF_HOSTED_QWEN_ENABLED=true and BASE_URL is set.
        """
        return SelfHostedQwenProvider(
            base_url=str(getattr(settings, "self_hosted_qwen_base_url", "") or "").strip() or None,
            timeout_seconds=float(getattr(settings, "self_hosted_qwen_timeout_seconds", 60)),
            enabled=bool(getattr(settings, "self_hosted_qwen_enabled", False)),
        )

    def build_chain_for_role(self, role: str = "fast") -> List[BaseAIProvider]:
        """
        Build an ordered fallback chain tailored to the request role:
        Primary Providers: NVIDIA -> Groq -> OpenCode -> OpenRouter (with Gemini safety layer)
        + optional self-hosted Qwen3-8B when configured.
        """
        nvidia = self.get_nvidia_provider()
        groq = self.get_groq_provider()
        opencode = self.get_opencode_provider()
        openrouter = self.get_openrouter_provider()
        gemini = self.get_gemini_provider()
        qwen = self.get_qwen_provider()

        if role == "reasoning":
            cloud_chain: List[BaseAIProvider] = [nvidia, groq, opencode, openrouter, gemini]
        elif role == "multimodal":
            cloud_chain = [gemini, nvidia, groq, opencode, openrouter]
        else:  # "fast" / general
            cloud_chain = [groq, nvidia, opencode, openrouter, gemini]

        # Inject Qwen based on its configured role:
        #   - SELF_HOSTED_QWEN_ROLE=primary -> prepend to chain
        #   - SELF_HOSTED_QWEN_ROLE=fallback (default) -> append after cloud providers
        #   - disabled / not configured -> not included
        qwen_role = str(getattr(settings, "self_hosted_qwen_role", "fallback")).strip().lower()
        chain: List[BaseAIProvider] = []
        if qwen.is_configured() and qwen_role == "primary":
            chain = [qwen] + cloud_chain
            logger.info("[ProviderManager] Self-hosted Qwen3-8B configured as PRIMARY provider.")
        elif qwen.is_configured() and qwen_role in ("fallback", ""):
            chain = cloud_chain + [qwen]
            logger.info("[ProviderManager] Self-hosted Qwen3-8B configured as FALLBACK provider.")
        else:
            chain = cloud_chain
            if qwen._enabled and not qwen.is_configured():
                logger.warning(
                    "[ProviderManager] SELF_HOSTED_QWEN_ENABLED=true but BASE_URL is empty – "
                    "Qwen provider excluded from chain."
                )

        # Only include mock provider if test mode is explicitly enabled
        if getattr(settings, "ai_test_mode", False):
            chain.append(self.get_mock_provider())

        return chain


provider_manager = ProviderManager()
