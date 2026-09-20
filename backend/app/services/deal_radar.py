"""
Deal Radar Service (Phase 3.3)
Detects statistically significant market events:
(a) Price ≥ 2 standard deviations below the 90-day mean
(b) New 90-day low
(c) Simultaneous price drop across ≥ 2 stores in the same scan cycle
"""
from __future__ import annotations

from datetime import datetime, timezone
from typing import Dict, Optional

from pydantic import BaseModel

from ..models import HistoryStats


class DealEvent(BaseModel):
    variant_key: str
    event_type: str
    magnitude: float
    detail: str
    created_at: Optional[str] = None


def detect_events(
    variant_key: str,
    current_price: float,
    history: HistoryStats,
    store_prices: Optional[Dict[str, float]] = None,
    previous_store_prices: Optional[Dict[str, float]] = None,
) -> Optional[DealEvent]:
    """Pure function that detects statistically significant deal events.
    
    Returns DealEvent if a significant market event occurred, or None for normal market noise.
    """
    now_iso = datetime.now(timezone.utc).isoformat()

    # Event (c): Simultaneous drop across >= 2 stores in the same cycle
    if store_prices and previous_store_prices:
        dropped_stores = [
            s for s, p in store_prices.items()
            if s in previous_store_prices and p < previous_store_prices[s]
        ]
        if len(dropped_stores) >= 2:
            return DealEvent(
                variant_key=variant_key,
                event_type="multi_store_drop",
                magnitude=float(len(dropped_stores)),
                detail=f"Simultaneous price drop across {len(dropped_stores)} stores ({', '.join(dropped_stores)}) in this scan cycle",
                created_at=now_iso,
            )

    # Event (a): Price >= 2 standard deviations below 90-day mean
    if (
        history.avg_90d is not None
        and history.std_90d is not None
        and history.std_90d > 0
    ):
        z_score = (history.avg_90d - current_price) / history.std_90d
        if z_score >= 2.0:
            return DealEvent(
                variant_key=variant_key,
                event_type="stddev_drop",
                magnitude=round(z_score, 2),
                detail=f"Price is {z_score:.1f}σ below the 90-day mean (₹{history.avg_90d:,.0f}, σ=₹{history.std_90d:,.0f})",
                created_at=now_iso,
            )

    # Event (b): New 90-day low
    if history.low_90d is not None and current_price < history.low_90d:
        drop_savings = history.low_90d - current_price
        return DealEvent(
            variant_key=variant_key,
            event_type="new_90d_low",
            magnitude=round(drop_savings, 2),
            detail=f"New 90-day low: ₹{current_price:,.0f} beats prior 90-day low of ₹{history.low_90d:,.0f}",
            created_at=now_iso,
        )

    # Normal price noise -> No event
    return None
