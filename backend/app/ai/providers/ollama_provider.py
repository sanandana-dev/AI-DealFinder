"""
Ollama / Local LLM Provider implementation for DealFinder AI Gateway.
"""
from __future__ import annotations

import json
import logging
import time
from typing import Any, Dict, List, Optional

import httpx

from ..base import (
    AIErrorCategory,
    AIProviderException,
    AIProviderResponse,
    BaseAIProvider,
    classify_http_status,
)

logger = logging.getLogger("dealfinder.ai.ollama")


class OllamaProvider(BaseAIProvider):
    def __init__(
        self,
        model_name: str = "llama3.2:latest",
        api_key: str = "",
        timeout_seconds: float = 20.0,
        base_url: str = "http://localhost:11434/v1",
    ) -> None:
        super().__init__("ollama", model_name, api_key or "local-ollama", timeout_seconds)
        self.base_url = base_url.rstrip("/")

    def is_configured(self) -> bool:
        # Ollama does not strictly require an API key
        return True

    async def generate(
        self,
        messages: List[Dict[str, str]],
        temperature: float = 0.2,
        response_format: Optional[str] = "json",
    ) -> AIProviderResponse:
        start_time = time.perf_counter()
        headers = {"Content-Type": "application/json"}
        if self.api_key and self.api_key != "local-ollama":
            headers["Authorization"] = f"Bearer {self.api_key}"

        payload: Dict[str, Any] = {
            "model": self.model_name,
            "messages": messages,
            "temperature": temperature,
        }
        if response_format == "json":
            payload["response_format"] = {"type": "json_object"}

        try:
            async with httpx.AsyncClient(timeout=self.timeout_seconds) as client:
                res = await client.post(
                    f"{self.base_url}/chat/completions",
                    headers=headers,
                    json=payload,
                )

                latency_ms = int((time.perf_counter() - start_time) * 1000)

                if res.status_code != 200:
                    category = classify_http_status(res.status_code)
                    raise AIProviderException(
                        message=res.text,
                        category=category,
                        status_code=res.status_code,
                        provider=self.provider_name,
                        model=self.model_name,
                    )

                data = res.json()
                choices = data.get("choices", [])
                if not choices:
                    raise AIProviderException(
                        "No choices returned by Ollama.",
                        category=AIErrorCategory.INVALID_RESPONSE,
                        status_code=200,
                        provider=self.provider_name,
                        model=self.model_name,
                    )

                content = choices[0].get("message", {}).get("content", "")
                return AIProviderResponse(
                    content=content,
                    provider_name=self.provider_name,
                    model_name=self.model_name,
                    latency_ms=latency_ms,
                    raw_response=data,
                )

        except httpx.TimeoutException as exc:
            latency_ms = int((time.perf_counter() - start_time) * 1000)
            raise AIProviderException(
                f"Local Ollama timed out after {self.timeout_seconds}s: {exc}",
                category=AIErrorCategory.TIMEOUT,
                status_code=408,
                provider=self.provider_name,
                model=self.model_name,
            ) from exc
        except httpx.RequestError as exc:
            latency_ms = int((time.perf_counter() - start_time) * 1000)
            raise AIProviderException(
                f"Local Ollama connection failed: {exc}",
                category=AIErrorCategory.UNAVAILABLE,
                status_code=503,
                provider=self.provider_name,
                model=self.model_name,
            ) from exc
