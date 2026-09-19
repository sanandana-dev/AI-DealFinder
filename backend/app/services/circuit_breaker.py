"""
Simple circuit breaker for store adapters.
States:
  CLOSED: normal operation
  OPEN: paused after N consecutive failures
  HALF_OPEN: single test request after cooldown
Tracks state in SQLite source_health table.
"""
from __future__ import annotations

import logging
from datetime import datetime, timedelta, timezone

from .. import db
from ..config import settings

logger = logging.getLogger("dealfinder.circuit_breaker")


def record_adapter_result(store_id: str, success: bool) -> None:
    """Call this after every adapter.search() to update health."""
    db.update_source_health(store_id, success)
    if not success:
        health = db.get_source_health(store_id)
        consecutive = health["consecutive_failures"] if health else 1
        threshold = settings.circuit_breaker_failure_threshold
        cooldown = settings.circuit_breaker_cooldown_minutes
        if consecutive >= threshold:
            pause_until = (datetime.now(timezone.utc) + timedelta(minutes=cooldown)).isoformat()
            db.pause_store(store_id, pause_until)
            logger.warning(
                "store %s paused until %s after %d consecutive failures",
                store_id,
                pause_until,
                consecutive,
            )
    else:
        db.reset_circuit_breaker(store_id)


def is_adapter_available(store_id: str) -> bool:
    """Return True if the adapter should be called this cycle."""
    health = db.get_source_health(store_id)
    if not health:
        return True
    if not health.get("is_paused"):
        return True
    pause_until = health.get("pause_until")
    if pause_until:
        try:
            if datetime.fromisoformat(pause_until) <= datetime.now(timezone.utc):
                db.reset_circuit_breaker(store_id)
                return True
        except Exception:
            return True
    return False
