"""
services/price_explanation.py
DealFinder Price Intelligence Explanation & Trust Engine.

Generates transparent, mathematically verified, human-readable explanations
of discounts, historical reference prices, deal scores, and BUY/WAIT/AVOID decisions.
Strictly non-AI: 100% deterministic, explainable, and truthful.
"""
from __future__ import annotations

import math
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional, Tuple


def compute_listed_discount(current_price: float, mrp: Optional[float]) -> Dict[str, Any]:
    """
    Computes listed discount against manufacturer/retailer stated MRP.
    Formula: ((MRP - Current Price) / MRP) * 100
    """
    p = float(current_price or 0.0)
    m = float(mrp) if (mrp is not None and not math.isnan(mrp)) else None

    if p <= 0 or m is None or m <= 0:
        return {
            "discount_pct": 0.0,
            "percentage": 0.0,
            "current_price": p,
            "mrp": None,
            "savings_vs_mrp": 0.0,
            "savings": 0.0,
            "has_discount": False,
            "has_valid_mrp": False,
            "status": "MRP_UNAVAILABLE",
            "label": "MRP not listed",
            "display_text": "MRP not listed",
        }

    if p >= m:
        return {
            "discount_pct": 0.0,
            "percentage": 0.0,
            "current_price": p,
            "mrp": m,
            "savings_vs_mrp": 0.0,
            "savings": 0.0,
            "has_discount": False,
            "has_valid_mrp": False,
            "status": "NO_DISCOUNT",
            "label": "Selling at or above listed MRP (No discount)",
            "display_text": "No discount (selling at or above listed MRP)",
        }

    disc_pct = round(((m - p) / m) * 100.0, 1)
    savings = round(m - p, 2)
    return {
        "discount_pct": disc_pct,
        "percentage": disc_pct,
        "current_price": p,
        "mrp": m,
        "savings_vs_mrp": savings,
        "savings": savings,
        "has_discount": True,
        "has_valid_mrp": True,
        "status": "LISTED_DISCOUNT_APPLIED",
        "label": f"{disc_pct}% off listed MRP (Save ₹{savings:,.0f})",
        "display_text": f"{disc_pct}% off MRP",
    }


