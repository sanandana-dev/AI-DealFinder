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
    obs_days = len({p.observed_at.date() for p in points})
    distinct_stores = len({p.store_id for p in points if p.store_id})

    if len(points) < MIN_POINTS_FOR_STATS:
        return HistoryStats(
            days_of_data=obs_days,
            observation_days=obs_days,
            distinct_stores=distinct_stores,
        )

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
    volatility = round(std_90 / avg_90, 4) if avg_90 and avg_90 > 0 else 0.0

    # Store-specific historical statistics (Phase 5)
    store_groups: dict[str, list[float]] = {}
    for p in points_sorted:
        if p.store_id:
            store_groups.setdefault(p.store_id, []).append(p.price)
    
    store_stats: dict[str, dict] = {}
    for sid, prices in store_groups.items():
        store_stats[sid] = {
            "min": round(min(prices), 2),
            "max": round(max(prices), 2),
            "median": round(statistics.median(prices), 2),
            "count": len(prices),
            "latest": round(prices[-1], 2),
        }

    # Current cross-store market metrics (recent 48 hours)
    recent_48h = [p.price for p in points_sorted if now - p.observed_at <= timedelta(hours=48)]
    current_min = round(min(recent_48h), 2) if recent_48h else (round(points_sorted[-1].price, 2) if points_sorted else None)
    current_median = round(statistics.median(recent_48h), 2) if recent_48h else (round(points_sorted[-1].price, 2) if points_sorted else None)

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
        distinct_stores=distinct_stores,
        store_stats=store_stats,
        current_market_min=current_min,
        current_market_median=current_median,
        volatility=volatility,
        observation_days=obs_days,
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


def predict_price_direction(points: List[PricePoint], current_price: Optional[float] = None) -> "PricePrediction":
    """
    Statistical prediction of price direction and forecast ranges (Phase 10).
    Separates factual Deal Score from forward-looking statistical forecast.
    
    IMPORTANT: Always returns an honest disclaimer. Never present as guaranteed.
    """
    from .models import PricePrediction

    curr_p = current_price if current_price is not None else (points[-1].price if points else None)

    if len(points) < 5 or curr_p is None:
        return PricePrediction(
            direction="insufficient_data",
            confidence=0.0,
            reasoning="Insufficient price observations to project future price ranges.",
            current_price=curr_p,
            forecast_7d_low=None,
            forecast_7d_high=None,
            forecast_14d_low=None,
            forecast_14d_high=None,
            trend="insufficient_data",
            volatility=0.0,
            forecast_confidence="UNAVAILABLE",
            model_version="statistical-regression-v1",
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

    # Residual standard deviation for confidence bands
    residuals = [prices[i] - (mean_y + slope * (x[i] - mean_x)) for i in range(n)]
    res_std = statistics.stdev(residuals) if n >= 3 else (mean_y * 0.05)
    volatility = round(res_std / mean_y, 4) if mean_y > 0 else 0.0

    # Project 7-day and 14-day expected price
    p_7d_mid = max(1.0, curr_p + slope * 7)
    f_7d_low = round(max(1.0, p_7d_mid - 1.2 * res_std), 2)
    f_7d_high = round(p_7d_mid + 1.2 * res_std, 2)

    p_14d_mid = max(1.0, curr_p + slope * 14)
    f_14d_low = round(max(1.0, p_14d_mid - 1.8 * res_std), 2)
    f_14d_high = round(p_14d_mid + 1.8 * res_std, 2)

    # Normalize slope as % of mean price
    slope_pct = (slope / mean_y * 100) if mean_y > 0 else 0

    if slope_pct < -0.5:
        direction = "wait"
        trend = "falling"
        reasoning = f"Price is trending down at ~{abs(slope_pct):.1f}% per cycle. Historical pattern suggests lower prices may appear."
        conf_score = min(0.75, abs(slope_pct) / 5)
    elif slope_pct > 0.5:
        direction = "buy_now"
        trend = "rising"
        reasoning = f"Price is trending up at ~{slope_pct:.1f}% per cycle. Current price may represent a short-lived local dip."
        conf_score = min(0.70, slope_pct / 5)
    else:
        direction = "buy_now"
        trend = "flat"
        reasoning = "Price is stable within historical bands. Current price represents consistent market value."
        conf_score = 0.55

    f_conf = "HIGH" if n >= 20 and volatility < 0.05 else ("MEDIUM" if n >= 10 else "LOW")

    return PricePrediction(
        direction=direction,
        confidence=round(conf_score, 2),
        reasoning=reasoning,
        current_price=round(curr_p, 2),
        forecast_7d_low=f_7d_low,
        forecast_7d_high=f_7d_high,
        forecast_14d_low=f_14d_low,
        forecast_14d_high=f_14d_high,
        trend=trend,
        volatility=volatility,
        forecast_confidence=f_conf,
        model_version="statistical-regression-v1",
    )

