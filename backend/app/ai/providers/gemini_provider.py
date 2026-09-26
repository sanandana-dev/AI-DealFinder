"""
Google Gemini Provider implementation for DealFinder AI Gateway.
Acts as Multimodal / Long Analysis Provider for long contexts and deep product synthesis.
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

logger = logging.getLogger("dealfinder.ai.gemini")


class GeminiProvider(BaseAIProvider):
    def __init__(
        self,
        model_name: Optional[str] = None,
        fallback_model_name: Optional[str] = None,
        api_key: Optional[str] = None,
        timeout_seconds: Optional[float] = None,
    ) -> None:
        primary_model = model_name or getattr(settings, "gemini_primary_model", "gemini-2.5-flash")
        resolved_key = api_key if api_key is not None else getattr(settings, "gemini_api_key", "")
        resolved_timeout = timeout_seconds if timeout_seconds is not None else getattr(settings, "ai_timeout_seconds", 12.0)
        super().__init__("gemini", primary_model, resolved_key, resolved_timeout)
        self.fallback_model_name = fallback_model_name or getattr(settings, "gemini_fallback_model", "gemini-1.5-flash")
        self.endpoint_base = "https://generativelanguage.googleapis.com/v1beta/models"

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

        # Convert standard OpenAI-style messages into Gemini contents and system instruction
        system_instruction_text = ""
        contents = []
        for msg in messages:
            role = msg.get("role", "user")
            content = msg.get("content", "")
            if role == "system":
                system_instruction_text += (content + "\n")
            else:
                gemini_role = "model" if role == "assistant" else "user"
                contents.append({"role": gemini_role, "parts": [{"text": content}]})

        if not contents and system_instruction_text:
            contents.append({"role": "user", "parts": [{"text": "Execute analysis."}]})

        payload: Dict[str, Any] = {
            "contents": contents,
            "generationConfig": {
                "temperature": temperature,
            },
        }

        if system_instruction_text.strip():
            payload["systemInstruction"] = {
                "parts": [{"text": system_instruction_text.strip()}]
            }

        if response_format == "json":
            payload["generationConfig"]["responseMimeType"] = "application/json"

        url = f"{self.endpoint_base}/{target_model}:generateContent?key={self.api_key}"

        try:
            async with httpx.AsyncClient(timeout=req_timeout) as client:
                res = await client.post(
                    url,
                    headers={"Content-Type": "application/json"},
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
                candidates = data.get("candidates", [])
                if not candidates:
                    raise AIProviderException(
                        "No candidates returned by Gemini.",
                        category=AIErrorCategory.INVALID_RESPONSE,
                        status_code=200,
                        provider=self.provider_name,
                        model=target_model,
                    )

                parts = candidates[0].get("content", {}).get("parts", [])
                text_content = "".join(p.get("text", "") for p in parts)
                if not text_content or not text_content.strip():
                    raise AIProviderException(
                        "Empty response text received from Gemini.",
                        category=AIErrorCategory.INVALID_RESPONSE,
                        status_code=200,
                        provider=self.provider_name,
                        model=target_model,
                    )

                return AIProviderResponse(
                    content=text_content,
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
                "Gemini API key is missing or empty.",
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
                    "[Gemini] Primary model %s returned 404. Attempting Gemini fallback model %s...",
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
