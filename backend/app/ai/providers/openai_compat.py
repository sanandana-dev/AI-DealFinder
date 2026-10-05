"""
OpenAI-compatible HTTP provider client using httpx.AsyncClient.
Powers Groq, NVIDIA, OpenRouter, and OpenCode integrations.
Zero API key leakage in logs or exceptions.
"""
from __future__ import annotations

import os
import re
import time
import logging
from typing import Any, Dict, List, Optional

import httpx

from ..base import (
    AIProvider,
    ProviderResult,
    ProviderRateLimited,
    ProviderTimeout,
    ProviderUnavailable,
    ProviderBadRequest,
    ProviderAuthError,
)
from .self_hosted_qwen_provider import SelfHostedQwenProvider

logger = logging.getLogger("dealfinder.ai.providers.openai_compat")


def sanitize_error_body(text: str) -> str:
    """Strip any potential API keys or authorization tokens from error messages."""
    if not text:
        return ""
    # Redact common key patterns
    sanitized = re.sub(r"(?:bearer\s+|key=|api[-_]?key[\"':\s]+)[a-zA-Z0-9_\-\.]{8,}", "[REDACTED_KEY]", text, flags=re.IGNORECASE)
    # Truncate overly long error dumps
    if len(sanitized) > 300:
        return sanitized[:300] + "... [truncated]"
    return sanitized


