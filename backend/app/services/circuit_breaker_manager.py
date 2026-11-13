"""
Resilient Circuit Breaker Manager for Retailer Integrations.

Maintains in-memory and database-backed circuit breaker states for external retailers.
Protects search paths from slow or failing external calls and fast-fails requests
when upstream stores return 429 (Too Many Requests) or consecutive 5xx errors.
"""
from __future__ import annotations

import asyncio
import logging
from datetime import datetime, timedelta, timezone
from typing import Dict, Optional, Tuple

from app import db
from app.models import PriceObservation, VerificationStatus

logger = logging.getLogger("dealfinder.services.circuit_breaker_manager")

COOLDOWN_MINUTES_DEFAULT = 30
CONSECUTIVE_5XX_THRESHOLD = 3

RETAILER_CANONICAL_NAMES: Dict[str, str] = {
    "amazon": "Amazon",
    "amazon-in": "Amazon",
    "amazon india": "Amazon",
    "flipkart": "Flipkart",
    "croma": "Croma",
    "tatacliq": "Tata CLiQ",
    "tata cliq": "Tata CLiQ",
    "ajio": "AJIO",
    "reliance": "Reliance Digital",
    "reliance digital": "Reliance Digital",
    "reliance_digital": "Reliance Digital",
    "snapdeal": "Snapdeal",
}


def canonical_retailer_name(name: str) -> str:
    cleaned = name.lower().replace("_", " ").strip()
    return RETAILER_CANONICAL_NAMES.get(cleaned, name.title())


