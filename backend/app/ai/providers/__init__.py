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
from .nvidia_provider import NvidiaProvider
from .ollama_provider import OllamaProvider
from .opencode_provider import OpenCodeProvider
from .openrouter_provider import OpenRouterProvider
from .self_hosted_qwen_provider import SelfHostedQwenProvider


def create_provider(
    provider_name: str,
    model_name: Optional[str] = None,
    api_key: str = "",
    timeout_seconds: float = 12.0,
    base_url: Optional[str] = None,
    fallback_model: Optional[str] = None,
) -> BaseAIProvider:
    """Factory creating an AI provider instance based on provider name."""
    norm_name = (provider_name or "").strip().lower()

    if norm_name == "groq":
        return GroqProvider(
            model_name=model_name,
            fallback_model_name=fallback_model,
            api_key=api_key or None,
            timeout_seconds=timeout_seconds,
            base_url=base_url,
        )
    elif norm_name in ("nvidia", "nim"):
        return NvidiaProvider(
            model_name=model_name,
            fallback_model_name=fallback_model,
            api_key=api_key or None,
            timeout_seconds=timeout_seconds,
            base_url=base_url,
        )
    elif norm_name == "openrouter":
        return OpenRouterProvider(
            model_name=model_name,
            api_key=api_key or None,
            timeout_seconds=timeout_seconds,
            base_url=base_url,
        )
    elif norm_name in ("gemini", "google"):
        return GeminiProvider(
            model_name=model_name,
            fallback_model_name=fallback_model,
            api_key=api_key or None,
            timeout_seconds=timeout_seconds,
        )
    elif norm_name == "opencode":
        return OpenCodeProvider(
            model_name=model_name,
            fallback_model_name=fallback_model,
            api_key=api_key or None,
            timeout_seconds=timeout_seconds,
            base_url=base_url,
        )
    elif norm_name in ("openai", "chatgpt"):
        raise RuntimeError(
            "OpenAI provider has been permanently removed from DealFinder. "
            "Please use Groq, NVIDIA, Gemini, or OpenRouter."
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
    elif norm_name in ("self_hosted_qwen", "qwen", "qwen3"):
        return SelfHostedQwenProvider(
            base_url=base_url,
            timeout_seconds=timeout_seconds,
        )
    else:
        return MockAIProvider(
            model_name=model_name or f"unknown-{norm_name}",
            api_key=api_key or "mock-key",
            timeout_seconds=timeout_seconds,
        )


__all__ = [
    "create_provider",
    "GroqProvider",
    "NvidiaProvider",
    "OpenRouterProvider",
    "GeminiProvider",
    "OpenCodeProvider",
    "AnthropicProvider",
    "OllamaProvider",
    "MockAIProvider",
    "SelfHostedQwenProvider",
]
