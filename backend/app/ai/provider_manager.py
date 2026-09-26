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

    def build_chain_for_role(self, role: str = "fast") -> List[BaseAIProvider]:
        """
        Build an ordered fallback chain tailored to the request role:
        - "fast" (default for Ask DealFinder): Groq -> NVIDIA -> Gemini -> OpenRouter -> OpenCode
        - "reasoning": NVIDIA -> Groq -> Gemini -> OpenRouter -> OpenCode
        - "multimodal": Gemini -> Groq -> NVIDIA -> OpenRouter -> OpenCode
        """
        groq = self.get_groq_provider()
        nvidia = self.get_nvidia_provider()
        gemini = self.get_gemini_provider()
        openrouter = self.get_openrouter_provider()
        opencode = self.get_opencode_provider()

        chain: List[BaseAIProvider] = []
        if role == "reasoning":
            chain = [nvidia, groq, gemini, openrouter, opencode]
        elif role == "multimodal":
            chain = [gemini, groq, nvidia, openrouter, opencode]
        else:  # "fast" / general
            chain = [groq, nvidia, gemini, openrouter, opencode]

        # Only include mock provider if test mode is explicitly enabled
        if getattr(settings, "ai_test_mode", False):
            chain.append(self.get_mock_provider())

        return chain


provider_manager = ProviderManager()
