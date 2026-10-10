"""
Self-Hosted Qwen3-8B Provider for DealFinder AI Gateway.

Connects to an external, self-hosted Qwen3-8B FastAPI service over HTTPS.
The service exposes a custom (non-OpenAI-compatible) API:

    GET  {BASE_URL}/health  → {"status": "healthy"}
    POST {BASE_URL}/v1/chat → {"answer": "...", "model": "Qwen3-8B"}

Configuration (all via environment variables – NO hardcoded URLs):
    SELF_HOSTED_QWEN_ENABLED            true / false   (default: false)
    SELF_HOSTED_QWEN_BASE_URL           https://your-server (no trailing slash needed)
    SELF_HOSTED_QWEN_TIMEOUT_SECONDS    60 (default)

Security guarantees:
  - URL, credentials, and prompt content are NEVER logged.
  - All error messages are sanitised before logging.
  - Provider can be completely disabled via SELF_HOSTED_QWEN_ENABLED=false.
"""
from __future__ import annotations

import logging
import os
import re
import time
from typing import Any, Dict, List, Optional

import httpx

from ..base import (
    AIErrorCategory,
    AIProviderException,
    AIProviderResponse,
    BaseAIProvider,
)

logger = logging.getLogger("dealfinder.ai.self_hosted_qwen")

# --------------------------------------------------------------------------- #
# Response contract for the self-hosted Qwen server                           #
# POST /v1/chat → {"answer": "...", "model": "Qwen3-8B"}                      #
# --------------------------------------------------------------------------- #
_EXPECTED_RESPONSE_KEY = "response"
_EXPECTED_ANSWER_KEY = "answer"
_EXPECTED_MODEL_KEY = "model"
_PROVIDER_NAME = "self_hosted_qwen"
_PROVIDER_ROLE = "PRIMARY"


def _sanitise(text: str, max_len: int = 200) -> str:
    """Strip API keys / Bearer tokens and truncate for safe logging."""
    if not text:
        return ""
    sanitised = re.sub(
        r"(?:bearer\s+|key=|api[-_]?key[\"\'\:\s]+)[a-zA-Z0-9_\-\.]{8,}",
        "[REDACTED_KEY]",
        text,
        flags=re.IGNORECASE,
    )
    return sanitised[:max_len] + ("... [truncated]" if len(sanitised) > max_len else "")


def _messages_to_qwen_prompt(messages: List[Dict[str, str]]) -> str:
    """
    Convert OpenAI-style messages list into a single prompt string
    suitable for the Qwen3-8B /v1/chat endpoint.

    The Qwen server expects {"message": "<prompt>"}.
    For a single user query, returns raw content directly.
    For multi-message conversations, concatenates role-prefixed lines.
    """
    if len(messages) == 1 and (messages[0].get("role") or "user").strip() == "user":
        return (messages[0].get("content") or "").strip()

    parts: List[str] = []
    for msg in messages:
        role = (msg.get("role") or "user").strip()
        content = (msg.get("content") or "").strip()
        if role == "system":
            parts.append(f"[System]: {content}")
        elif role == "assistant":
            parts.append(f"[Assistant]: {content}")
        else:
            parts.append(f"[User]: {content}")
    return "\n\n".join(parts)