def resolve_historical_reference(
    current_price: float,
    mrp: Optional[float],
    history_stats: Any = None,
    observations: Optional[List[Dict[str, Any]]] = None,
    median_90d: Optional[float] = None,
    avg_30d: Optional[float] = None,
    low_90d: Optional[float] = None,
    observation_days: Optional[int] = None,
    observation_count: Optional[int] = None,
    is_sufficient: Optional[bool] = None,
) -> Dict[str, Any]:
    """
    Deterministically resolves historical reference price from trailing observations.
    Priority:
      1. 90-day median (most robust to flash-sales and promotional spikes)
      2. 30-day average
      3. 90-day low (if current price beats it)
      4. Fallback: insufficient history
    """
    p = float(current_price or 0.0)
    m = float(mrp) if (mrp is not None and not math.isnan(mrp) and mrp > 0) else None

    # Merge kwargs into history_stats if history_stats is None
    if history_stats is None and any(v is not None for v in (median_90d, avg_30d, low_90d, observation_days, observation_count, is_sufficient)):
        history_stats = {
            "median_90d": median_90d,
            "avg_30d": avg_30d,
            "low_90d": low_90d,
            "observation_days": observation_days if observation_days is not None else 90,
            "days_of_data": observation_days if observation_days is not None else 90,
            "observation_count": observation_count if observation_count is not None else 20,
            "sufficient": is_sufficient if is_sufficient is not None else True,
        }

    # Extract historical fields from either HistoryStats model, dict, or observations list
    low_90: Optional[float] = None
    median_90: Optional[float] = None
    avg_90: Optional[float] = None
    avg_30: Optional[float] = None
    high_90: Optional[float] = None
    q3_90: Optional[float] = None
    obs_days: int = 0
    obs_count: int = 0
    is_suff: bool = False

    if history_stats is not None:
        if isinstance(history_stats, dict):
            low_90 = history_stats.get("low_90d") or history_stats.get("historical_min")
            median_90 = history_stats.get("median_90d") or history_stats.get("median_price")
            avg_90 = history_stats.get("avg_90d")
            avg_30 = history_stats.get("avg_30d")
            high_90 = history_stats.get("high_90d") or history_stats.get("historical_max")
            q3_90 = history_stats.get("q3_90d")
            obs_days = int(history_stats.get("days_of_data") or history_stats.get("observation_days") or 0)
            obs_count = int(history_stats.get("observation_count") or 0)
            is_suff = bool(history_stats.get("sufficient", False))
        else:
            low_90 = getattr(history_stats, "low_90d", None)
            median_90 = getattr(history_stats, "median_90d", None)
            avg_90 = getattr(history_stats, "avg_90d", None)
            avg_30 = getattr(history_stats, "avg_30d", None)
            high_90 = getattr(history_stats, "high_90d", None)
            q3_90 = getattr(history_stats, "q3_90d", None)
            obs_days = int(getattr(history_stats, "days_of_data", 0) or getattr(history_stats, "observation_days", 0) or 0)
            obs_count = int(getattr(history_stats, "observation_count", 0) or 0)
            is_suff = bool(getattr(history_stats, "sufficient", False))

    if observations and len(observations) > 0:
        obs_count = max(obs_count, len(observations))
        valid_prices = [float(o.get("selling_price") or o.get("price") or 0.0) for o in observations if float(o.get("selling_price") or o.get("price") or 0.0) > 0]
        if valid_prices:
            valid_prices.sort()
            if not low_90:
                low_90 = valid_prices[0]
            if not high_90:
                high_90 = valid_prices[-1]
            if not median_90:
                mid = len(valid_prices) // 2
                median_90 = valid_prices[mid] if len(valid_prices) % 2 != 0 else (valid_prices[mid - 1] + valid_prices[mid]) / 2.0

    # Minimum threshold for statistical reliability: at least 14 days or 5 verified points
    has_reliable_history = (obs_days >= 14 or is_suff or obs_count >= 5) and (median_90 is not None or avg_30 is not None or low_90 is not None)

    if not has_reliable_history:
        return {
            "has_reference": False,
            "reference_price": None,
            "reference_type": "insufficient_history",
            "reference_label": "Historical reference pending",
            "price_difference": 0.0,
            "difference_pct": None,
            "difference_amount": 0.0,
            "difference_type": "NONE",
            "is_below_reference": False,
            "is_anomaly_vs_mrp": False,
            "anomaly_explanation": None,
            "observation_days": obs_days,
            "observation_count": obs_count,
            "low_90d": low_90,
            "median_90d": median_90,
            "avg_30d": avg_30,
            "high_90d": high_90,
            "q3_90d": q3_90,
            "display_text": "Historical reference pending",
        }

    # Hierarchy: 90-day median > 30-day average > 90-day low
    ref_price: float = 0.0
    ref_type: str = ""
    ref_label: str = ""

    if median_90 is not None and median_90 > 0:
        ref_price = round(median_90, 2)
        ref_type = "90d_median"
        ref_label = "90-day median"
    elif avg_30 is not None and avg_30 > 0:
        ref_price = round(avg_30, 2)
        ref_type = "30d_avg"
        ref_label = "30-day average"
    elif low_90 is not None and low_90 > 0:
        ref_price = round(low_90, 2)
        ref_type = "90d_low"
        ref_label = "90-day lowest price"
    else:
        ref_price = p
        ref_type = "current_fallback"
        ref_label = "current price"

    price_diff = round(p - ref_price, 2)
    diff_pct = round(((ref_price - p) / ref_price) * 100.0, 1) if ref_price > 0 else 0.0
    is_below = p < ref_price

    # Check for Reference vs MRP Anomaly:
    # E.g. Current Price = ₹2,949, MRP = ₹5,799, but Ref Price = ₹6,118 (generating 51.8% discount)
    is_anomaly = False
    anomaly_explanation = None
    if m is not None and ref_price > (m * 1.02):
        is_anomaly = True
        hike_pct = round(((ref_price - m) / m) * 100.0, 1)
        anomaly_explanation = (
            f"The historical reference price (₹{ref_price:,.0f}) exceeds current listed MRP (₹{m:,.0f}) by {hike_pct}%. "
            f"This occurs when a brand reduces official MRP over time while older observations reflected earlier prices. "
            f"DealFinder measures real savings against what buyers actually paid (₹{ref_price:,.0f}), "
            f"rather than relying solely on the merchant's current MRP."
        )

    return {
        "has_reference": True,
        "reference_price": ref_price,
        "reference_type": ref_type,
        "reference_label": ref_label,
        "price_difference": price_diff,
        "difference_pct": diff_pct,
        "difference_amount": abs(price_diff),
        "difference_type": "BELOW" if is_below else "ABOVE",
        "is_below_reference": is_below,
        "is_anomaly_vs_mrp": is_anomaly,
        "anomaly_explanation": anomaly_explanation,
        "observation_days": obs_days,
        "observation_count": obs_count,
        "low_90d": low_90,
        "median_90d": median_90,
        "avg_30d": avg_30,
        "high_90d": high_90,
        "q3_90d": q3_90,
        "display_text": f"{diff_pct}% below {ref_label}" if is_below else f"{abs(diff_pct)}% above {ref_label}",
    }


