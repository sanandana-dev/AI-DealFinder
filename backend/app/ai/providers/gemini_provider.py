"""
Google Gemini Provider implementation for DealFinder AI Gateway.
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

logger = logging.getLogger("dealfinder.ai.gemini")


class GeminiProvider(BaseAIProvider):
    def __init__(
        self,
        model_name: str = "gemini-1.5-flash",
        api_key: str = "",
        timeout_seconds: float = 12.0,
    ) -> None:
        super().__init__("gemini", model_name, api_key, timeout_seconds)
        self.endpoint_base = "https://generativelanguage.googleapis.com/v1beta/models"

    async def generate(
        self,
        messages: List[Dict[str, str]],
        temperature: float = 0.2,
        response_format: Optional[str] = "json",
    ) -> AIProviderResponse:
        if not self.is_configured():
            raise AIProviderException(
                "Gemini API key is missing or empty.",
                category=AIErrorCategory.AUTH_ERROR,
                status_code=401,
                provider=self.provider_name,
                model=self.model_name,
            )

        start_time = time.perf_counter()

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

        url = f"{self.endpoint_base}/{self.model_name}:generateContent?key={self.api_key}"

        try:
            async with httpx.AsyncClient(timeout=self.timeout_seconds) as client:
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
                        model=self.model_name,
                    )

                data = res.json()
                candidates = data.get("candidates", [])
                if not candidates:
                    raise AIProviderException(
                        "No candidates returned by Gemini.",
                        category=AIErrorCategory.INVALID_RESPONSE,
                        status_code=200,
                        provider=self.provider_name,
                        model=self.model_name,
                    )

                parts = candidates[0].get("content", {}).get("parts", [])
                text_content = "".join(p.get("text", "") for p in parts)

                return AIProviderResponse(
                    content=text_content,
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
