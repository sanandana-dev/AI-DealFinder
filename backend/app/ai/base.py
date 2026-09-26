"""
Base contracts and error taxonomy for the DealFinder Multi-Provider AI Gateway.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum
from typing import Any, Dict, List, Optional


class AIErrorCategory(str, Enum):
    AUTH_ERROR = "AUTH_ERROR"               # 401: Invalid or missing API key
    PERMISSION_ERROR = "PERMISSION_ERROR"   # 403: Forbidden / quota tier restriction
    NOT_FOUND = "NOT_FOUND"                 # 404: Model or endpoint does not exist
    TIMEOUT = "TIMEOUT"                     # 408 / Client Timeout
    RATE_LIMIT = "RATE_LIMIT"               # 429: Too Many Requests / TPM / RPM limit
    SERVER_ERROR = "SERVER_ERROR"           # 500: Internal provider failure
    UNAVAILABLE = "UNAVAILABLE"             # 502/503/504: Provider temporarily unreachable
    NETWORK_ERROR = "NETWORK_ERROR"         # DNS / Connection failure
    INVALID_RESPONSE = "INVALID_RESPONSE"   # Empty or malformed non-JSON output


def classify_http_status(status_code: int) -> AIErrorCategory:
    if status_code == 401:
        return AIErrorCategory.AUTH_ERROR
    elif status_code == 403:
        return AIErrorCategory.PERMISSION_ERROR
    elif status_code == 404:
        return AIErrorCategory.NOT_FOUND
    elif status_code == 408:
        return AIErrorCategory.TIMEOUT
    elif status_code == 429:
        return AIErrorCategory.RATE_LIMIT
    elif status_code == 500:
        return AIErrorCategory.SERVER_ERROR
    elif status_code in (502, 503, 504):
        return AIErrorCategory.UNAVAILABLE
    elif status_code >= 500:
        return AIErrorCategory.SERVER_ERROR
    return AIErrorCategory.NETWORK_ERROR


def is_retryable_category(category: AIErrorCategory) -> bool:
    """Determine whether an error category warrants a short backoff retry."""
    return category in (
        AIErrorCategory.TIMEOUT,
        AIErrorCategory.RATE_LIMIT,
        AIErrorCategory.SERVER_ERROR,
        AIErrorCategory.UNAVAILABLE,
        AIErrorCategory.NETWORK_ERROR,
    )


class AIProviderException(Exception):
    """Normalized exception representing any provider failure."""

    def __init__(
        self,
        message: str,
        category: AIErrorCategory,
        status_code: Optional[int] = None,
        provider: str = "unknown",
        model: str = "unknown",
        retryable: Optional[bool] = None,
    ) -> None:
        super().__init__(f"[{provider}:{model}] {category.value} (HTTP {status_code}): {message}")
        self.message = message
        self.category = category
        self.status_code = status_code
        self.provider = provider
        self.model = model
        self.retryable = is_retryable_category(category) if retryable is None else retryable


@dataclass
class AIProviderResponse:
    content: str
    provider_name: str
    model_name: str
    latency_ms: int
    raw_response: Dict[str, Any] = field(default_factory=dict)
    fallback_used: bool = False
    attempt_count: int = 1

    @property
    def response(self) -> str:
        """Alias for content to provide seamless internal API compatibility."""
        return self.content

    @property
    def latency(self) -> float:
        """Latency in seconds."""
        return self.latency_ms / 1000.0


class BaseAIProvider:
    """Abstract base class for all AI providers."""

    def __init__(self, provider_name: str, model_name: str, api_key: str = "", timeout_seconds: float = 12.0) -> None:
        self.provider_name = provider_name
        self.model_name = model_name
        self.api_key = api_key
        self.timeout_seconds = timeout_seconds

    def is_configured(self) -> bool:
        """Check if provider has the required credentials or environment setup."""
        return bool(self.api_key and self.api_key.strip())

    async def generate(
        self,
        messages: List[Dict[str, str]],
        temperature: float = 0.2,
        response_format: Optional[str] = "json",
    ) -> AIProviderResponse:
        """Generate a chat completion response from the provider."""
        raise NotImplementedError