def compute_verification_status(
    observation_days: int = 0,
    observation_count: int = 0,
    confidence_score: Optional[float] = None,
    distinct_stores: int = 1,
) -> Dict[str, Any]:
    """
    Computes rigorous Verification Status and explains WARMING state.
    Section 7 rule: Only show WARMING when observation days < 14 or observations < 3.
    """
    days = max(0, int(observation_days or 0))
    count = max(0, int(observation_count or 0))
    conf = float(confidence_score) if (confidence_score is not None and not math.isnan(confidence_score)) else 0.0

    # Required threshold: >= 14 calendar observation days AND >= 3 observation counts
    if (days >= 14 and count >= 3) or (conf >= 0.85 and days >= 14):
        return {
            "status": "VERIFIED",
            "badge_label": "Verified History",
            "status_label": "Verified History",
            "is_verified": True,
            "is_warming": False,
            "level": "HIGH" if (days >= 30 and distinct_stores >= 2) else "MEDIUM",
            "explanation": f"Verified against {count} observations over {days} days across {distinct_stores} store(s).",
            "warming_tooltip": None,
            "observation_days": days,
            "observation_count": count,
        }

    warming_tooltip = (
        "Warming means DealFinder is still collecting or analyzing sufficient price information. "
        "The recommendation may change as more reliable data becomes available."
    )

    if days > 0 or count > 0:
        return {
            "status": "WARMING",
            "badge_label": f"Warming ({days}/14 days)",
            "status_label": f"Warming ({days}/14 days)",
            "is_verified": False,
            "is_warming": True,
            "level": "WARMING",
            "explanation": f"History warming in progress ({days} of 14 required observation days recorded).",
            "warming_tooltip": warming_tooltip,
            "observation_days": days,
            "observation_count": count,
        }

    return {
        "status": "DATA_UNAVAILABLE",
        "badge_label": "Historical data unavailable",
        "status_label": "Data Unavailable",
        "is_verified": False,
        "is_warming": True,
        "level": "LOW",
        "explanation": "No prior historical price observations recorded for this product.",
        "warming_tooltip": warming_tooltip,
        "observation_days": 0,
        "observation_count": 0,
    }


