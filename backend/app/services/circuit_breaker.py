"""
Circuit breaker for store adapters.
States:
  CLOSED: normal operation, all requests proceed
  OPEN: paused after N consecutive failures until cooldown expires
  HALF_OPEN: single test request allowed after cooldown to verify recovery
Tracks state in SQLite source_health table.
"""
from __future__ import annotations

import logging
from datetime import datetime, timedelta, timezone
from typing import Dict, List, Optional, Union

from .. import db
from ..config import settings

logger = logging.getLogger("dealfinder.circuit_breaker")

# In-memory tracking of ongoing probes for HALF_OPEN adapters to avoid dogpiling
_half_open_probes: set[str] = set()


def get_circuit_state(store_id: str) -> str:
    """Return circuit breaker state: CLOSED, OPEN, or HALF_OPEN."""
    health = db.get_source_health(store_id)
    if not health or not health.get("is_paused"):
        return "CLOSED"

    pause_until = health.get("pause_until")
    if not pause_until:
        return "CLOSED"

    try:
        until_dt = datetime.fromisoformat(pause_until)
        if until_dt.tzinfo is None:
            until_dt = until_dt.replace(tzinfo=timezone.utc)
        now_dt = datetime.now(timezone.utc)
        if now_dt >= until_dt:
            return "HALF_OPEN"
        return "OPEN"
    except Exception:
        return "CLOSED"


def record_adapter_result(
    store_id: str,
    status_or_success: Union[str, bool] = True,
    latency_ms: float = 0.0,
    success: Optional[bool] = None,
    error_message: Optional[str] = None,
) -> None:
    """
    Update adapter health metrics, handle consecutive failures, and transition
    between CLOSED, OPEN, and HALF_OPEN states.
    """
    if success is not None:
        status_or_success = success
    if isinstance(status_or_success, bool):
        status = "success" if status_or_success else "network_error"
        is_success = status_or_success
    else:
        status = str(status_or_success).lower()
        is_success = status in ("success", "no_results")

    # Release probe lock if this was a half-open probe
    _half_open_probes.discard(store_id)

    db.update_source_health_metrics(store_id, status=status, latency_ms=latency_ms)

    health = db.get_source_health(store_id) or {}
    was_paused = bool(health.get("is_paused"))

    if is_success:
        if was_paused or health.get("consecutive_failures", 0) > 0:
            logger.info(
                "[CIRCUIT_BREAKER] Adapter '%s' recovered successfully. Resetting circuit breaker to CLOSED.",
                store_id,
            )
        db.reset_circuit_breaker(store_id)
    else:
        consecutive = health.get("consecutive_failures", 1)
        threshold = max(1, getattr(settings, "circuit_breaker_failure_threshold", 3))
        cooldown_mins = max(1, getattr(settings, "circuit_breaker_cooldown_minutes", 5))

        # Check if already paused or reached failure threshold
        if was_paused or consecutive >= threshold:
            pause_until = (datetime.now(timezone.utc) + timedelta(minutes=cooldown_mins)).isoformat()
            reason = error_message or f"HTTP failure or timeout ({consecutive} consecutive failures)"
            db.pause_store(store_id, pause_until, reason=reason)
            logger.warning(
                "[CIRCUIT_BREAKER] Adapter '%s' paused until %s after %d consecutive failures (reason: %s)",
                store_id,
                pause_until,
                consecutive,
                reason,
            )


def is_adapter_available(store_id: str) -> bool:
    """
    Return True if the adapter should be called this cycle.
    Supports controlled recovery probe for HALF_OPEN adapters.
    """
    health = db.get_source_health(store_id)
    if not health or not health.get("is_paused"):
        return True

    pause_until = health.get("pause_until")
    if not pause_until:
        return True

    try:
        until_dt = datetime.fromisoformat(pause_until)
        if until_dt.tzinfo is None:
            until_dt = until_dt.replace(tzinfo=timezone.utc)
        now_dt = datetime.now(timezone.utc)

        if now_dt >= until_dt:
            # Cooldown has passed -> Adapter enters HALF_OPEN.
            # Allow a single controlled probe through to test recovery.
            if store_id not in _half_open_probes:
                _half_open_probes.add(store_id)
                logger.info(
                    "[CIRCUIT_BREAKER] Adapter '%s' cooldown expired. Allowing HALF_OPEN health check probe.",
                    store_id,
                )
                return True
            # If another probe is already in flight, wait for its result
            return False

        # Still in cooldown window
        return False
    except Exception:
        return True


def unpause_adapter(store_id: str) -> None:
    """Manually unpause an adapter and reset its circuit breaker."""
    _half_open_probes.discard(store_id)
    db.reset_circuit_breaker(store_id)
    logger.info("[CIRCUIT_BREAKER] Manually unpaused adapter '%s'", store_id)


def get_all_health() -> List[dict]:
    """Return all source health records annotated with live circuit breaker states."""
    rows = db.get_source_health_all()
    for r in rows:
        sid = r.get("store_id", "")
        r["circuit_breaker_state"] = get_circuit_state(sid)
    return rows
