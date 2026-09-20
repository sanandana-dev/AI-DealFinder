"""
Alert Service for DealFinder Watchlist & Price Tracking.

Manages alert evaluation, matching target price rules against observed prices,
and enforcing a strict 24-hour cooldown window per alert rule so users are not
spammed on transient price fluctuations.
"""
from __future__ import annotations

import logging
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List, Optional, Union

from .. import db

logger = logging.getLogger("dealfinder.alert_service")

ALERT_COOLDOWN = timedelta(hours=24)


def parse_timestamp(ts: Union[str, datetime]) -> datetime:
    """Parse ISO timestamp string or return timezone-aware datetime."""
    if isinstance(ts, datetime):
        if ts.tzinfo is None:
            return ts.replace(tzinfo=timezone.utc)
        return ts
    try:
        dt = datetime.fromisoformat(ts)
        if dt.tzinfo is None:
            return dt.replace(tzinfo=timezone.utc)
        return dt
    except Exception:
        return datetime.now(timezone.utc)


def should_dispatch_alert(
    last_alerted_at: Optional[Union[str, datetime]],
    now: Optional[datetime] = None,
    cooldown: timedelta = ALERT_COOLDOWN,
) -> bool:
    """Determine whether an alert can be dispatched based on the 24h cooldown window."""
    if not last_alerted_at:
        return True
    now = now or datetime.now(timezone.utc)
    if now.tzinfo is None:
        now = now.replace(tzinfo=timezone.utc)
    last_dt = parse_timestamp(last_alerted_at)
    return (now - last_dt) > cooldown


def evaluate_price_alert(
    alert: Dict[str, Any],
    current_price: float,
    now: Optional[datetime] = None,
) -> bool:
    """Check if an active alert qualifies for dispatch (target price met and cooldown passed)."""
    if alert.get("status") != "active":
        return False
    target_price = float(alert.get("target_price") or 0.0)
    if target_price <= 0 or current_price > target_price:
        return False
    return should_dispatch_alert(alert.get("last_alerted_at"), now=now)


def check_and_trigger_alerts_for_variant(
    variant_key: str,
    new_price: float,
    store_id: Optional[str] = None,
    now: Optional[datetime] = None,
) -> List[Dict[str, Any]]:
    """Scan active price alerts for a variant, trigger qualifying alerts, and update cooldown timestamp."""
    now = now or datetime.now(timezone.utc)
    now_iso = now.isoformat()
    all_alerts = db.get_all_price_alerts()
    matched: List[Dict[str, Any]] = []

    for alert in all_alerts:
        if alert.get("variant_key") == variant_key:
            if evaluate_price_alert(alert, new_price, now=now):
                alert_id = alert.get("id")
                if alert_id:
                    db.update_price_alert_last_alerted_at(alert_id, now_iso)
                alert_copy = dict(alert)
                alert_copy["triggered_at"] = now_iso
                alert_copy["triggered_price"] = new_price
                matched.append(alert_copy)
                logger.info(
                    "[ALERT] Triggered price alert %s for %s at ₹%.2f (target ₹%.2f, session: %s)",
                    alert_id,
                    variant_key,
                    new_price,
                    alert.get("target_price"),
                    alert.get("session_id", "default"),
                )

    return matched