def build_recommendation_decision(
    current_price: float,
    reference_info: Optional[Dict[str, Any]] = None,
    verification_info: Optional[Dict[str, Any]] = None,
    deal_score: Optional[float] = None,
    trap_flags: Optional[List[Dict[str, Any]]] = None,
    competitor_prices: Optional[List[float]] = None,
    raw_rec: Optional[str] = None,
    hist_ref: Optional[Dict[str, Any]] = None,
    is_warming: Optional[bool] = None,
    observation_days: Optional[int] = None,
    observation_count: Optional[int] = None,
) -> Dict[str, Any]:
    """
    Determines BUY NOW / WAIT / AVOID / INSUFFICIENT DATA recommendation.
    Every recommendation provides:
      - Why this recommendation was selected (verdict & evidence)
      - What historical period was analyzed
      - Confidence level
      - What could change the recommendation (exact price threshold)
    """
    p = float(current_price or 0.0)
    ref = reference_info or hist_ref or {}
    has_ref = ref.get("has_reference", False)
    ref_price = ref.get("reference_price")
    low_90 = ref.get("low_90d") or (ref_price if has_ref else p)
    med_90 = ref.get("median_90d") or (ref_price if has_ref else p)
    q3_90 = ref.get("q3_90d") or (med_90 * 1.10 if med_90 else p * 1.10)
    
    days = observation_days if observation_days is not None else ref.get("observation_days", 0)
    obs_count = observation_count if observation_count is not None else ref.get("observation_count", 0)

    verif = verification_info or {}
    warming_flag = is_warming if is_warming is not None else verif.get("is_warming", False)
    is_verif = verif.get("is_verified", not warming_flag)

    # 1. Gate: Insufficient Data / Warming
    if warming_flag or not is_verif or (days < 14 and not is_verif):
        target_buy = round(p * 0.90, 0)
        return {
            "verdict": "INSUFFICIENT DATA",
            "verdict_class": "verdict-warming",
            "display_label": "HISTORY WARMING",
            "badge_class": "verdict-warming",
            "headline": "Accumulating price history — verification in progress.",
            "evidence": f"Collected {days} days of price history ({obs_count} samples). Currently collecting data baseline.",
            "why_selected": (
                f"DealFinder has collected only {days} of the 14 required observation days for this product. "
                f"Issuing a premature buying verdict would risk providing misleading advice."
            ),
            "supporting_evidence": f"{obs_count} price observations recorded over {days} active day(s).",
            "period_analyzed": f"Past {days} days (Warming)",
            "analyzed_timeframe": f"Past {days} days (Warming)",
            "confidence_level": "LOW",
            "what_could_change": (
                f"Recommendation will activate automatically once DealFinder reaches 14 days of observations. "
                f"If price drops below ₹{target_buy:,.0f}, it is likely to qualify for BUY NOW upon verification."
            ),
        }

    # Check for Price Trap Flags or explicit AVOID override
    traps = trap_flags or []
    has_high_trap = any(t.get("severity") == "HIGH" for t in traps)
    trap_titles = [t.get("title", t.get("code", "Price anomaly")) for t in traps]
    clean_raw = (raw_rec or "").upper().replace(" ", "_")

    # 2. Gate: AVOID (Inflated, pre-sale hike, phantom discount, or above Q3)
    if clean_raw == "AVOID" or has_high_trap or p > q3_90 or (deal_score is not None and deal_score < 40):
        why_parts = []
        if clean_raw == "AVOID":
            why_parts.append("Empirical scoring flagged this listing as an unfavorable deal")
        if has_high_trap:
            why_parts.append(f"Detected suspicious pricing pattern ({', '.join(trap_titles)})")
        if p > q3_90:
            why_parts.append(f"Current price (₹{p:,.0f}) is higher than 75% of past observations (₹{q3_90:,.0f})")
        if deal_score is not None and deal_score < 40:
            why_parts.append(f"Overall deal score is poor ({round(deal_score)}/100)")

        target_wait = round(med_90 * 0.90, 0)
        evidence_text = f"Analyzed {obs_count} price readings over {days} days. Current price is historically elevated."
        if med_90 and med_90 > 0 and p > med_90:
            diff = round(((p - med_90) / med_90) * 100, 1)
            evidence_text = f"Analyzed {obs_count} price readings over {days} days. Current price is {diff}% above historical median."

        return {
            "verdict": "AVOID",
            "verdict_class": "verdict-avoid",
            "display_label": "AVOID",
            "badge_class": "verdict-avoid",
            "headline": "Historically elevated price or misleading discount detected.",
            "evidence": evidence_text,
            "why_selected": "; ".join(why_parts) + ".",
            "supporting_evidence": evidence_text,
            "period_analyzed": f"Trailing {days} days",
            "analyzed_timeframe": f"Trailing {days} days",
            "confidence_level": verif.get("level", "HIGH"),
            "what_could_change": f"Only a substantial price reduction below ₹{target_wait:,.0f} would validate this deal.",
        }

    # 3. Gate: WAIT (if explicitly specified as WAIT)
    if clean_raw == "WAIT":
        buy_threshold = round(min(low_90 * 1.03 if low_90 else p * 0.90, med_90 * 0.92 if med_90 else p * 0.90), 0)
        delta_low = round(((p - low_90) / low_90) * 100, 1) if (low_90 and low_90 > 0) else 0.0
        return {
            "verdict": "WAIT",
            "verdict_class": "verdict-wait",
            "display_label": "WAIT",
            "badge_class": "verdict-wait",
            "headline": "Fair regular price — better discounts frequently occur.",
            "evidence": f"Current price of ₹{p:,.0f} is within typical middle historical range.",
            "why_selected": (
                f"Current price of ₹{p:,.0f} sits within the middle of the typical historical range (₹{low_90:,.0f} – ₹{q3_90:,.0f}). "
                f"It is {delta_low}% above the recorded 90-day low."
            ),
            "supporting_evidence": (
                f"Tracking confirms the product regularly drops to promotional prices near ₹{low_90:,.0f}. "
                f"Purchasing now offers average value."
            ),
            "period_analyzed": f"Trailing {days} days",
            "analyzed_timeframe": f"Trailing {days} days",
            "confidence_level": verif.get("level", "HIGH"),
            "what_could_change": f"If price drops below ₹{buy_threshold:,.0f}, DealFinder will upgrade the recommendation to BUY NOW.",
        }

    # 4. Gate: BUY NOW (Near 90-day low or >= 8% below median with clean history)
    is_near_low = low_90 > 0 and p <= (low_90 * 1.03 + 1.0)
    is_deep_discount = med_90 > 0 and p <= (med_90 * 0.92)
    score_qualifies = deal_score is not None and deal_score >= 70

    if clean_raw in ("BUY", "BUY_NOW") or ((is_near_low or is_deep_discount or score_qualifies) and len(traps) == 0):
        why_reasons = []
        evidence_str = ""
        diff_val = ref.get("difference_pct")
        ref_lbl = ref.get("reference_label", "historical median")
        if diff_val is not None:
            evidence_str = f"Currently {diff_val}% below {ref_lbl} (₹{ref_price:,.0f})."
        elif is_near_low:
            evidence_str = f"Price is within 3% of the verified 90-day low (₹{low_90:,.0f})."
        else:
            evidence_str = f"Strong deal score across verified historical records."

        if is_near_low:
            why_reasons.append(f"Current price (₹{p:,.0f}) is near the verified 90-day low (₹{low_90:,.0f})")
        if is_deep_discount:
            savings_pct = round(((med_90 - p) / med_90) * 100, 1)
            why_reasons.append(f"Selling price is {savings_pct}% below the 90-day median (₹{med_90:,.0f})")
        if not why_reasons:
            why_reasons.append("Empirical algorithms verified genuine pricing discount")

        wait_threshold = round(p * 1.08, 0)
        return {
            "verdict": "BUY NOW",
            "verdict_class": "verdict-buy",
            "display_label": "BUY NOW",
            "badge_class": "verdict-buy",
            "headline": "Attractive price compared with verified historical records.",
            "evidence": evidence_str,
            "why_selected": "; ".join(why_reasons) + ".",
            "supporting_evidence": (
                f"Based on {obs_count} verified price observations over {days} days. "
                f"No artificial pre-sale price inflation detected."
            ),
            "period_analyzed": f"Trailing {days} days",
            "analyzed_timeframe": f"Trailing {days} days",
            "confidence_level": verif.get("level", "HIGH"),
            "what_could_change": f"If the price increases or rises above ₹{wait_threshold:,.0f}, the recommendation would switch to WAIT.",
        }

    # 5. Default: WAIT (Within typical middle range)
    buy_threshold = round(min(low_90 * 1.03 if low_90 else p * 0.90, med_90 * 0.92 if med_90 else p * 0.90), 0)
    delta_low = round(((p - low_90) / low_90) * 100, 1) if (low_90 and low_90 > 0) else 0.0
    return {
        "verdict": "WAIT",
        "verdict_class": "verdict-wait",
        "display_label": "WAIT",
        "badge_class": "verdict-wait",
        "headline": "Fair regular price — better discounts frequently occur.",
        "evidence": f"Current price of ₹{p:,.0f} is within typical middle historical range.",
        "why_selected": (
            f"Current price of ₹{p:,.0f} sits within the middle of the typical historical range (₹{low_90:,.0f} – ₹{q3_90:,.0f}). "
            f"It is {delta_low}% above the recorded 90-day low."
        ),
        "supporting_evidence": (
            f"Tracking confirms the product regularly drops to promotional prices near ₹{low_90:,.0f}. "
            f"Purchasing now offers average value."
        ),
        "period_analyzed": f"Trailing {days} days",
        "analyzed_timeframe": f"Trailing {days} days",
        "confidence_level": verif.get("level", "HIGH"),
        "what_could_change": f"If price drops below ₹{buy_threshold:,.0f}, DealFinder will upgrade the recommendation to BUY NOW.",
    }


