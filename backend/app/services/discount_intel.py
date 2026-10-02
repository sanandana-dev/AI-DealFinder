"""
Discount Intelligence: Anomaly detection for MRP and advertised discounts.
Strictly evidence-based, neutral wording. Zero accusatory language.
"""
from __future__ import annotations

import statistics
from typing import Any, Dict, List, Optional

from ..intel_config import (
    DISCOUNT_HIGH_INFO_PCT,
    DISCOUNT_UNUSUALLY_HIGH_MIN_DAYS,
    DISCOUNT_UNUSUALLY_HIGH_POINTS,
    MRP_DECREASE_NOTICE_PCT,
    MRP_INCREASE_NOTICE_PCT,
    MRP_INCREASE_WARNING_PCT,
    MRP_MIN_CHANGE_AMOUNT,
    PRICE_NEAR_NORMAL_DISCOUNT_PCT,
    PRICE_NEAR_NORMAL_MIN_DAYS,
    PRICE_NEAR_NORMAL_THRESHOLD_PCT,
    SANITY_MAX_MRP_RATIO,
    UNUSUAL_PRICE_MRP_MIN_DAYS,
)


def analyze_discount_anomalies(
    current_price: float,
    current_mrp: Optional[float],
    store_daily_series: List[Dict[str, Any]],
    history_windows: Optional[Dict[str, Any]] = None,
    store_name: Optional[str] = None,
) -> List[Dict[str, Any]]:
    """
    Evaluates observed MRP history and pricing patterns to detect anomalies.
    Returns a list of structured findings (severity: info | notice | warning).
    Never uses banned accusatory terms ("fake", "scam", "dishonest", "fraud", "misleading").
    """
    findings: List[Dict[str, Any]] = []

    # 1. Data Quality Checks (not an accusation)
    if current_mrp is not None:
        if current_mrp <= 0:
            findings.append({
                "code": "DATA_QUALITY",
                "severity": "notice",
                "message": "Recorded MRP is invalid or zero; discount calculation unavailable.",
                "evidence": {
                    "current_price": current_price,
                    "current_mrp": current_mrp,
                    "provenance": "OBSERVED",
                },
            })
            return findings

        if current_mrp < current_price:
            findings.append({
                "code": "DATA_QUALITY",
                "severity": "notice",
                "message": f"Recorded MRP (INR {current_mrp:,.0f}) is lower than the current price (INR {current_price:,.0f}); could not verify discount.",
                "evidence": {
                    "current_price": current_price,
                    "current_mrp": current_mrp,
                    "provenance": "OBSERVED",
                },
            })
            return findings

        if current_mrp > current_price * SANITY_MAX_MRP_RATIO:
            findings.append({
                "code": "DATA_QUALITY",
                "severity": "notice",
                "message": f"Recorded MRP (INR {current_mrp:,.0f}) exceeds 10 times the listing price; excluded from discount verification.",
                "evidence": {
                    "current_price": current_price,
                    "current_mrp": current_mrp,
                    "ratio": round(current_mrp / current_price, 1),
                    "provenance": "OBSERVED",
                },
            })
            return findings

    if not current_mrp or current_mrp <= current_price:
        return findings

    displayed_discount = round(((current_mrp - current_price) / current_mrp) * 100, 1)

    # Filter historical records with valid MRPs prior to current observation
    past_records = [r for r in store_daily_series if r.get("last_mrp") is not None]

    # 2. MRP Increase Detection
    if past_records:
        latest_past = past_records[-1]
        past_mrp = float(latest_past["last_mrp"])
        mrp_diff = current_mrp - past_mrp
        pct_change = ((current_mrp - past_mrp) / past_mrp * 100) if past_mrp > 0 else 0

        past_day_str = latest_past["day"]
        try:
            from datetime import datetime
            dt = datetime.strptime(past_day_str, "%Y-%m-%d")
            formatted_date = dt.strftime("%d %b")
        except Exception:
            formatted_date = past_day_str

        if mrp_diff >= MRP_MIN_CHANGE_AMOUNT:
            if pct_change >= MRP_INCREASE_WARNING_PCT:
                findings.append({
                    "code": "MRP_INCREASE",
                    "severity": "warning",
                    "message": (
                        f"Unusual MRP change detected: MRP increased by INR {mrp_diff:,.0f} "
                        f"(from INR {past_mrp:,.0f} observed on {formatted_date} to INR {current_mrp:,.0f} now). "
                        f"The current price is INR {current_mrp - current_price:,.0f} below the earlier observed MRP."
                    ),
                    "evidence": {
                        "earlier_mrp": past_mrp,
                        "earlier_observed_date": past_day_str,
                        "current_mrp": current_mrp,
                        "difference_inr": mrp_diff,
                        "percentage_increase": round(pct_change, 1),
                        "store": store_name,
                        "provenance": "OBSERVED",
                    },
                })
            elif pct_change >= MRP_INCREASE_NOTICE_PCT:
                findings.append({
                    "code": "MRP_INCREASE",
                    "severity": "notice",
                    "message": (
                        f"Unusual MRP change detected: MRP increased by INR {mrp_diff:,.0f} "
                        f"(from INR {past_mrp:,.0f} observed on {formatted_date} to INR {current_mrp:,.0f} now). "
                        f"The current price is INR {current_mrp - current_price:,.0f} below the earlier observed MRP."
                    ),
                    "evidence": {
                        "earlier_mrp": past_mrp,
                        "earlier_observed_date": past_day_str,
                        "current_mrp": current_mrp,
                        "difference_inr": mrp_diff,
                        "percentage_increase": round(pct_change, 1),
                        "store": store_name,
                        "provenance": "OBSERVED",
                    },
                })
        elif mrp_diff <= -MRP_MIN_CHANGE_AMOUNT:
            pct_decrease = abs(pct_change)
            if pct_decrease >= MRP_DECREASE_NOTICE_PCT:
                findings.append({
                    "code": "MRP_DECREASE",
                    "severity": "notice",
                    "message": (
                        f"Observed MRP adjusted downward by INR {abs(mrp_diff):,.0f} "
                        f"(from INR {past_mrp:,.0f} observed on {formatted_date} to INR {current_mrp:,.0f} now)."
                    ),
                    "evidence": {
                        "earlier_mrp": past_mrp,
                        "earlier_observed_date": past_day_str,
                        "current_mrp": current_mrp,
                        "difference_inr": abs(mrp_diff),
                        "percentage_decrease": round(pct_decrease, 1),
                        "store": store_name,
                        "provenance": "OBSERVED",
                    },
                })

    # 3. Discount Unusually High vs Observed History
    historical_discounts: List[float] = []
    for r in store_daily_series:
        m = r.get("last_mrp")
        p = r.get("daily_avg") or r.get("min_price")
        if m and p and m > p:
            historical_discounts.append(round(((m - p) / m) * 100, 1))

    if len(historical_discounts) >= DISCOUNT_UNUSUALLY_HIGH_MIN_DAYS:
        sorted_disc = sorted(historical_discounts)
        # Compute 90th percentile
        k = (len(sorted_disc) - 1) * 0.90
        f_idx = int(k)
        c_idx = min(f_idx + 1, len(sorted_disc) - 1)
        d_val = k - f_idx
        p90 = sorted_disc[f_idx] + d_val * (sorted_disc[c_idx] - sorted_disc[f_idx])

        if displayed_discount >= (p90 + DISCOUNT_UNUSUALLY_HIGH_POINTS):
            findings.append({
                "code": "DISCOUNT_UNUSUALLY_HIGH",
                "severity": "notice",
                "message": f"Displayed discount ({displayed_discount:.0f}%) is unusually high compared with the observed history (typically up to {p90:.0f}%).",
                "evidence": {
                    "displayed_discount": displayed_discount,
                    "historical_90th_percentile": round(p90, 1),
                    "observed_days_count": len(historical_discounts),
                    "provenance": "OBSERVED",
                },
            })
    else:
        # History is insufficient
        if displayed_discount >= DISCOUNT_HIGH_INFO_PCT:
            findings.append({
                "code": "DISCOUNT_UNUSUALLY_HIGH",
                "severity": "info",
                "message": "Very high displayed discount; not enough history yet to compare.",
                "evidence": {
                    "displayed_discount": displayed_discount,
                    "observed_days_count": len(historical_discounts),
                    "provenance": "OBSERVED",
                },
            })

    # 4. Price Near Normal (Illusion of Discount)
    hw = history_windows or {}
    w30 = hw.get("30") or hw.get("30d") or {}
    obs_30 = w30.get("observed_days", 0)
    avg_30 = w30.get("avg")

    if (
        displayed_discount >= PRICE_NEAR_NORMAL_DISCOUNT_PCT
        and obs_30 >= PRICE_NEAR_NORMAL_MIN_DAYS
        and avg_30 is not None
        and current_price >= (avg_30 * (PRICE_NEAR_NORMAL_THRESHOLD_PCT / 100.0))
    ):
        findings.append({
            "code": "PRICE_NEAR_NORMAL",
            "severity": "notice",
            "message": f"Current price is not significantly below the observed historical price (INR {current_price:,.0f} vs 30-day average INR {avg_30:,.0f}).",
            "evidence": {
                "current_price": current_price,
                "avg_30d": avg_30,
                "displayed_discount": displayed_discount,
                "observed_days_30": obs_30,
                "provenance": "OBSERVED",
            },
        })

    # 5. Unusual Price / MRP Combo
    w90 = hw.get("90") or hw.get("90d") or {}
    obs_90 = w90.get("observed_days", 0)
    low_90 = w90.get("low")
    high_90 = w90.get("high")

    if (
        obs_90 >= UNUSUAL_PRICE_MRP_MIN_DAYS
        and displayed_discount >= 20.0
        and low_90 is not None
        and high_90 is not None
        and high_90 > low_90
    ):
        top_5_threshold = high_90 - 0.05 * (high_90 - low_90)
        if current_price >= top_5_threshold:
            findings.append({
                "code": "UNUSUAL_PRICE_MRP_COMBO",
                "severity": "warning",
                "message": "Discount appears stronger than the historical price movement suggests.",
                "evidence": {
                    "current_price": current_price,
                    "low_90d": low_90,
                    "high_90d": high_90,
                    "displayed_discount": displayed_discount,
                    "observed_days_90": obs_90,
                    "provenance": "OBSERVED",
                },
            })

    return findings
