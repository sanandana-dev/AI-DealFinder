"""
In-memory circuit breaker and health tracker for AI Providers.
Zero SQLite lock contention.
State transitions: CLOSED -> OPEN (on consecutive failures) -> HALF-OPEN (probe after cooldown).
"""
from __future__ import annotations

import time
import logging
from enum import Enum
from typing import Dict, Optional

from ..config import settings

logger = logging.getLogger("dealfinder.ai.health")


class CircuitState(str, Enum):
    CLOSED = "CLOSED"         # Normal operation
    OPEN = "OPEN"             # Tripped; failing fast during cooldown
    HALF_OPEN = "HALF_OPEN"   # Probing with a single request


class ProviderCircuitBreaker:
    """Per-provider in-memory circuit breaker."""

    def __init__(
        self,
        provider_name: str,
        failure_threshold: int = 3,
        cooldown_seconds: float = 60.0,
    ) -> None:
        self.provider_name = provider_name
        self.failure_threshold = failure_threshold
        self.cooldown_seconds = cooldown_seconds
        self.state = CircuitState.CLOSED
        self.consecutive_failures = 0
        self.opened_at: Optional[float] = None
        self.success_count = 0
        self.failure_count = 0

    def is_available(self) -> bool:
        """Returns True if provider can accept a request."""
        now = time.monotonic()
        if self.state == CircuitState.CLOSED:
            return True

        if self.state == CircuitState.OPEN:
            cooldown = getattr(settings, "ai_provider_cooldown_seconds", self.cooldown_seconds)
            if self.opened_at and (now - self.opened_at) >= cooldown:
                # Transition to HALF_OPEN probe
                self.state = CircuitState.HALF_OPEN
                logger.info("[CircuitBreaker] %s transitioned OPEN -> HALF_OPEN (probe allowed)", self.provider_name)
                return True
            return False

        # In HALF_OPEN, allow probe
        return True

    def record_success(self) -> None:
        """Record a successful provider execution."""
        self.consecutive_failures = 0
        self.success_count += 1
        if self.state != CircuitState.CLOSED:
            logger.info("[CircuitBreaker] %s recovered -> CLOSED", self.provider_name)
            self.state = CircuitState.CLOSED
            self.opened_at = None

    def record_failure(self) -> None:
        """Record a provider execution failure."""
        self.consecutive_failures += 1
        self.failure_count += 1

        if self.state == CircuitState.HALF_OPEN:
            # Probe failed -> back to OPEN immediately
            self.state = CircuitState.OPEN
            self.opened_at = time.monotonic()
            logger.warning("[CircuitBreaker] %s probe failed -> returned to OPEN", self.provider_name)
        elif self.state == CircuitState.CLOSED and self.consecutive_failures >= self.failure_threshold:
            self.state = CircuitState.OPEN
            self.opened_at = time.monotonic()
            logger.warning(
                "[CircuitBreaker] %s tripped CLOSED -> OPEN after %d consecutive failures",
                self.provider_name,
                self.consecutive_failures,
            )

    def to_dict(self) -> Dict[str, Any]:
        return {
            "provider": self.provider_name,
            "state": self.state.value,
            "consecutive_failures": self.consecutive_failures,
            "total_successes": self.success_count,
            "total_failures": self.failure_count,
            "opened_at": self.opened_at,
        }


class HealthRegistry:
    """Registry managing circuit breakers for all AI providers."""

    def __init__(self) -> None:
        self._breakers: Dict[str, ProviderCircuitBreaker] = {}

    def get_breaker(self, provider_name: str) -> ProviderCircuitBreaker:
        name = provider_name.lower().strip()
        if name not in self._breakers:
            self._breakers[name] = ProviderCircuitBreaker(name)
        return self._breakers[name]

    def is_available(self, provider_name: str) -> bool:
        return self.get_breaker(provider_name).is_available()

    def record_success(self, provider_name: str) -> None:
        self.get_breaker(provider_name).record_success()

    def record_failure(self, provider_name: str) -> None:
        self.get_breaker(provider_name).record_failure()

    def get_all_status(self) -> Dict[str, Dict[str, Any]]:
        return {k: v.to_dict() for k, v in self._breakers.items()}


# Global singleton instance
circuit_registry = HealthRegistry()