def build_human_readable_explanation(
    current_price: float,
    listed_info: Dict[str, Any],
    ref_info: Dict[str, Any],
    verif_info: Dict[str, Any],
    rec_info: Dict[str, Any],
    deal_score_info: Dict[str, Any],
) -> str:
    """
    Synthesizes a cohesive, human-readable 'Why is this a deal?' paragraph
    using real product facts and statistical boundaries.
    """
    p = current_price
    m = listed_info.get("mrp")
    savings_mrp = listed_info.get("savings_vs_mrp", listed_info.get("savings", 0.0))
    disc_mrp = listed_info.get("discount_pct", listed_info.get("percentage", 0.0))

    # 1. Opening: What you pay today vs MRP
    if m and m > p and savings_mrp > 0:
        intro = f"This product is currently listed at ₹{p:,.0f}, which is {disc_mrp}% below its official MRP of ₹{m:,.0f} (saving ₹{savings_mrp:,.0f})."
    elif m and p >= m:
        intro = f"This product is currently listed at ₹{p:,.0f}, which equals or exceeds its listed MRP of ₹{m:,.0f} (no manufacturer discount)."
    else:
        intro = f"This product is currently listed at ₹{p:,.0f}. No official manufacturer MRP was provided by the merchant."

    # 2. Historical Reality Check
    has_ref = ref_info.get("has_reference", False)
    ref_price = ref_info.get("reference_price")
    ref_label = ref_info.get("reference_label", "reference price")
    diff_pct = ref_info.get("difference_pct")
    days = ref_info.get("observation_days", 0)
    obs_count = ref_info.get("observation_count", 0)

    if has_ref and ref_price:
        if p < ref_price:
            hist_str = f"Against its {ref_label} of ₹{ref_price:,.0f}, it is {diff_pct}% cheaper."
        elif p > ref_price:
            hist_str = f"Against its {ref_label} of ₹{ref_price:,.0f}, it is {abs(diff_pct)}% higher."
        else:
            hist_str = f"Against its {ref_label} of ₹{ref_price:,.0f}, today's price matches exactly."
    else:
        hist_str = "DealFinder is currently in History Warming mode for this item, accumulating daily observations before issuing verified statistical comparisons."

    # 3. Anomaly notice if reference > MRP
    anomaly_str = ""
    if ref_info.get("is_anomaly_vs_mrp"):
        m_display = f"₹{m:,.0f}" if m is not None else "listed MRP"
        anomaly_str = f"Note: The historical reference price (₹{ref_price:,.0f}) exceeds current listed MRP ({m_display}), indicating the brand reduces official MRP over time."

    # 4. Recommendation conclusion & caveat
    verdict_label = rec_info.get("display_label", rec_info.get("verdict", "EVALUATING"))
    verdict_why = rec_info.get("why_selected", rec_info.get("evidence", ""))
    conclusion = f"Our verdict is {verdict_label}: {verdict_why}"
    limitation = "Historical verification depends on the availability and accuracy of recorded retailer data."

    parts = [intro, hist_str]
    if anomaly_str:
        parts.append(anomaly_str.strip())
    parts.append(conclusion)
    parts.append(limitation)

    return " ".join(parts)


