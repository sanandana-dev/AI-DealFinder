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


from typing import Optional, Union


def record_adapter_result(
    store_id: str,
    status_or_success: Union[str, bool] = True,
    latency_ms: float = 0.0,
    success: Optional[bool] = None,
) -> None:
    """Call this after every adapter.search() to update health with granular status and latency."""
    if success is not None:
        status_or_success = success
    if isinstance(status_or_success, bool):
        status = "success" if status_or_success else "network_error"
        is_success = status_or_success
    else:
        status = str(status_or_success).lower()
        is_success = status in ("success", "no_results")

    db.update_source_health_metrics(store_id, status=status, latency_ms=latency_ms)

    if not is_success:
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
