"""
Price Intelligence: Day-based price history aggregation, windows, and statistical trends.
Single source of truth for all historical pricing math.
"""
from __future__ import annotations

import statistics
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List, Optional, Tuple

from .. import db
from ..config import settings
from ..intel_config import (
    HISTORY_MIN_DAYS_FOR_TREND,
    HISTORY_MIN_OBSERVED_DAYS_SUFFICIENT,
    HISTORY_TREND_FLAT_SLOPE_THRESHOLD,
    HISTORY_WINDOWS,
)


def compute_linear_slope(days_and_prices: List[Tuple[int, float]]) -> Optional[float]:
    """Compute linear regression slope (price change per day) from list of (day_offset, price)."""
    if len(days_and_prices) < HISTORY_MIN_DAYS_FOR_TREND:
        return None
    n = len(days_and_prices)
    sum_x = sum(d for d, _ in days_and_prices)
    sum_y = sum(p for _, p in days_and_prices)
    sum_xx = sum(d * d for d, _ in days_and_prices)
    sum_xy = sum(d * p for d, p in days_and_prices)

    denominator = n * sum_xx - sum_x * sum_x
    if denominator == 0:
        return 0.0
    slope = (n * sum_xy - sum_x * sum_y) / denominator
    return slope


def build_window_stats(
    daily_records: List[Dict[str, Any]],
    window_days: int,
    current_price: Optional[float] = None,
    now_day_str: Optional[str] = None,
) -> Dict[str, Any]:
    """
    Computes equal-day-weighted statistics for a given calendar-day window.
    Weights each day equally (using daily_avg), so scan frequency cannot distort metrics.
    """
    if now_day_str is None:
        now_day_str = db.get_scheduler_day(datetime.now(timezone.utc))

    cutoff_dt = datetime.strptime(now_day_str, "%Y-%m-%d") - timedelta(days=window_days)
    cutoff_str = cutoff_dt.strftime("%Y-%m-%d")

    # Filter records within the window
    records_in_window = [
        r for r in daily_records if r["day"] >= cutoff_str and r["day"] <= now_day_str
    ]
    observed_days = len(records_in_window)
    coverage_pct = round((observed_days / window_days) * 100, 1)

    if observed_days < HISTORY_MIN_OBSERVED_DAYS_SUFFICIENT:
        return {
            "window_days": window_days,
            "observed_days": observed_days,
            "coverage_pct": coverage_pct,
            "sufficient": False,
            "message": "Not enough historical data yet.",
            "low": None,
            "high": None,
            "avg": None,
            "current": current_price,
            "current_vs_avg_pct": None,
            "current_vs_low_pct": None,
            "trend": "insufficient_data",
            "mrp_low": None,
            "mrp_high": None,
            "mrp_last": None,
            "discount_avg": None,
            "discount_high": None,
        }

    # Equal-day weighted price metrics
    daily_avgs = [float(r["daily_avg"]) for r in records_in_window]
    daily_mins = [float(r["min_price"]) for r in records_in_window]
    daily_maxs = [float(r["max_price"]) for r in records_in_window]

    low_val = round(min(daily_mins), 2)
    high_val = round(max(daily_maxs), 2)
    avg_val = round(statistics.mean(daily_avgs), 2)

    cur_p = current_price if current_price is not None else float(records_in_window[-1]["last_price"])
    cur_vs_avg = round(((cur_p - avg_val) / avg_val) * 100, 1) if avg_val > 0 else 0.0
    cur_vs_low = round(((cur_p - low_val) / low_val) * 100, 1) if low_val > 0 else 0.0

    # Trend calculation (OBSERVED slope)
    trend = "insufficient_data"
    if observed_days >= HISTORY_MIN_DAYS_FOR_TREND:
        base_dt = datetime.strptime(records_in_window[0]["day"], "%Y-%m-%d")
        points_for_slope = [
            ((datetime.strptime(r["day"], "%Y-%m-%d") - base_dt).days, float(r["daily_avg"]))
            for r in records_in_window
        ]
        slope = compute_linear_slope(points_for_slope)
        if slope is not None and avg_val > 0:
            flat_bound = HISTORY_TREND_FLAT_SLOPE_THRESHOLD * avg_val
            if abs(slope) <= flat_bound:
                trend = "flat"
            elif slope < -flat_bound:
                trend = "falling"
            else:
                trend = "rising"

    # MRP & discount stats
    mrps = [float(r["last_mrp"]) for r in records_in_window if r.get("last_mrp") is not None]
    mrp_low = round(min(mrps), 2) if mrps else None
    mrp_high = round(max(mrps), 2) if mrps else None
    mrp_last = round(mrps[-1], 2) if mrps else None

    discounts = []
    for r in records_in_window:
        m = r.get("last_mrp")
        p = r.get("daily_avg")
        if m and p and m > p:
            discounts.append(round(((m - p) / m) * 100, 1))

    discount_avg = round(statistics.mean(discounts), 1) if discounts else None
    discount_high = round(max(discounts), 1) if discounts else None

    return {
        "window_days": window_days,
        "observed_days": observed_days,
        "coverage_pct": coverage_pct,
        "sufficient": True,
        "message": None,
        "low": low_val,
        "high": high_val,
        "avg": avg_val,
        "current": cur_p,
        "current_vs_avg_pct": cur_vs_avg,
        "current_vs_low_pct": cur_vs_low,
        "trend": trend,
        "mrp_low": mrp_low,
        "mrp_high": mrp_high,
        "mrp_last": mrp_last,
        "discount_avg": discount_avg,
        "discount_high": discount_high,
    }