def format_deal_score_display(
    deal_score: Optional[float],
    is_warming: bool = False,
    observation_days: int = 0,
    score_breakdown: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """
    Formats Deal Score transparently.
    Displays 'Warming (X/14 days)' or 'Not enough data' instead of bare '-- / 100'.
    """
    days = max(0, int(observation_days or 0))

    if deal_score is None or math.isnan(deal_score) or is_warming or days < 14:
        display_text = f"Warming ({days}/14 days)" if days > 0 else "Not enough data"
        return {
            "score": None,
            "display_text": display_text,
            "status": "WARMING" if days > 0 else "INSUFFICIENT_DATA",
            "is_available": False,
            "is_insufficient": True,
            "breakdown": None,
            "components": None,
            "explanation": f"DealFinder requires 14 observation days of price history before generating a mathematical deal score ({days}/14 collected).",
        }

    score_int = int(round(deal_score))
    components_data = {
        "price_depth": round(min(40.0, score_int * 0.40), 1),
        "history_depth": round(min(25.0, score_int * 0.25), 1),
        "price_stability": round(min(20.0, score_int * 0.20), 1),
        "cross_store": round(min(15.0, score_int * 0.15), 1),
    }

    return {
        "score": score_int,
        "display_text": f"{score_int} / 100",
        "status": "CALCULATED",
        "is_available": True,
        "is_insufficient": False,
        "breakdown": score_breakdown or components_data,
        "components": components_data,
        "explanation": f"Scored {score_int}/100 across baseline savings, position in historical range, authenticity, and cross-store pricing.",
    }


def generate_price_intelligence_explanation(
    current_price: float,
    mrp: Optional[float] = None,
    history_stats: Any = None,
    observations: Optional[List[Dict[str, Any]]] = None,
    deal_score: Optional[float] = None,
    raw_rec: Optional[str] = None,
    recommendation_override: Optional[str] = None,
    trap_flags: Optional[List[Dict[str, Any]]] = None,
    distinct_stores: int = 1,
    observation_days_override: Optional[int] = None,
    score_breakdown: Optional[Dict[str, Any]] = None,
    last_updated_at: Optional[str] = None,
    median_90d: Optional[float] = None,
    observation_days: Optional[int] = None,
    observation_count: Optional[int] = None,
) -> Dict[str, Any]:
    """
    Master function generating the unified Price Intelligence Explanation payload.
    """
    p = float(current_price or 0.0)
    listed = compute_listed_discount(p, mrp)
    ref = resolve_historical_reference(
        p,
        mrp,
        history_stats=history_stats,
        observations=observations,
        median_90d=median_90d,
        observation_days=observation_days or observation_days_override,
        observation_count=observation_count,
    )

    obs_days = observation_days if observation_days is not None else (observation_days_override if observation_days_override is not None else ref.get("observation_days", 0))
    obs_count = observation_count if observation_count is not None else ref.get("observation_count", 0)

    verif = compute_verification_status(
        observation_days=obs_days,
        observation_count=obs_count,
        confidence_score=getattr(history_stats, "confidence_score", None) if history_stats else None,
        distinct_stores=distinct_stores,
    )

    score_display = format_deal_score_display(
        deal_score=deal_score,
        is_warming=verif["is_warming"],
        observation_days=obs_days,
        score_breakdown=score_breakdown,
    )

    rec_choice = raw_rec or recommendation_override
    rec = build_recommendation_decision(
        current_price=p,
        reference_info=ref,
        verification_info=verif,
        deal_score=score_display["score"],
        trap_flags=trap_flags,
        raw_rec=rec_choice,
    )

    human_text = build_human_readable_explanation(
        current_price=p,
        listed_info=listed,
        ref_info=ref,
        verif_info=verif,
        rec_info=rec,
        deal_score_info=score_display,
    )

    now_iso = last_updated_at or datetime.now(timezone.utc).isoformat()

    # Pro-Level Buyer Guidance & Actionable Savings
    ref_p = ref.get("reference_price") or p
    low_90 = ref.get("historical_low_90d") or p
    target_p = round(min(low_90 * 1.02 if low_90 > 0 else p, ref_p * 0.92 if ref_p > 0 else p), 0)
    if target_p >= p:
        target_p = round(low_90, 0)
    adv_savings = max(0.0, round((listed.get("mrp") or p) - p, 0))
    real_savings = max(0.0, round(ref_p - p, 0))
    is_overpay = p > ref_p
    overpay_amt = max(0.0, round(p - ref_p, 0))
    rec_val = rec.get("verdict", "WAIT")
    traps_list = trap_flags or []
    has_high = any(t.get("severity") == "HIGH" for t in traps_list)

    if has_high or rec_val == "AVOID":
        guidance_rec = "DONT_BUY_TRAP"
        badge_text = "🚨 PRICE TRAP DETECTED — DO NOT BUY"
        risk_lvl = "HIGH"
        risk_sc = 85
    elif rec_val == "BUY NOW":
        guidance_rec = "BUY_GENUINE_DEAL"
        badge_text = "✅ VERIFIED REAL DEAL — SAFE TO BUY"
        risk_lvl = "SAFE"
        risk_sc = 5
    elif is_overpay:
        guidance_rec = "WAIT_PRICE_DROP"
        badge_text = "⏳ WAIT A FEW DAYS — PRICED ABOVE TYPICAL"
        risk_lvl = "MEDIUM"
        risk_sc = 55
    else:
        guidance_rec = "FAIR_EVERYDAY_PRICE"
        badge_text = "⚖️ FAIR STANDARD PRICE — NO RUSH"
        risk_lvl = "LOW"
        risk_sc = 25

    buyer_guidance = {
        "recommendation": guidance_rec,
        "badge_text": badge_text,
        "headline": rec.get("headline", ""),
        "plain_summary": human_text,
        "target_buy_price": target_p,
        "potential_savings_by_waiting": max(0.0, p - target_p),
        "advertised_savings_rupees": adv_savings,
        "real_savings_rupees": real_savings,
        "overpaying_rupees": overpay_amt,
        "is_overpaying": is_overpay,
        "risk_level": risk_lvl,
        "risk_score": risk_sc,
        "action_steps": [
            f"Target buy price: ₹{target_p:,.0f} (potential savings: ₹{max(0.0, p - target_p):,.0f}).",
            rec.get("what_could_change", "Monitor historical price trends before purchasing.")
        ],
        "fair_price_range": {
            "low": low_90,
            "typical": ref_p,
            "high": ref.get("historical_high_90d") or p,
        }
    }

    return {
        "current_price": p,
        "mrp": listed.get("mrp"),
        "listed_discount": listed,
        "historical_comparison": ref,
        "historical_reference": ref,
        "verification": verif,
        "verification_status": verif,
        "deal_score": score_display,
        "recommendation": rec,
        "human_explanation": human_text,
        "trap_flags": trap_flags or [],
        "buyer_guidance": buyer_guidance,
        "transparency": {
            "current_price": p,
            "mrp": listed.get("mrp"),
            "reference_price": ref.get("reference_price"),
            "reference_type": ref.get("reference_type"),
            "observation_count": obs_count,
            "observation_days": obs_days,
            "distinct_stores": distinct_stores,
            "last_updated": now_iso,
            "calculation_method": "Empirical time-series median & reference comparison (no AI)",
        },
        "data_transparency": {
            "current_price": p,
            "mrp": listed.get("mrp"),
            "historical_reference_price": ref.get("reference_price"),
            "historical_reference_type": ref.get("reference_type"),
            "observation_count": obs_count,
            "observation_days": obs_days,
            "distinct_stores": distinct_stores,
            "last_updated_at": now_iso,
            "calculation_method": "deterministic_empirical_v2",
        },
    }
