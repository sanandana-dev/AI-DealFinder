"""
Groq Provider implementation for DealFinder AI Gateway.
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

logger = logging.getLogger("dealfinder.ai.groq")


class GroqProvider(BaseAIProvider):
    def __init__(
        self,
        model_name: str = "llama-3.1-70b-versatile",
        api_key: str = "",
        timeout_seconds: float = 12.0,
        base_url: str = "https://api.groq.com/openai/v1",
    ) -> None:
        super().__init__("groq", model_name, api_key, timeout_seconds)
        self.base_url = base_url.rstrip("/")

    async def generate(
        self,
        messages: List[Dict[str, str]],
        temperature: float = 0.2,
        response_format: Optional[str] = "json",
    ) -> AIProviderResponse:
        if not self.is_configured():
            raise AIProviderException(
                "Groq API key is missing or empty.",
                category=AIErrorCategory.AUTH_ERROR,
                status_code=401,
                provider=self.provider_name,
                model=self.model_name,
            )

        start_time = time.perf_counter()
        headers = {
            "Authorization": f"Bearer {self.api_key}",
            "Content-Type": "application/json",
        }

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
                    err_msg = res.text
                    try:
                        err_json = res.json()
                        err_msg = err_json.get("error", {}).get("message", res.text)
                    except Exception:
                        pass
                    raise AIProviderException(
                        message=err_msg,
                        category=category,
                        status_code=res.status_code,
                        provider=self.provider_name,
                        model=self.model_name,
                    )

                data = res.json()
                choices = data.get("choices", [])
                if not choices:
                    raise AIProviderException(
                        "No choices returned by Groq.",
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
                f"Request timed out after {self.timeout_seconds}s: {exc}",
                category=AIErrorCategory.TIMEOUT,
                status_code=408,
                provider=self.provider_name,
                model=self.model_name,
            ) from exc
        except httpx.RequestError as exc:
            latency_ms = int((time.perf_counter() - start_time) * 1000)
            raise AIProviderException(
                f"Network request error: {exc}",
                category=AIErrorCategory.NETWORK_ERROR,
                status_code=None,
                provider=self.provider_name,
                model=self.model_name,
            ) from exc
