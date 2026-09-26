"""
Provider Health Manager and Circuit Breaker for DealFinder AI.
Tracks health, response latency, cooldowns, consecutive failures, and recovery probes.
"""
from __future__ import annotations

import logging
import time
from dataclasses import dataclass, field
from enum import Enum
from typing import Any, Dict, Optional

from .base import AIErrorCategory

logger = logging.getLogger("dealfinder.ai.health")


class ProviderStatus(str, Enum):
    HEALTHY = "healthy"
    COOLDOWN = "cooldown"
    UNAVAILABLE = "unavailable"
    PROBING = "probing"


@dataclass
class ProviderHealthRecord:
    provider: str
    model: str
    status: ProviderStatus = ProviderStatus.HEALTHY
    consecutive_failures: int = 0
    total_failures: int = 0
    total_successes: int = 0
    last_failure_time: Optional[float] = None
    last_failure_error: Optional[str] = None
    last_failure_status_code: Optional[int] = None
    last_success_time: Optional[float] = None
    cooldown_until: Optional[float] = None
    last_latency_ms: int = 0

    def to_dict(self) -> Dict[str, Any]:
        return {
            "provider": self.provider,
            "model": self.model,
            "status": self.status.value,
            "consecutive_failures": self.consecutive_failures,
            "total_failures": self.total_failures,
            "total_successes": self.total_successes,
            "last_failure_time": self.last_failure_time,
            "last_failure_error": self.last_failure_error,
            "last_failure_status_code": self.last_failure_status_code,
            "last_success_time": self.last_success_time,
            "cooldown_until": self.cooldown_until,
            "last_latency_ms": self.last_latency_ms,
        }


