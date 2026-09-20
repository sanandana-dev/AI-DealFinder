"""
Historical price statistics. Deliberately refuses to produce a confident
"trend" or average out of too little data — an empty/short history returns
INSUFFICIENT_DATA rather than a misleading number.
"""
from __future__ import annotations

import statistics
from datetime import datetime, timedelta, timezone
from typing import List

from .models import HistoryStats, PricePoint
from .scoring import compute_discount_pct

MIN_POINTS_FOR_STATS = 5


def compute_history_stats(points: List[PricePoint], now: datetime | None = None) -> HistoryStats:
    now = now or datetime.now(timezone.utc)
    if len(points) < MIN_POINTS_FOR_STATS:
        return HistoryStats(days_of_data=len({p.observed_at.date() for p in points}))

    points_sorted = sorted(points, key=lambda p: p.observed_at)
    days_span = (points_sorted[-1].observed_at - points_sorted[0].observed_at).days

    from .empirical_scorer import compute_distribution_stats

    last_30 = [p.price for p in points_sorted if now - p.observed_at <= timedelta(days=30)]
    last_90 = [p.price for p in points_sorted if now - p.observed_at <= timedelta(days=90)]

    avg_30 = round(statistics.mean(last_30), 2) if last_30 else None
    avg_90 = round(statistics.mean(last_90), 2) if last_90 else None
    low_90 = round(min(last_90), 2) if last_90 else None
    high_90 = round(max(last_90), 2) if last_90 else None

    median_90 = None
    q1_90 = None
    q3_90 = None
    if last_90:
        _, q1_v, med_v, q3_v, _ = compute_distribution_stats(last_90)
        median_90 = round(med_v, 2)
        q1_90 = round(q1_v, 2)
        q3_90 = round(q3_v, 2)

    trend = "insufficient_data"
    if len(last_30) >= MIN_POINTS_FOR_STATS:
        half = len(last_30) // 2
        first_half_avg = statistics.mean(last_30[:half]) if half else last_30[0]
        second_half_avg = statistics.mean(last_30[half:])
        delta_pct = (second_half_avg - first_half_avg) / first_half_avg * 100 if first_half_avg else 0
        if delta_pct > 2:
            trend = "rising"
        elif delta_pct < -2:
            trend = "falling"
        else:
            trend = "flat"

    std_90 = round(statistics.stdev(last_90), 2) if len(last_90) >= 2 else 0.0

    return HistoryStats(
        days_of_data=days_span,
        avg_30d=avg_30,
        avg_90d=avg_90,
        low_90d=low_90,
        high_90d=high_90,
        median_90d=median_90,
        q1_90d=q1_90,
        q3_90d=q3_90,
        trend=trend,
        std_90d=std_90,
    )


def compute_percentile(values: List[float], percentile: float) -> float:
    """Compute percentile between 0 and 100."""
    if not values:
        return 0.0
    s = sorted(values)
    k = (len(s) - 1) * (percentile / 100.0)
    f = int(k)
    c = min(f + 1, len(s) - 1)
    d = k - f
    return round(s[f] + d * (s[c] - s[f]), 2)


def predict_price_direction(points: List[PricePoint]) -> "PricePrediction":
    """
    Statistical prediction of price direction.
    Uses simple linear regression on 30d price data.
    
    IMPORTANT: Always returns a disclaimer. Never present as guaranteed.
    """
    from .models import PricePrediction

    if len(points) < 5:
        return PricePrediction(
            direction="insufficient_data",
            confidence=0.0,
            reasoning="Not enough price history to make a prediction.",
        )

    # Get 30-day prices, compute slope
    recent = sorted(points, key=lambda p: p.observed_at)[-30:]
    prices = [p.price for p in recent]
    n = len(prices)
    x = list(range(n))
    mean_x = sum(x) / n
    mean_y = sum(prices) / n

    # Linear regression slope
    num = sum((x[i] - mean_x) * (prices[i] - mean_y) for i in range(n))
    den = sum((x[i] - mean_x) ** 2 for i in range(n))
    slope = num / den if den != 0 else 0

    # Normalize slope as % of mean price
    slope_pct = (slope / mean_y * 100) if mean_y > 0 else 0

    if slope_pct < -0.5:
        direction = "wait"
        reasoning = f"Price is trending down at ~{abs(slope_pct):.1f}% per observation. May drop further."
        confidence = min(0.7, abs(slope_pct) / 5)
    elif slope_pct > 0.5:
        direction = "buy_now"
        reasoning = f"Price is trending up at ~{slope_pct:.1f}% per observation. Current price may be a local low."
        confidence = min(0.6, slope_pct / 5)
    else:
        direction = "buy_now"
        reasoning = "Price is relatively stable. Current price represents fair market value."
        confidence = 0.5

    return PricePrediction(
        direction=direction,
        confidence=round(confidence, 2),
        reasoning=reasoning,
    )

