"""
Historical price statistics. Deliberately refuses to produce a confident
"trend" or average out of too little data — an empty/short history returns
INSUFFICIENT_DATA rather than a misleading number.
"""
from __future__ import annotations

import statistics
from datetime import datetime, timedelta, timezone
from typing import List, Optional

from . import db
from .config import settings
from .intel_config import HISTORY_MIN_DAYS_FOR_TREND, HISTORY_MIN_OBSERVED_DAYS_SUFFICIENT
from .models import HistoryStats, PricePoint, PricePrediction
from .scoring import compute_discount_pct
from .services.price_intel import build_window_stats


def compute_history_stats(
    points: List[PricePoint],
    now: datetime | None = None,
    scope: Optional[str] = None,
) -> HistoryStats:
    if now is None and points:
        now = max(p.observed_at for p in points)
    now = now or datetime.now(timezone.utc)
    now_day_str = db.get_scheduler_day(now)

    # Convert PricePoints to daily groups in memory
    day_groups: dict[str, dict] = {}
    distinct_stores_set = set()

    for p in points:
        day_str = db.get_scheduler_day(p.observed_at)
        if p.store_id:
            distinct_stores_set.add(p.store_id)
        if day_str not in day_groups:
            day_groups[day_str] = {
                "day": day_str,
                "prices": [p.price],
                "mrps": [p.mrp] if p.mrp is not None else [],
                "min_price": p.price,
                "max_price": p.price,
                "last_price": p.price,
                "store_id": p.store_id,
            }
        else:
            g = day_groups[day_str]
            g["prices"].append(p.price)
            g["min_price"] = min(g["min_price"], p.price)
            g["max_price"] = max(g["max_price"], p.price)
            g["last_price"] = p.price
            if p.mrp is not None:
                g["mrps"].append(p.mrp)

    sorted_days = sorted(day_groups.keys())
    obs_days = len(sorted_days)
    distinct_stores = len(distinct_stores_set)

    # Days span
    if sorted_days:
        first_d = datetime.strptime(sorted_days[0], "%Y-%m-%d")
        last_d = datetime.strptime(sorted_days[-1], "%Y-%m-%d")
        span_days = max(1, (last_d - first_d).days)
    else:
        span_days = 0

    min_distinct_days = getattr(settings, "history_min_distinct_days", 7)
    min_points = getattr(settings, "history_min_points", 5)

    # Gate: Minimum distinct calendar days and observation points
    if obs_days < min_distinct_days or len(points) < min_points:
        return HistoryStats(
            sufficient=False,
            days_of_data=span_days,
            observed_days=obs_days,
            observation_days=obs_days,
            span_days=span_days,
            scope=scope,
            distinct_stores=distinct_stores,
            avg_30d=None,
            avg_90d=None,
            low_90d=None,
            high_90d=None,
            median_90d=None,
            trend="insufficient_data",
        )

    # Daily averages list
    daily_records = []
    for d in sorted_days:
        g = day_groups[d]
        d_avg = statistics.mean(g["prices"])
        daily_records.append({
            "day": d,
            "daily_avg": d_avg,
            "min_price": g["min_price"],
            "max_price": g["max_price"],
            "last_price": g["last_price"],
            "last_mrp": g["mrps"][-1] if g["mrps"] else None,
        })

    # Window 30 and 90 stats using build_window_stats from price_intel
    w30 = build_window_stats(daily_records, window_days=30, now_day_str=now_day_str)
    w90 = build_window_stats(daily_records, window_days=90, now_day_str=now_day_str)

    avg_30 = w30["avg"]
    avg_90 = w90["avg"]
    low_90 = w90["low"]
    high_90 = w90["high"]
    trend = w30["trend"]

    # Quartiles on 90-day daily averages
    cutoff_90_str = (datetime.strptime(now_day_str, "%Y-%m-%d") - timedelta(days=90)).strftime("%Y-%m-%d")
    recent_90_avgs = [r["daily_avg"] for r in daily_records if r["day"] >= cutoff_90_str]

    median_90 = None
    q1_90 = None
    q3_90 = None
    if recent_90_avgs:
        from .empirical_scorer import compute_distribution_stats
        _, q1_v, med_v, q3_v, _ = compute_distribution_stats(recent_90_avgs)
        median_90 = round(med_v, 2)
        q1_90 = round(q1_v, 2)
        q3_90 = round(q3_v, 2)

    std_90 = round(statistics.stdev(recent_90_avgs), 2) if len(recent_90_avgs) >= 2 else 0.0
    volatility = round(std_90 / avg_90, 4) if avg_90 and avg_90 > 0 else 0.0

    # Store-specific historical statistics
    store_groups: dict[str, list[float]] = {}
    for p in points:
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

    return HistoryStats(
        sufficient=True,
        days_of_data=span_days,
        observed_days=obs_days,
        observation_days=obs_days,
        span_days=span_days,
        scope=scope,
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
        volatility=volatility,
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
    Statistical prediction of price direction and forecast ranges.
    Uses a time-based slope on daily minimums across stores (% per week),
    requiring >= history_min_distinct_days distinct observed calendar days.
    """
    curr_p = current_price if current_price is not None else (points[-1].price if points else None)

    # Group points by calendar day to form day aggregates
    day_groups: dict[str, list[float]] = {}
    for p in points:
        day_str = db.get_scheduler_day(p.observed_at)
        day_groups.setdefault(day_str, []).append(p.price)

    sorted_days = sorted(day_groups.keys())
    distinct_days = len(sorted_days)
    min_distinct_days = getattr(settings, "history_min_distinct_days", 7)

    if distinct_days < min_distinct_days or curr_p is None:
        return PricePrediction(
            direction="insufficient_data",
            confidence=0.0,
            reasoning=f"Insufficient price history (requires at least {min_distinct_days} distinct observed calendar days).",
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

    # Daily minimums across stores over the most recent 30 calendar days
    recent_days = sorted_days[-30:]
    daily_mins = [min(day_groups[d]) for d in recent_days]
    n = len(daily_mins)
    base_dt = datetime.strptime(recent_days[0], "%Y-%m-%d")
    x = [(datetime.strptime(d, "%Y-%m-%d") - base_dt).days for d in recent_days]
    prices = daily_mins

    mean_x = sum(x) / n
    mean_y = sum(prices) / n

    num = sum((x[i] - mean_x) * (prices[i] - mean_y) for i in range(n))
    den = sum((x[i] - mean_x) ** 2 for i in range(n))
    slope = num / den if den != 0 else 0.0

    residuals = [prices[i] - (mean_y + slope * (x[i] - mean_x)) for i in range(n)]
    res_std = statistics.stdev(residuals) if n >= 3 else (mean_y * 0.05)
    volatility = round(res_std / mean_y, 4) if mean_y > 0 else 0.0

    p_7d_mid = max(1.0, curr_p + slope * 7)
    f_7d_low = round(max(1.0, p_7d_mid - 1.2 * res_std), 2)
    f_7d_high = round(p_7d_mid + 1.2 * res_std, 2)

    p_14d_mid = max(1.0, curr_p + slope * 14)
    f_14d_low = round(max(1.0, p_14d_mid - 1.8 * res_std), 2)
    f_14d_high = round(p_14d_mid + 1.8 * res_std, 2)

    # Slope in % per week
    slope_pct_per_week = ((slope * 7.0) / mean_y * 100.0) if mean_y > 0 else 0.0

    if slope_pct_per_week <= -1.5:
        direction = "wait"
        trend = "falling"
        reasoning = f"Price is trending down at ~{abs(slope_pct_per_week):.2f}% per week. Historical pattern suggests lower prices may appear."
        conf_score = min(0.85, max(0.40, abs(slope_pct_per_week) / 10.0))
    elif slope_pct_per_week >= 1.5:
        direction = "buy_now"
        trend = "rising"
        reasoning = f"Price is trending up at ~{slope_pct_per_week:.2f}% per week. Current price may represent a short-lived local dip."
        conf_score = min(0.80, max(0.40, slope_pct_per_week / 10.0))
    else:
        direction = "buy_now"
        trend = "flat"
        reasoning = "Price is stable across observed days. Current price represents consistent market value."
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