def compute_price_intel(
    variant_key: str,
    store_id: Optional[str] = None,
    current_price: Optional[float] = None,
    current_mrp: Optional[float] = None,
    now: Optional[datetime] = None,
) -> Dict[str, Any]:
    """
    Primary interface for Deal Investigation price intelligence.
    Returns per-window objects (7/30/90/180) and scope ('store' | 'variant_market' | 'none').
    """
    now = now or datetime.now(timezone.utc)
    now_day_str = db.get_scheduler_day(now)

    # 1. Try store-specific history first
    store_records: List[Dict[str, Any]] = []
    if store_id:
        raw_rows = db.get_daily_series(variant_key, store_id=store_id, days=180, now=now)
        store_records = [dict(r) for r in raw_rows]

    # Check 30-day window sufficiency for store
    cutoff_30 = (datetime.strptime(now_day_str, "%Y-%m-%d") - timedelta(days=30)).strftime("%Y-%m-%d")
    store_30_days = sum(1 for r in store_records if r["day"] >= cutoff_30)

    if store_records and store_30_days >= HISTORY_MIN_OBSERVED_DAYS_SUFFICIENT:
        scope = "store"
        active_series = store_records
    else:
        # Fallback to variant market across stores (daily min price across all stores)
        all_store_rows = db.get_daily_series(variant_key, store_id=None, days=180, now=now)
        raw_all = [dict(r) for r in all_store_rows]

        # Collapse by day -> daily minimum across stores
        day_map: Dict[str, Dict[str, Any]] = {}
        for r in raw_all:
            d = r["day"]
            if d not in day_map:
                day_map[d] = {
                    "day": d,
                    "store_id": "variant_market",
                    "obs_count": r["obs_count"],
                    "daily_avg": float(r["min_price"]),
                    "min_price": float(r["min_price"]),
                    "max_price": float(r["max_price"]),
                    "last_price": float(r["last_price"]),
                    "min_mrp": r.get("min_mrp"),
                    "max_mrp": r.get("max_mrp"),
                    "last_mrp": r.get("last_mrp"),
                }
            else:
                m = day_map[d]
                m["obs_count"] += r["obs_count"]
                m["min_price"] = min(m["min_price"], float(r["min_price"]))
                m["max_price"] = max(m["max_price"], float(r["max_price"]))
                m["daily_avg"] = m["min_price"]  # Market baseline uses daily minimum
                if r.get("last_mrp") is not None:
                    m["last_mrp"] = r["last_mrp"]

        market_series = [day_map[k] for k in sorted(day_map.keys())]
        market_30_days = sum(1 for r in market_series if r["day"] >= cutoff_30)

        if market_series and market_30_days >= HISTORY_MIN_OBSERVED_DAYS_SUFFICIENT:
            scope = "variant_market"
            active_series = market_series
        elif store_records:
            scope = "store"
            active_series = store_records
        elif market_series:
            scope = "variant_market"
            active_series = market_series
        else:
            scope = "none"
            active_series = []

    # Build standard windows (support both '30' and '30d' key lookups)
    windows_dict: Dict[str, Dict[str, Any]] = {}
    for w in HISTORY_WINDOWS:
        w_stats = build_window_stats(
            active_series,
            window_days=w,
            current_price=current_price,
            now_day_str=now_day_str,
        )
        windows_dict[str(w)] = w_stats
        windows_dict[f"{w}d"] = w_stats

    # Label scope cleanly
    scope_label = "Store price history" if scope == "store" else (
        "Market low across stores" if scope == "variant_market" else "No historical records"
    )

    return {
        "scope": scope,
        "scope_label": scope_label,
        "windows": windows_dict,
        "daily_series": [
            {
                "day": r["day"],
                "price": round(float(r["daily_avg"]), 2),
                "mrp": float(r["last_mrp"]) if r.get("last_mrp") is not None else None,
                "obs_count": r.get("obs_count", 1),
                "store_id": r.get("store_id"),
            }
            for r in active_series
        ],
    }