class ProviderHealthManager:
    """
    Maintains operational health state for all AI providers and models.
    Implements an adaptive circuit-breaker pattern with cooldown and recovery probes.
    """

    def __init__(self, failure_threshold: int = 2) -> None:
        self.failure_threshold = failure_threshold
        self._records: Dict[str, ProviderHealthRecord] = {}

    def _get_key(self, provider: str, model: Optional[str] = None) -> str:
        prov = (provider or "unknown").strip().lower()
        mod = (model or "*").strip()
        return f"{prov}:{mod}"

    def get_or_create_record(self, provider: str, model: Optional[str] = None) -> ProviderHealthRecord:
        key = self._get_key(provider, model)
        if key not in self._records:
            self._records[key] = ProviderHealthRecord(
                provider=(provider or "unknown").strip().lower(),
                model=(model or "*").strip(),
            )
        return self._records[key]

    def is_available(self, provider: str, model: Optional[str] = None) -> bool:
        """
        Check if a provider/model is eligible to handle requests.
        Handles automatic cooldown expiration and recovery probe state.
        """
        record = self.get_or_create_record(provider, model)
        now = time.time()

        if record.status == ProviderStatus.UNAVAILABLE:
            return False

        if record.status == ProviderStatus.COOLDOWN:
            if record.cooldown_until and now >= record.cooldown_until:
                # Cooldown has elapsed -> transition to PROBING to test recovery
                record.status = ProviderStatus.PROBING
                logger.info(
                    "[ProviderHealthManager] Provider %s:%s cooldown expired. Transitioned to PROBING.",
                    record.provider,
                    record.model,
                )
                return True
            return False

        return True

    def record_success(self, provider: str, model: str, latency_ms: int) -> None:
        """Record a successful execution, recovering the provider to HEALTHY status."""
        now = time.time()
        record = self.get_or_create_record(provider, model)
        was_probing_or_cooldown = record.status in (ProviderStatus.PROBING, ProviderStatus.COOLDOWN)

        record.status = ProviderStatus.HEALTHY
        record.consecutive_failures = 0
        record.total_successes += 1
        record.last_success_time = now
        record.cooldown_until = None
        record.last_latency_ms = latency_ms

        # Also update provider-wide wildcard record
        wildcard = self.get_or_create_record(provider, "*")
        wildcard.status = ProviderStatus.HEALTHY
        wildcard.consecutive_failures = 0
        wildcard.total_successes += 1
        wildcard.last_success_time = now
        wildcard.cooldown_until = None
        wildcard.last_latency_ms = latency_ms

        if was_probing_or_cooldown:
            logger.info(
                "[ProviderHealthManager] Provider %s:%s probe SUCCESS. Fully recovered to HEALTHY.",
                provider,
                model,
            )

    def record_failure(
        self,
        provider: str,
        model: str,
        category: AIErrorCategory,
        status_code: Optional[int] = None,
        error_msg: str = "",
        cooldown_seconds: float = 60.0,
    ) -> None:
        """
        Record a provider failure with intelligent status degradation:
        - 401/403 (AUTH_ERROR/PERMISSION_ERROR) -> UNAVAILABLE (no retry/probe)
        - 404 (NOT_FOUND) -> COOLDOWN for specific model
        - 429 (RATE_LIMIT) -> immediate COOLDOWN
        - 500/502/503/timeout/network -> increment failures, trigger COOLDOWN if threshold reached
        """
        now = time.time()
        record = self.get_or_create_record(provider, model)
        wildcard = self.get_or_create_record(provider, "*")

        record.total_failures += 1
        record.consecutive_failures += 1
        record.last_failure_time = now
        record.last_failure_error = error_msg
        record.last_failure_status_code = status_code

        wildcard.total_failures += 1
        wildcard.consecutive_failures += 1
        wildcard.last_failure_time = now
        wildcard.last_failure_error = error_msg
        wildcard.last_failure_status_code = status_code

        # 1. Authentication or Quota Permission failure -> UNAVAILABLE
        if category in (AIErrorCategory.AUTH_ERROR, AIErrorCategory.PERMISSION_ERROR) or status_code in (401, 403):
            record.status = ProviderStatus.UNAVAILABLE
            wildcard.status = ProviderStatus.UNAVAILABLE
            logger.warning(
                "[ProviderHealthManager] Provider %s marked UNAVAILABLE due to auth/permission error (HTTP %s): %s",
                provider,
                status_code,
                error_msg,
            )
            return

        # 2. Rate Limit (429) -> Immediate COOLDOWN
        if category == AIErrorCategory.RATE_LIMIT or status_code == 429:
            cooldown_expiry = now + cooldown_seconds
            record.status = ProviderStatus.COOLDOWN
            record.cooldown_until = cooldown_expiry
            wildcard.status = ProviderStatus.COOLDOWN
            wildcard.cooldown_until = cooldown_expiry
            logger.warning(
                "[ProviderHealthManager] Provider %s:%s rate limited (429). Placed in COOLDOWN for %.1fs until %.1f",
                provider,
                model,
                cooldown_seconds,
                cooldown_expiry,
            )
            return

        # 3. Model Not Found (404) -> Model-specific COOLDOWN
        if category == AIErrorCategory.NOT_FOUND or status_code == 404:
            cooldown_expiry = now + cooldown_seconds
            record.status = ProviderStatus.COOLDOWN
            record.cooldown_until = cooldown_expiry
            logger.warning(
                "[ProviderHealthManager] Model %s for provider %s not found (404). Placed in COOLDOWN.",
                model,
                provider,
            )
            return

        # 4. Repeated 5xx / timeout / network failures -> COOLDOWN if threshold exceeded
        if record.consecutive_failures >= self.failure_threshold:
            cooldown_expiry = now + cooldown_seconds
            record.status = ProviderStatus.COOLDOWN
            record.cooldown_until = cooldown_expiry
            wildcard.status = ProviderStatus.COOLDOWN
            wildcard.cooldown_until = cooldown_expiry
            logger.warning(
                "[ProviderHealthManager] Provider %s:%s exceeded failure threshold (%d). Placed in COOLDOWN for %.1fs",
                provider,
                model,
                record.consecutive_failures,
                cooldown_seconds,
            )

    def get_status(self, provider: str, model: Optional[str] = None) -> Dict[str, Any]:
        record = self.get_or_create_record(provider, model)
        return record.to_dict()

    def get_all_statuses(self) -> Dict[str, Any]:
        return {k: v.to_dict() for k, v in self._records.items()}

    def reset(self, provider: Optional[str] = None) -> None:
        """Reset health metrics (useful in test teardown or administrative recovery)."""
        if provider:
            prefix = (provider or "").strip().lower() + ":"
            keys_to_del = [k for k in self._records if k.startswith(prefix)]
            for k in keys_to_del:
                del self._records[k]
        else:
            self._records.clear()


# Global singleton instance
provider_health_manager = ProviderHealthManager()
