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
    """Detect statistically significant deal events (Phase 12).
    
    Returns DealEvent if a significant market event occurred, or None for normal market noise.
    """
    now_iso = datetime.now(timezone.utc).isoformat()

    # Event 1: New 90-day low
    if history.low_90d is not None and current_price < history.low_90d:
        drop_savings = round(history.low_90d - current_price, 2)
        return DealEvent(
            variant_key=variant_key,
            event_type="new_90d_low",
            magnitude=drop_savings,
            detail=f"New 90-day low: ₹{current_price:,.0f} beats prior 90-day low of ₹{history.low_90d:,.0f}",
            created_at=now_iso,
        )

    # Event 2: Statistical anomaly (Price >= 2 std dev below 90-day mean)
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

    # Event 3: Major verified price drop (>10% drop vs 90d median)
    if history.median_90d and history.median_90d > 0:
        drop_pct = (history.median_90d - current_price) / history.median_90d
        if drop_pct >= 0.10:
            return DealEvent(
                variant_key=variant_key,
                event_type="major_drop",
                magnitude=round(drop_pct * 100, 1),
                detail=f"Major price drop: ₹{current_price:,.0f} is {drop_pct*100:.1f}% below 90-day median (₹{history.median_90d:,.0f})",
                created_at=now_iso,
            )

    # Event 4: Large cross-store spread (>30% spread between retailers)
    if store_prices and len(store_prices) >= 2:
        valid_prices = [p for p in store_prices.values() if p > 0]
        if len(valid_prices) >= 2:
            min_p = min(valid_prices)
            max_p = max(valid_prices)
            if min_p > 0:
                spread = (max_p - min_p) / min_p
                if spread >= 0.30:
                    return DealEvent(
                        variant_key=variant_key,
                        event_type="cross_store_spread",
                        magnitude=round(spread * 100, 1),
                        detail=f"Large retailer price spread: ₹{max_p:,.0f} vs ₹{min_p:,.0f} ({spread*100:.0f}% difference across stores)",
                        created_at=now_iso,
                    )

    # Event 5: Simultaneous drop across >= 2 stores in the same cycle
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

    # Event 6: Price spike (>20% above 90-day median)
    if history.median_90d and history.median_90d > 0:
        spike_pct = (current_price - history.median_90d) / history.median_90d
        if spike_pct >= 0.20:
            return DealEvent(
                variant_key=variant_key,
                event_type="price_spike",
                magnitude=round(spike_pct * 100, 1),
                detail=f"Price spike: ₹{current_price:,.0f} is {spike_pct*100:.1f}% above 90-day median (₹{history.median_90d:,.0f})",
                created_at=now_iso,
            )

    return None