class CircuitBreakerManager:
    """Manages circuit breaker states for retailer integrations."""

    def __init__(self, cooldown_minutes: int = COOLDOWN_MINUTES_DEFAULT):
        self.cooldown_minutes = cooldown_minutes
        self._memory_states: Dict[str, Dict] = {}
        self._probe_locks: Dict[str, asyncio.Lock] = {}
        self._lock = asyncio.Lock()

    def _get_probe_lock(self, retailer: str) -> asyncio.Lock:
        canon = canonical_retailer_name(retailer)
        if canon not in self._probe_locks:
            self._probe_locks[canon] = asyncio.Lock()
        return self._probe_locks[canon]

    def _load_db_state(self, retailer: str) -> Dict:
        canon = canonical_retailer_name(retailer)
        try:
            row = db.get_retailer_circuit_state(canon)
            if row:
                return {
                    "retailer_name": row.get("retailer_name", canon),
                    "state": row.get("state", "CLOSED"),
                    "failure_count": int(row.get("failure_count") or 0),
                    "cooldown_until": row.get("cooldown_until"),
                    "last_error_status": row.get("last_error_status"),
                    "updated_at": row.get("updated_at"),
                }
        except Exception as exc:
            logger.warning("Error reading circuit state for %s from db: %s", canon, exc)

        return {
            "retailer_name": canon,
            "state": "CLOSED",
            "failure_count": 0,
            "cooldown_until": None,
            "last_error_status": None,
            "updated_at": datetime.now(timezone.utc).isoformat(),
        }

    def _persist_state(self, state_dict: Dict) -> None:
        try:
            db.set_retailer_circuit_state(
                retailer_name=state_dict["retailer_name"],
                state=state_dict["state"],
                failure_count=state_dict["failure_count"],
                cooldown_until=state_dict["cooldown_until"],
                last_error_status=state_dict["last_error_status"],
            )
        except Exception as exc:
            logger.warning("Error persisting circuit state for %s: %s", state_dict.get("retailer_name"), exc)

    def get_state(self, retailer: str) -> str:
        """Return the current circuit state: CLOSED, OPEN, or HALF_OPEN."""
        canon = canonical_retailer_name(retailer)
        mem = self._memory_states.get(canon)
        if not mem:
            mem = self._load_db_state(canon)
            self._memory_states[canon] = mem

        state = mem.get("state", "CLOSED")
        cooldown_until = mem.get("cooldown_until")

        if state == "OPEN" and cooldown_until:
            try:
                cooldown_dt = datetime.fromisoformat(cooldown_until)
                if datetime.now(timezone.utc) >= cooldown_dt:
                    # Cooldown has expired -> transition to HALF_OPEN
                    mem["state"] = "HALF_OPEN"
                    self._persist_state(mem)
                    logger.info("Circuit breaker for %s transitioned from OPEN to HALF_OPEN (cooldown expired)", canon)
                    return "HALF_OPEN"
            except Exception:
                pass

        return mem.get("state", "CLOSED")

    def can_execute(self, retailer: str) -> bool:
        """Check whether an outbound request is permitted for this retailer."""
        current_state = self.get_state(retailer)
        canon = canonical_retailer_name(retailer)

        if current_state == "CLOSED":
            return True

        if current_state == "OPEN":
            return False

        if current_state == "HALF_OPEN":
            # In HALF_OPEN, only allow one canary probe request through
            probe_lock = self._get_probe_lock(canon)
            if probe_lock.locked():
                return False
            # If not locked, probe request will acquire lock during execution
            return True

        return True

    def record_success(self, retailer: str) -> None:
        """Record a successful response, resetting failures and setting state to CLOSED."""
        canon = canonical_retailer_name(retailer)
        mem = self._memory_states.get(canon) or self._load_db_state(canon)
        mem["state"] = "CLOSED"
        mem["failure_count"] = 0
        mem["cooldown_until"] = None
        mem["last_error_status"] = 200
        mem["updated_at"] = datetime.now(timezone.utc).isoformat()
        self._memory_states[canon] = mem
        self._persist_state(mem)
        logger.info("Circuit breaker for %s reset to CLOSED after successful request", canon)

    def record_failure(self, retailer: str, status_code: int) -> None:
        """Record an error response.
        
        - HTTP 429 immediately trips the circuit to OPEN (30 min cooldown).
        - HTTP 5xx increments failure count; trips to OPEN on reaching threshold (3).
        """
        canon = canonical_retailer_name(retailer)
        mem = self._memory_states.get(canon) or self._load_db_state(canon)
        mem["last_error_status"] = status_code
        now = datetime.now(timezone.utc)

        if status_code == 429:
            # Immediate trip on rate limit
            mem["state"] = "OPEN"
            mem["failure_count"] = mem.get("failure_count", 0) + 1
            mem["cooldown_until"] = (now + timedelta(minutes=self.cooldown_minutes)).isoformat()
            mem["updated_at"] = now.isoformat()
            self._memory_states[canon] = mem
            self._persist_state(mem)
            logger.warning(
                "Circuit breaker for %s TRIPPED to OPEN due to HTTP 429 Rate Limit. Cooldown until %s",
                canon,
                mem["cooldown_until"],
            )
            return

        if 500 <= status_code < 600:
            count = mem.get("failure_count", 0) + 1
            mem["failure_count"] = count
            if count >= CONSECUTIVE_5XX_THRESHOLD or mem.get("state") == "HALF_OPEN":
                mem["state"] = "OPEN"
                mem["cooldown_until"] = (now + timedelta(minutes=self.cooldown_minutes)).isoformat()
                logger.warning(
                    "Circuit breaker for %s TRIPPED to OPEN after %d consecutive 5xx errors. Cooldown until %s",
                    canon,
                    count,
                    mem["cooldown_until"],
                )
            mem["updated_at"] = now.isoformat()
            self._memory_states[canon] = mem
            self._persist_state(mem)
            return

        # For other errors in HALF_OPEN, immediately trip back to OPEN
        if mem.get("state") == "HALF_OPEN":
            mem["state"] = "OPEN"
            mem["cooldown_until"] = (now + timedelta(minutes=self.cooldown_minutes)).isoformat()
            mem["updated_at"] = now.isoformat()
            self._memory_states[canon] = mem
            self._persist_state(mem)
            logger.warning("Canary probe for %s failed with status %d; circuit returned to OPEN", canon, status_code)

    def trip(self, retailer: str, status_code: int = 429, cooldown_minutes: Optional[int] = None) -> None:
        """Manually trip a retailer circuit breaker to OPEN."""
        cd = cooldown_minutes or self.cooldown_minutes
        canon = canonical_retailer_name(retailer)
        now = datetime.now(timezone.utc)
        mem = {
            "retailer_name": canon,
            "state": "OPEN",
            "failure_count": CONSECUTIVE_5XX_THRESHOLD,
            "cooldown_until": (now + timedelta(minutes=cd)).isoformat(),
            "last_error_status": status_code,
            "updated_at": now.isoformat(),
        }
        self._memory_states[canon] = mem
        self._persist_state(mem)
        logger.warning("Manually tripped circuit breaker for %s to OPEN for %d minutes", canon, cd)

    def reset(self, retailer: str) -> None:
        """Manually reset a retailer circuit breaker to CLOSED."""
        self.record_success(retailer)

    def get_cached_price_on_rate_limit(
        self, product_id: str, retailer_name: str
    ) -> Optional[PriceObservation]:
        """When circuit is OPEN or retailer rate limited, fast-fail and return cached price tagged RATE_LIMITED."""
        canon = canonical_retailer_name(retailer_name)
        try:
            observations = db.get_latest_price_observations(product_id)
            for obs in observations:
                if canonical_retailer_name(obs.get("retailer_name", "")) == canon:
                    return PriceObservation(
                        id=obs.get("id"),
                        product_id=product_id,
                        retailer_name=canon,
                        price=float(obs.get("price") or 0.0),
                        currency=obs.get("currency") or "INR",
                        in_stock=bool(obs.get("in_stock", 1)),
                        source_type=obs.get("source_type") or "CACHED_OBSERVATION",
                        verification_status=VerificationStatus.RATE_LIMITED.value,
                        data_freshness=f"Rate Limited (cached from {obs.get('observed_at', '')[:16]})",
                        observed_at=obs.get("observed_at") or datetime.now(timezone.utc).isoformat(),
                    )
        except Exception as exc:
            logger.warning("Error fetching cached price observation for %s / %s: %s", product_id, canon, exc)

        return None


# Global singleton instance
circuit_breaker_manager = CircuitBreakerManager()

