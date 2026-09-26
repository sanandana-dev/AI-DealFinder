"""
OpenRouter Provider implementation for DealFinder AI Gateway.
Acts as a resilient Multi-Model Fallback Safety Layer with sequential multi-model failover.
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

logger = logging.getLogger("dealfinder.ai.openrouter")


class OpenRouterProvider(BaseAIProvider):
    def __init__(
        self,
        model_name: Optional[str] = None,
        fallback_models: Optional[List[str]] = None,
        api_key: Optional[str] = None,
        timeout_seconds: Optional[float] = None,
        base_url: Optional[str] = None,
    ) -> None:
        primary_model = model_name or getattr(settings, "openrouter_primary_model", "meta-llama/llama-3.3-70b-instruct")
        resolved_key = api_key if api_key is not None else getattr(settings, "openrouter_api_key", "")
        resolved_timeout = timeout_seconds if timeout_seconds is not None else getattr(settings, "ai_timeout_seconds", 12.0)
        super().__init__("openrouter", primary_model, resolved_key, resolved_timeout)
        self.fallback_models = fallback_models if fallback_models is not None else getattr(settings, "openrouter_fallback_model_list", [])
        self.base_url = (base_url or getattr(settings, "openrouter_base_url", "https://openrouter.ai/api/v1")).rstrip("/")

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
            "HTTP-Referer": "https://dealfinder.local",
            "X-Title": "DealFinder",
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
                        f"No choices returned by OpenRouter for model {target_model}.",
                        category=AIErrorCategory.INVALID_RESPONSE,
                        status_code=200,
                        provider=self.provider_name,
                        model=target_model,
                    )

                content = choices[0].get("message", {}).get("content", "")
                if not content or not content.strip():
                    raise AIProviderException(
                        f"Empty response content received from OpenRouter model {target_model}.",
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
                f"Request timed out after {req_timeout}s for model {target_model}: {exc}",
                category=AIErrorCategory.TIMEOUT,
                status_code=408,
                provider=self.provider_name,
                model=target_model,
            ) from exc
        except httpx.RequestError as exc:
            latency_ms = int((time.perf_counter() - start_time) * 1000)
            raise AIProviderException(
                f"Network request error for model {target_model}: {exc}",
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
                "OpenRouter API key is missing or empty.",
                category=AIErrorCategory.AUTH_ERROR,
                status_code=401,
                provider=self.provider_name,
                model=model or self.model_name,
                retryable=False,
            )

        # Build list of models to try: primary model first, followed by fallbacks
        primary = model or self.model_name
        models_to_try = [primary]
        for fb_model in self.fallback_models:
            if fb_model and fb_model not in models_to_try:
                models_to_try.append(fb_model)

        last_exception: Optional[AIProviderException] = None

        for attempt_idx, target_model in enumerate(models_to_try):
            try:
                logger.info(
                    "[OpenRouter] Attempting model %s (%d/%d)...",
                    target_model,
                    attempt_idx + 1,
                    len(models_to_try),
                )
                resp = await self._execute_single(
                    target_model=target_model,
                    messages=messages,
                    temperature=temperature,
                    response_format=response_format,
                    timeout=timeout,
                )
                resp.fallback_used = (attempt_idx > 0)
                resp.attempt_count = attempt_idx + 1
                return resp

            except AIProviderException as exc:
                last_exception = exc
                logger.warning(
                    "[OpenRouter] Model %s failed with %s (HTTP %s): %s",
                    target_model,
                    exc.category.value,
                    exc.status_code,
                    exc.message,
                )
                # Auth error means credentials are fundamentally bad -> don't cycle through models
                if exc.category in (AIErrorCategory.AUTH_ERROR, AIErrorCategory.PERMISSION_ERROR):
                    raise exc

                # Try next fallback model if available
                continue

        if last_exception:
            raise last_exception

        raise AIProviderException(
            "All OpenRouter models failed or were exhausted.",
            category=AIErrorCategory.UNAVAILABLE,
            provider=self.provider_name,
            model=primary,
        )
