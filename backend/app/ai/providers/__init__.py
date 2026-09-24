"""
Provider registry and factory for DealFinder AI Gateway.
"""
from __future__ import annotations

from typing import Optional

from ..base import BaseAIProvider
from .anthropic_provider import AnthropicProvider
from .gemini_provider import GeminiProvider
from .groq_provider import GroqProvider
from .mock_provider import MockAIProvider
from .ollama_provider import OllamaProvider
from .openai_provider import OpenAIProvider


def create_provider(
    provider_name: str,
    model_name: str,
    api_key: str = "",
    timeout_seconds: float = 12.0,
    base_url: Optional[str] = None,
) -> BaseAIProvider:
    """Factory creating an AI provider instance based on provider name."""
    norm_name = (provider_name or "").strip().lower()

    if norm_name in ("openai", "chatgpt"):
        return OpenAIProvider(
            model_name=model_name or "gpt-4o-mini",
            api_key=api_key,
            timeout_seconds=timeout_seconds,
            base_url=base_url or "https://api.openai.com/v1",
        )
    elif norm_name in ("gemini", "google"):
        return GeminiProvider(
            model_name=model_name or "gemini-1.5-flash",
            api_key=api_key,
            timeout_seconds=timeout_seconds,
        )
    elif norm_name == "groq":
        return GroqProvider(
            model_name=model_name or "llama-3.1-70b-versatile",
            api_key=api_key,
            timeout_seconds=timeout_seconds,
            base_url=base_url or "https://api.groq.com/openai/v1",
        )
    elif norm_name in ("anthropic", "claude"):
        return AnthropicProvider(
            model_name=model_name or "claude-3-5-sonnet-20241022",
            api_key=api_key,
            timeout_seconds=timeout_seconds,
            base_url=base_url or "https://api.anthropic.com/v1",
        )
    elif norm_name in ("ollama", "local"):
        return OllamaProvider(
            model_name=model_name or "llama3.2:latest",
            api_key=api_key,
            timeout_seconds=timeout_seconds,
            base_url=base_url or "http://localhost:11434/v1",
        )
    elif norm_name == "mock":
        return MockAIProvider(
            model_name=model_name or "dealfinder-mock-v1",
            api_key=api_key or "mock-key",
            timeout_seconds=timeout_seconds,
        )
    else:
        # Default fallback to mock provider if unknown
        return MockAIProvider(
            model_name=model_name or f"unknown-{norm_name}",
            api_key=api_key or "mock-key",
            timeout_seconds=timeout_seconds,
        )


__all__ = [
    "create_provider",
    "OpenAIProvider",
    "GeminiProvider",
    "GroqProvider",
    "AnthropicProvider",
    "OllamaProvider",
    "MockAIProvider",
]