class SelfHostedQwenProvider(BaseAIProvider):
    """
    Dedicated adapter for the self-hosted Qwen3-8B FastAPI service.

    This provider deliberately does NOT inherit from OpenAICompatProvider
    because the Qwen server exposes its OWN /v1/chat contract, not the
    OpenAI /chat/completions contract.

    Role in the gateway:
        Configurable via SELF_HOSTED_QWEN_ENABLED:
          - disabled  -> provider is excluded from chains entirely
          - primary   -> prepend to chain (set AI_PROVIDER_ORDER accordingly)
          - fallback  -> append after existing cloud providers
    """

    def __init__(
        self,
        base_url: Optional[str] = None,
        timeout_seconds: Optional[float] = None,
        enabled: Optional[bool] = None,
    ) -> None:
        # Resolve config from environment / settings, with explicit overrides allowed
        resolved_base_url = base_url if base_url is not None else os.environ.get("SELF_HOSTED_QWEN_BASE_URL", "").strip()
        resolved_timeout = timeout_seconds if timeout_seconds is not None else float(
            os.environ.get("SELF_HOSTED_QWEN_TIMEOUT_SECONDS", "60")
        )
        if enabled is None:
            env_enabled = os.environ.get("SELF_HOSTED_QWEN_ENABLED", "false").strip().lower()
            resolved_enabled = env_enabled in ("true", "1", "yes")
        else:
            resolved_enabled = enabled

        # Try to read from pydantic settings as a fallback
        if base_url is None and not resolved_base_url:
            try:
                from ...config import settings as _settings
                resolved_base_url = str(getattr(_settings, "self_hosted_qwen_base_url", "") or "").strip()
                if not timeout_seconds:
                    resolved_timeout = float(
                        getattr(_settings, "self_hosted_qwen_timeout_seconds", resolved_timeout)
                    )
                if enabled is None:
                    resolved_enabled = bool(
                        getattr(_settings, "self_hosted_qwen_enabled", resolved_enabled)
                    )
            except Exception:
                pass

        super().__init__(
            provider_name=_PROVIDER_NAME,
            model_name="Qwen3-8B",
            api_key="",          # No API key – auth is implicit (HTTPS + network ACL)
            timeout_seconds=resolved_timeout,
        )
        self.base_url = resolved_base_url.rstrip("/") if resolved_base_url else ""
        self._enabled = resolved_enabled

    # ------------------------------------------------------------------ #
    # BaseAIProvider interface                                             #
    # ------------------------------------------------------------------ #

    def is_configured(self) -> bool:
        """
        Returns True only when:
          1. SELF_HOSTED_QWEN_ENABLED=true
          2. SELF_HOSTED_QWEN_BASE_URL is non-empty and not a placeholder
        """
        if not self._enabled:
            return False
        if not self.base_url:
            return False
        low = self.base_url.lower()
        if low.startswith("your_") or "placeholder" in low or low in ("none", "null", "false", ""):
            return False
        return True

    async def generate(
        self,
        messages: List[Dict[str, str]],
        temperature: float = 0.2,
        response_format: Optional[str] = None,
        timeout: Optional[float] = None,
    ) -> AIProviderResponse:
        """
        Send messages to the self-hosted Qwen3-8B service.

        POST {BASE_URL}/v1/chat
        Body: {"message": "<combined prompt>"}

        Expected response: {"answer": "...", "model": "Qwen3-8B"}
        """
        if not self.is_configured():
            raise AIProviderException(
                "Self-hosted Qwen provider is not configured or is disabled "
                "(check SELF_HOSTED_QWEN_ENABLED and SELF_HOSTED_QWEN_BASE_URL).",
                category=AIErrorCategory.UNAVAILABLE,
                status_code=503,
                provider=self.provider_name,
                model=self.model_name,
                retryable=False,
            )

        prompt = _messages_to_qwen_prompt(messages)
        payload: Dict[str, Any] = {"message": prompt}
        chat_url = f"{self.base_url}/v1/chat"
        effective_timeout = timeout if timeout is not None else self.timeout_seconds

        # SECURITY: Never log the prompt or the base_url (contains GPU server address)
        logger.info(
            "[SelfHostedQwen] Sending request to Qwen3-8B (timeout=%.1fs, messages=%d)",
            effective_timeout,
            len(messages),
        )

        start_time = time.perf_counter()
        try:
            async with httpx.AsyncClient(timeout=effective_timeout, verify=True) as client:
                resp = await client.post(
                    chat_url,
                    json=payload,
                    headers={"Content-Type": "application/json"},
                )
            latency_ms = int((time.perf_counter() - start_time) * 1000)

            if resp.status_code == 200:
                return self._parse_success(resp, latency_ms)

            # --- Error path ------------------------------------------------
            sanitised_body = _sanitise(resp.text)
            if resp.status_code in (401, 403):
                logger.warning(
                    "[SelfHostedQwen] Authentication failure (HTTP %d): %s",
                    resp.status_code,
                    sanitised_body,
                )
                raise AIProviderException(
                    f"Qwen server rejected the request (HTTP {resp.status_code}). "
                    "Check network ACL / authentication configuration.",
                    category=AIErrorCategory.AUTH_ERROR,
                    status_code=resp.status_code,
                    provider=self.provider_name,
                    model=self.model_name,
                    retryable=False,
                )
            elif resp.status_code == 429:
                logger.warning("[SelfHostedQwen] Rate limited by Qwen server (HTTP 429).")
                raise AIProviderException(
                    "Qwen server is rate-limiting requests (HTTP 429).",
                    category=AIErrorCategory.RATE_LIMIT,
                    status_code=429,
                    provider=self.provider_name,
                    model=self.model_name,
                    retryable=True,
                )
            elif resp.status_code >= 500:
                logger.warning(
                    "[SelfHostedQwen] Server-side error (HTTP %d): %s",
                    resp.status_code,
                    sanitised_body,
                )
                raise AIProviderException(
                    f"Qwen server returned HTTP {resp.status_code}. "
                    f"Details: {sanitised_body}",
                    category=AIErrorCategory.SERVER_ERROR,
                    status_code=resp.status_code,
                    provider=self.provider_name,
                    model=self.model_name,
                    retryable=True,
                )
            else:
                raise AIProviderException(
                    f"Unexpected HTTP {resp.status_code} from Qwen server: {sanitised_body}",
                    category=AIErrorCategory.UNAVAILABLE,
                    status_code=resp.status_code,
                    provider=self.provider_name,
                    model=self.model_name,
                    retryable=False,
                )

        except httpx.TimeoutException as exc:
            latency_ms = int((time.perf_counter() - start_time) * 1000)
            logger.warning(
                "[SelfHostedQwen] Request timed out after %.1fs (%dms elapsed).",
                effective_timeout,
                latency_ms,
            )
            raise AIProviderException(
                f"Self-hosted Qwen timed out after {effective_timeout}s.",
                category=AIErrorCategory.TIMEOUT,
                status_code=408,
                provider=self.provider_name,
                model=self.model_name,
                retryable=True,
            ) from exc

        except httpx.ConnectError as exc:
            latency_ms = int((time.perf_counter() - start_time) * 1000)
            logger.warning(
                "[SelfHostedQwen] Connection error (server may be stopped/sleeping)."
            )
            raise AIProviderException(
                "Cannot reach the self-hosted Qwen server. "
                "The GPU instance may be stopped, sleeping, or unreachable.",
                category=AIErrorCategory.NETWORK_ERROR,
                status_code=None,
                provider=self.provider_name,
                model=self.model_name,
                retryable=True,
            ) from exc

        except httpx.RequestError as exc:
            latency_ms = int((time.perf_counter() - start_time) * 1000)
            logger.warning(
                "[SelfHostedQwen] Network request error (%s).",
                type(exc).__name__,
            )
            raise AIProviderException(
                f"Network error communicating with Qwen server: {type(exc).__name__}",
                category=AIErrorCategory.NETWORK_ERROR,
                status_code=None,
                provider=self.provider_name,
                model=self.model_name,
                retryable=True,
            ) from exc

        except AIProviderException:
            raise

        except Exception as exc:
            latency_ms = int((time.perf_counter() - start_time) * 1000)
            logger.error(
                "[SelfHostedQwen] Unexpected error: %s",
                type(exc).__name__,
                exc_info=True,
            )
            raise AIProviderException(
                f"Unexpected error from Qwen provider: {type(exc).__name__}",
                category=AIErrorCategory.SERVER_ERROR,
                status_code=500,
                provider=self.provider_name,
                model=self.model_name,
                retryable=False,
            ) from exc

    async def extract_intent(self, query: str) -> Dict[str, Any]:
        """
        Extracts structured shopping intent using the strict Qwen schema and validation layer.
        """
        from ..qwen_intent import extract_intent_qwen_service
        return await extract_intent_qwen_service(query, qwen_provider=self)

    def _parse_success(
        self, resp: "httpx.Response", latency_ms: int
    ) -> AIProviderResponse:
        """
        Parse the Qwen server success response.

        Expected shape: {"response": "...", "model": "Qwen3-8B"}
        Or backwards compatible: {"answer": "...", "model": "Qwen3-8B"}
        """
        try:
            data = resp.json()
        except Exception:
            raise AIProviderException(
                "Qwen server returned HTTP 200 but body is not valid JSON.",
                category=AIErrorCategory.INVALID_RESPONSE,
                status_code=200,
                provider=self.provider_name,
                model=self.model_name,
                retryable=True,
            )

        if not isinstance(data, dict):
            raise AIProviderException(
                "Qwen server returned HTTP 200 but JSON is not an object.",
                category=AIErrorCategory.INVALID_RESPONSE,
                status_code=200,
                provider=self.provider_name,
                model=self.model_name,
                retryable=True,
            )

        # Primary key: "response", fallback: "answer", "content", "result", or "choices"
        content = data.get(_EXPECTED_RESPONSE_KEY)
        if content is None:
            content = data.get(_EXPECTED_ANSWER_KEY)
        if content is None:
            content = data.get("content")
        if content is None:
            content = data.get("result")
        if content is None:
            choices = data.get("choices", [])
            if choices and isinstance(choices, list) and choices:
                content = choices[0].get("message", {}).get("content", "")

        if content is None:
            content = str(data)

        if isinstance(content, dict):
            import json as _json
            content = _json.dumps(content)
        elif not isinstance(content, str):
            content = str(content)

        content = content.strip()
        if not content:
            content = str(data)

        reported_model = str(data.get(_EXPECTED_MODEL_KEY, self.model_name)).strip() or self.model_name

        logger.info(
            "[SelfHostedQwen] Response received (model=%s, latency=%dms, answer_len=%d).",
            reported_model,
            latency_ms,
            len(content),
        )

        return AIProviderResponse(
            content=content,
            provider_name=self.provider_name,
            model_name=reported_model,
            latency_ms=latency_ms,
            raw_response=data,
        )

    async def complete(
        self,
        messages: List[Dict[str, str]],
        max_tokens: Optional[int] = None,
        timeout: Optional[float] = None,
    ) -> Any:
        """Override complete() to route through our generate() directly."""
        from ..base import ProviderResult

        resp = await self.generate(messages=messages, temperature=0.2, timeout=timeout)
        return ProviderResult(
            content=resp.content,
            provider=resp.provider_name,
            model=resp.model_name,
            latency_ms=resp.latency_ms,
            raw_response=resp.raw_response,
            fallback_used=resp.fallback_used,
            attempt_count=resp.attempt_count,
        )