class OpenAICompatProvider(AIProvider):
    """
    Generic provider communicating with OpenAI-compatible /chat/completions endpoints.
    Used for Groq, NVIDIA nim, OpenRouter, and OpenCode.
    """

    def __init__(
        self,
        name: str,
        base_url: str,
        api_key_env: str,
        default_model: str,
        timeout_seconds: float = 12.0,
        concurrency_limit: int = 4,
        extra_headers: Optional[Dict[str, str]] = None,
    ) -> None:
        self.name = name
        self.base_url = base_url.rstrip("/")
        self.api_key_env = api_key_env
        self.default_model = default_model
        self.timeout_seconds = timeout_seconds
        self.concurrency_limit = concurrency_limit
        self.extra_headers = extra_headers or {}

    @property
    def api_key(self) -> str:
        # Check OS environment first, then check settings
        val = os.environ.get(self.api_key_env, "").strip()
        if not val:
            try:
                from ...config import settings
                val = str(getattr(settings, self.api_key_env.lower(), "") or "").strip()
            except Exception:
                val = ""
        return val

    def is_configured(self) -> bool:
        """Active ONLY if the environment variable or settings contains a non-empty, non-placeholder key."""
        key = self.api_key
        if not key:
            return False
        low = key.lower()
        if low.startswith("your_") or "placeholder" in low or low in ("none", "null", "false"):
            return False
        return True

    async def complete(
        self,
        messages: List[Dict[str, str]],
        max_tokens: Optional[int] = None,
        timeout: Optional[float] = None,
    ) -> ProviderResult:
        if not self.is_configured():
            logger.warning("[AI Provider] Provider %s is not configured (missing or invalid %s)", self.name, self.api_key_env)
            raise ProviderUnavailable(
                message=f"Provider {self.name} is not configured (missing {self.api_key_env})",
                provider=self.name,
                model=self.default_model,
            )

        headers = {
            "Authorization": f"Bearer {self.api_key}",
            "Content-Type": "application/json",
            **self.extra_headers,
        }

        payload: Dict[str, Any] = {
            "model": self.default_model,
            "messages": messages,
            "temperature": 0.2,
        }
        if max_tokens:
            payload["max_tokens"] = max_tokens

        url = f"{self.base_url}/chat/completions"
        effective_timeout = timeout if timeout is not None else self.timeout_seconds

        start_time = time.perf_counter()
        try:
            async with httpx.AsyncClient(timeout=effective_timeout) as client:
                resp = await client.post(url, json=payload, headers=headers)
                latency_ms = int((time.perf_counter() - start_time) * 1000)

                if resp.status_code == 200:
                    data = resp.json()
                    choices = data.get("choices", [])
                    if not choices:
                        raise ProviderUnavailable(
                            message=f"Provider {self.name} returned empty choices array",
                            provider=self.name,
                            model=self.default_model,
                        )
                    content = choices[0].get("message", {}).get("content", "")
                    usage = data.get("usage", {})
                    tokens_used = usage.get("total_tokens", 0)

                    return ProviderResult(
                        content=content,
                        provider=self.name,
                        model=self.default_model,
                        latency_ms=latency_ms,
                        tokens_used=tokens_used,
                        raw_response=data,
                    )

                # Handle HTTP status codes
                sanitized_body = sanitize_error_body(resp.text)
                if resp.status_code in (401, 403):
                    logger.warning("[AI Provider] %s authentication failure (HTTP %d): %s", self.name, resp.status_code, sanitized_body)
                    raise ProviderAuthError(
                        message=f"{self.name} authentication failed (HTTP {resp.status_code}): Invalid or missing API key credentials",
                        status_code=resp.status_code,
                        provider=self.name,
                        model=self.default_model,
                    )
                elif resp.status_code == 429:
                    retry_after = None
                    ra_hdr = resp.headers.get("retry-after")
                    if ra_hdr and ra_hdr.isdigit():
                        retry_after = float(ra_hdr)
                    logger.warning("[AI Provider] %s rate limited (HTTP 429)", self.name)
                    raise ProviderRateLimited(
                        message=f"{self.name} rate limited (HTTP 429): {sanitized_body}",
                        retry_after=retry_after,
                        provider=self.name,
                        model=self.default_model,
                    )
                elif resp.status_code in (400, 404, 422):
                    logger.warning("[AI Provider] %s bad request (HTTP %d): %s", self.name, resp.status_code, sanitized_body)
                    raise ProviderBadRequest(
                        message=f"{self.name} bad request (HTTP {resp.status_code}): {sanitized_body}",
                        provider=self.name,
                        model=self.default_model,
                    )
                else:
                    logger.warning("[AI Provider] %s unavailable (HTTP %d): %s", self.name, resp.status_code, sanitized_body)
                    raise ProviderUnavailable(
                        message=f"{self.name} unavailable (HTTP {resp.status_code}): {sanitized_body}",
                        status_code=resp.status_code,
                        provider=self.name,
                        model=self.default_model,
                    )

        except httpx.TimeoutException as exc:
            latency_ms = int((time.perf_counter() - start_time) * 1000)
            logger.warning("[AI Provider] %s timed out after %d ms", self.name, latency_ms)
            raise ProviderTimeout(
                message=f"{self.name} timed out after {effective_timeout}s",
                provider=self.name,
                model=self.default_model,
            ) from exc
        except (ProviderAuthError, ProviderRateLimited, ProviderBadRequest, ProviderUnavailable, ProviderTimeout):
            raise
        except Exception as exc:
            latency_ms = int((time.perf_counter() - start_time) * 1000)
            sanitized_exc = sanitize_error_body(str(exc))
            logger.error("[AI Provider] Error communicating with %s: %s", self.name, sanitized_exc)
            raise ProviderUnavailable(
                message=f"Network error communicating with {self.name}: {sanitized_exc}",
                provider=self.name,
                model=self.default_model,
            ) from exc


