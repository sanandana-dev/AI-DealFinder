"""
Abstract base class and standardized types for Virtual Try-On providers.
"""
from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass
from enum import Enum
from typing import Optional


class TryOnError(str, Enum):
    GARMENT_IMAGE_UNAVAILABLE = "GARMENT_IMAGE_UNAVAILABLE"
    PERSON_NOT_DETECTED = "PERSON_NOT_DETECTED"
    PROVIDER_TIMEOUT = "PROVIDER_TIMEOUT"
    PROVIDER_BUSY = "PROVIDER_BUSY"
    QUOTA_EXCEEDED = "QUOTA_EXCEEDED"
    CONTENT_REJECTED = "CONTENT_REJECTED"
    INVALID_IMAGE = "INVALID_IMAGE"
    NETWORK_ERROR = "NETWORK_ERROR"
    INTERNAL_ERROR = "INTERNAL_ERROR"


class ProviderStatus(str, Enum):
    QUEUED = "queued"
    PREPARING = "preparing"
    GENERATING = "generating"
    DONE = "done"
    FAILED = "failed"
    CANCELLED = "cancelled"


@dataclass
class TryOnProviderResult:
    status: ProviderStatus
    result_bytes: Optional[bytes] = None
    error_code: Optional[TryOnError] = None
    error_message: Optional[str] = None
    progress_pct: int = 0
    cost_units: float = 1.0


class TryOnProvider(ABC):
    @property
    @abstractmethod
    def name(self) -> str:
        """Provider identifier (e.g. 'fashn')."""
        pass

    @abstractmethod
    async def submit(
        self,
        person_bytes: bytes,
        garment_bytes: bytes,
        category: str,
        **kwargs
    ) -> str:
        """Submits try-on generation job. Returns external provider job ID."""
        pass

    @abstractmethod
    async def poll(self, provider_job_id: str) -> TryOnProviderResult:
        """Polls current status of job from provider."""
        pass

    @abstractmethod
    async def cancel(self, provider_job_id: str) -> bool:
        """Attempts to cancel in-flight job."""
        pass
