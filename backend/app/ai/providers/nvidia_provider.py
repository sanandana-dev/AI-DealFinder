"""
NVIDIA NIM Provider implementation for DealFinder AI Gateway.
Acts as Reasoning Provider for complex product comparisons, multi-product trade-offs, and deep purchase advice.
"""
from __future__ import annotations

import json
import logging
import time
from typing import Any, Dict, List, Optional

import httpx

from ...config import settings
from ..base import (
    AIErrorCategory,
    AIProviderException,
    AIProviderResponse,
    BaseAIProvider,
    classify_http_status,
)

logger = logging.getLogger("dealfinder.ai.nvidia")


class NvidiaProvider(BaseAIProvider):
    def __init__(
        self,
        model_name: Optional[str] = None,
        fallback_model_name: Optional[str] = None,
        api_key: Optional[str] = None,
        timeout_seconds: Optional[float] = None,
        base_url: Optional[str] = None,
    ) -> None:
        primary_model = model_name or getattr(settings, "nvidia_primary_model", "meta/llama-3.3-70b-instruct")
        resolved_key = api_key if api_key is not None else getattr(settings, "nvidia_api_key", "")
        resolved_timeout = timeout_seconds if timeout_seconds is not None else getattr(settings, "ai_timeout_seconds", 12.0)
        super().__init__("nvidia", primary_model, resolved_key, resolved_timeout)
        self.fallback_model_name = fallback_model_name or getattr(settings, "nvidia_fallback_model", "meta/llama-3.1-8b-instruct")
        self.base_url = (base_url or getattr(settings, "nvidia_base_url", "https://integrate.api.nvidia.com/v1")).rstrip("/")

    async def _execute_single(
        self,
        target_model: str,
        messages: List[Dict[str, str]],
        temperature: float = 0.2,
        response_format: Optional[str] = "json",
        timeout: Optional[float] = None,
    ) -> AIProviderResponse:
        start_time = time.perf_counter()
        req_timeout = timeout if timeout is not None else self.timeout_seconds
        headers = {
            "Authorization": f"Bearer {self.api_key}",
            "Content-Type": "application/json",
        }

        payload: Dict[str, Any] = {
            "model": target_model,
            "messages": messages,
            "temperature": temperature,
        }
        if response_format == "json":
            payload["response_format"] = {"type": "json_object"}

        try:
            async with httpx.AsyncClient(timeout=req_timeout) as client:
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
                        model=target_model,
                    )

                data = res.json()
                choices = data.get("choices", [])
                if not choices:
                    raise AIProviderException(
                        "No choices returned by NVIDIA NIM.",
                        category=AIErrorCategory.INVALID_RESPONSE,
                        status_code=200,
                        provider=self.provider_name,
                        model=target_model,
                    )

                content = choices[0].get("message", {}).get("content", "")
                if not content or not content.strip():
                    raise AIProviderException(
                        "Empty response content received from NVIDIA NIM.",
                        category=AIErrorCategory.INVALID_RESPONSE,
                        status_code=200,
                        provider=self.provider_name,
                        model=target_model,
                    )

                return AIProviderResponse(
                    content=content,
                    provider_name=self.provider_name,
                    model_name=target_model,
                    latency_ms=latency_ms,
                    raw_response=data,
                )

        except httpx.TimeoutException as exc:
            latency_ms = int((time.perf_counter() - start_time) * 1000)
            raise AIProviderException(
                f"Request timed out after {req_timeout}s: {exc}",
                category=AIErrorCategory.TIMEOUT,
                status_code=408,
                provider=self.provider_name,
                model=target_model,
            ) from exc
        except httpx.RequestError as exc:
            latency_ms = int((time.perf_counter() - start_time) * 1000)
            raise AIProviderException(
                f"Network request error: {exc}",
                category=AIErrorCategory.NETWORK_ERROR,
                status_code=None,
                provider=self.provider_name,
                model=target_model,
            ) from exc

    async def generate(
        self,
        messages: List[Dict[str, str]],
        temperature: float = 0.2,
        response_format: Optional[str] = "json",
        model: Optional[str] = None,
        timeout: Optional[float] = None,
    ) -> AIProviderResponse:
        if not self.is_configured():
            raise AIProviderException(
                "NVIDIA API key is missing or empty.",
                category=AIErrorCategory.AUTH_ERROR,
                status_code=401,
                provider=self.provider_name,
                model=model or self.model_name,
                retryable=False,
            )

        target_model = model or self.model_name
        try:
            return await self._execute_single(
                target_model=target_model,
                messages=messages,
                temperature=temperature,
                response_format=response_format,
                timeout=timeout,
            )
        except AIProviderException as exc:
            # If 404 (model not found) on primary model, try configured fallback model once
            if exc.status_code == 404 and self.fallback_model_name and self.fallback_model_name != target_model:
                logger.warning(
                    "[NVIDIA] Primary model %s returned 404. Attempting NVIDIA fallback model %s...",
                    target_model,
                    self.fallback_model_name,
                )
                fallback_resp = await self._execute_single(
                    target_model=self.fallback_model_name,
                    messages=messages,
                    temperature=temperature,
                    response_format=response_format,
                    timeout=timeout,
                )
                fallback_resp.fallback_used = True
                return fallback_resp
            raise