# --------------------------------------------------------------------------- #
# Health check helper (used by the backend health endpoint)                   #
# --------------------------------------------------------------------------- #

async def check_qwen_health(
    base_url: Optional[str] = None,
    timeout_seconds: float = 10.0,
) -> Dict[str, Any]:
    """
    Probe GET {BASE_URL}/health on the self-hosted Qwen server.

    Returns a status dict – NEVER raises.
    """
    provider = SelfHostedQwenProvider(base_url=base_url)
    if not provider.is_configured():
        return {
            "provider": _PROVIDER_NAME,
            "role": _PROVIDER_ROLE,
            "status": "disabled",
            "detail": "SELF_HOSTED_QWEN_ENABLED is false or BASE_URL is not set.",
            "latency_ms": 0,
        }

    health_url = f"{provider.base_url}/health"
    start = time.perf_counter()
    try:
        async with httpx.AsyncClient(timeout=timeout_seconds, verify=True) as client:
            resp = await client.get(health_url)
        latency_ms = int((time.perf_counter() - start) * 1000)

        if resp.status_code == 200:
            try:
                body = resp.json() if isinstance(resp.json(), dict) else {}
            except Exception:
                body = {}
            return {
                "provider": _PROVIDER_NAME,
                "role": _PROVIDER_ROLE,
                "status": "available",
                "model": body.get("model", "Qwen3-8B"),
                "mode": body.get("mode", "strict-intent-extraction"),
                "cuda": body.get("cuda", True),
                "detail": f"Qwen health endpoint responded OK in {latency_ms}ms.",
                "latency_ms": latency_ms,
            }
        else:
            return {
                "provider": _PROVIDER_NAME,
                "role": _PROVIDER_ROLE,
                "status": "unavailable",
                "detail": f"Qwen health endpoint returned HTTP {resp.status_code}.",
                "latency_ms": latency_ms,
            }

    except httpx.TimeoutException:
        latency_ms = int((time.perf_counter() - start) * 1000)
        logger.warning("[SelfHostedQwen] Health check timed out after %.1fs.", timeout_seconds)
        return {
            "provider": _PROVIDER_NAME,
            "role": _PROVIDER_ROLE,
            "status": "unavailable",
            "detail": f"Health check timed out after {timeout_seconds}s.",
            "latency_ms": latency_ms,
        }
    except httpx.RequestError as exc:
        latency_ms = int((time.perf_counter() - start) * 1000)
        logger.warning("[SelfHostedQwen] Health check connection error: %s", type(exc).__name__)
        return {
            "provider": _PROVIDER_NAME,
            "role": _PROVIDER_ROLE,
            "status": "unavailable",
            "detail": f"Cannot reach Qwen server: {type(exc).__name__}.",
            "latency_ms": latency_ms,
        }
    except Exception as exc:
        latency_ms = int((time.perf_counter() - start) * 1000)
        logger.error("[SelfHostedQwen] Health check unexpected error: %s", type(exc).__name__, exc_info=True)
        return {
            "provider": _PROVIDER_NAME,
            "role": _PROVIDER_ROLE,
            "status": "unavailable",
            "detail": f"Unexpected health check error: {type(exc).__name__}.",
            "latency_ms": latency_ms,
        }
