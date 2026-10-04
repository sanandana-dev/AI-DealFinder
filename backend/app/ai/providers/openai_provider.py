"""
OpenAI Provider - PERMANENTLY REMOVED FROM DEALFINDER.
This module is preserved as a deprecation stub to prevent accidental resurrection.
"""
from __future__ import annotations

from typing import Any, Dict, List, Optional
from ..base import BaseAIProvider, AIProviderResponse


class OpenAIProvider(BaseAIProvider):
    """
    Deprecated / Removed provider stub.
    Raises RuntimeError on initialization per the zero-OpenAI architectural audit.
    """

    def __init__(
        self,
        model_name: str = "removed",
        api_key: str = "",
        timeout_seconds: float = 12.0,
        base_url: str = "",
    ) -> None:
        raise RuntimeError(
            "OpenAIProvider has been permanently removed from DealFinder per the zero-OpenAI audit. "
            "Use Groq, NVIDIA, Gemini, or OpenRouter instead."
        )

    async def generate(
        self,
        messages: List[Dict[str, str]],
        temperature: float = 0.2,
        response_format: Optional[str] = "json",
    ) -> AIProviderResponse:
        raise RuntimeError("OpenAIProvider is permanently removed.")