def get_configured_providers() -> List[AIProvider]:
    """
    Instantiate active providers in the order defined by AI_PROVIDER_ORDER.
    A provider is included ONLY if its API key is non-empty and non-placeholder.
    """
    from ...config import settings

    provider_map = {
        "groq": lambda: OpenAICompatProvider(
            name="groq",
            base_url="https://api.groq.com/openai/v1",
            api_key_env="GROQ_API_KEY",
            default_model=getattr(settings, "groq_primary_model", "meta-llama/llama-4-scout-17b-16e-instruct"),
            timeout_seconds=getattr(settings, "ai_groq_timeout_seconds", getattr(settings, "ai_timeout_seconds", 10.0)),
            concurrency_limit=getattr(settings, "ai_groq_concurrency", 5),
        ),
        "nvidia": lambda: OpenAICompatProvider(
            name="nvidia",
            base_url=getattr(settings, "nvidia_base_url", "https://integrate.api.nvidia.com/v1"),
            api_key_env="NVIDIA_API_KEY",
            default_model=getattr(settings, "nvidia_primary_model", "meta/llama-3.3-70b-instruct"),
            timeout_seconds=getattr(settings, "ai_nvidia_timeout_seconds", getattr(settings, "ai_timeout_seconds", 12.0)),
            concurrency_limit=getattr(settings, "ai_nvidia_concurrency", 5),
        ),
        "gemini": lambda: OpenAICompatProvider(
            name="gemini",
            base_url="https://generativelanguage.googleapis.com/v1beta/openai",
            api_key_env="GEMINI_API_KEY",
            default_model=getattr(settings, "gemini_primary_model", "gemini-2.5-flash"),
            timeout_seconds=getattr(settings, "ai_timeout_seconds", 12.0),
            concurrency_limit=getattr(settings, "ai_gemini_concurrency", 5),
        ),
        "openrouter": lambda: OpenAICompatProvider(
            name="openrouter",
            base_url=getattr(settings, "openrouter_base_url", "https://openrouter.ai/api/v1"),
            api_key_env="OPENROUTER_API_KEY",
            default_model=getattr(settings, "openrouter_primary_model", "openrouter/free"),
            timeout_seconds=getattr(settings, "ai_openrouter_timeout_seconds", getattr(settings, "ai_timeout_seconds", 12.0)),
            concurrency_limit=getattr(settings, "ai_openrouter_concurrency", 5),
            extra_headers={"HTTP-Referer": "https://dealfinder.local", "X-Title": "DealFinder Assistant"},
        ),
        "opencode": lambda: OpenAICompatProvider(
            name="opencode",
            base_url=getattr(settings, "opencode_base_url", "https://api.opencode.ai/v1"),
            api_key_env="OPENCODE_API_KEY",
            default_model=getattr(settings, "opencode_primary_model", "opencode-default"),
            timeout_seconds=getattr(settings, "ai_opencode_timeout_seconds", getattr(settings, "ai_timeout_seconds", 12.0)),
            concurrency_limit=getattr(settings, "ai_opencode_concurrency", 3),
        ),
        # Self-hosted Qwen3-8B – custom /v1/chat API, NOT OpenAI-compatible.
        # Enabled only when SELF_HOSTED_QWEN_ENABLED=true and BASE_URL is set.
        "self_hosted_qwen": lambda: SelfHostedQwenProvider(
            base_url=str(getattr(settings, "self_hosted_qwen_base_url", "") or "").strip() or None,
            timeout_seconds=float(getattr(settings, "self_hosted_qwen_timeout_seconds", 60)),
            enabled=bool(getattr(settings, "self_hosted_qwen_enabled", False)),
        ),
    }

    order_str = getattr(settings, "ai_provider_order", "nvidia,groq,openrouter,opencode")
    requested_names = [p.strip().lower() for p in order_str.split(",") if p.strip()]

    active_providers: List[AIProvider] = []
    unconfigured: List[str] = []

    for name in requested_names:
        factory = provider_map.get(name)
        if factory:
            provider = factory()
            if provider.is_configured():
                active_providers.append(provider)
            else:
                unconfigured.append(f"{name} ({provider.api_key_env} missing)")
        else:
            unconfigured.append(f"{name} (unknown provider name)")

    if unconfigured:
        logger.info("[AI Gateway] Providers not configured: %s", ", ".join(unconfigured))

    return active_providers

