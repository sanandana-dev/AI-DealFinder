"""
Decision Engine: Evaluates strict precedence rules to output BUY NOW / WAIT / AVOID / UNAVAILABLE.
Deterministic, evidence-backed verdicts with confidence scoring and structured reasons.
"""
from __future__ import annotations

import statistics
from typing import Any, Dict, List, Optional, Tuple

from ..intel_config import (
    AVOID_A1_MIN_CONFIDENCE,
    AVOID_A1_PRICE_RATIO,
    AVOID_A1_SAVINGS_INR,
    AVOID_A2_AVG_RATIO,
    AVOID_A2_HIGH_RATIO,
    AVOID_A2_MIN_DAYS,
    AVOID_A3_WARNING_COUNT,
    AVOID_A4_MAX_RATING,
    AVOID_A4_MIN_REVIEWS,
    BUY_B1_AVG_RATIO,
    BUY_B1_LOW_RATIO,
    BUY_B1_MIN_SCORE,
    BUY_B2_MAX_CONFIDENCE,
    BUY_B2_MIN_SCORE,
    BUY_B2_MIN_STORES,
    SANITY_MAX_MRP_RATIO,
    SANITY_MAX_PRICE,
    WAIT_W2_AVG_MAX_RATIO,
    WAIT_W2_AVG_MIN_RATIO,
    WAIT_W2_MIN_DAYS,
    WAIT_W3_LOW_RATIO,
    WAIT_W3_MIN_DAYS,
    WAIT_W3_SLOPE_THRESHOLD,
    WAIT_W6_MAX_SCORE,
    WAIT_W6_MIN_SCORE,
)
from ..models import Availability


def determine_evidence_level(observed_days_30: int, other_stores_count: int) -> str:
    """
    Evidence levels:
    - none: observed_days_30 < 3 and no other store
    - limited: < 7 days or only 1 other store
    - moderate: 7-13 days or >= 2 other stores
    - strong: >= 14 days AND >= 2 other stores
    """
    if observed_days_30 >= 14 and other_stores_count >= 2:
        return "strong"
    if observed_days_30 >= 7 or other_stores_count >= 2:
        return "moderate"
    if observed_days_30 >= 3 or other_stores_count >= 1:
        return "limited"
    return "none"


def calculate_confidence(
    observed_days_30: int,
    history_scope: str,
    other_same_stores_count: int,
    match_confidences: List[float],
    freshness_weights: List[float],
    has_data_quality_finding: bool = False,
) -> int:
    """
    Computes deterministic confidence score (5 to 95).
    """
    history_cov = min(1.0, observed_days_30 / 14.0)
    if history_scope == "variant_market":
        history_cov *= 0.8
    elif history_scope == "none":
        history_cov = 0.0

    store_cov = min(1.0, (1.0 + other_same_stores_count) / 3.0)
    mean_match = statistics.mean(match_confidences) if match_confidences else 0.85
    mean_fresh = statistics.mean(freshness_weights) if freshness_weights else 0.90

    raw_conf = round(100.0 * (0.40 * history_cov + 0.20 * store_cov + 0.20 * mean_match + 0.20 * mean_fresh))

    if observed_days_30 < 3:
        raw_conf = min(50, raw_conf)

    if has_data_quality_finding:
        raw_conf = max(5, raw_conf - 10)

    return max(5, min(95, raw_conf))


def evaluate_decision(
    current_price: Optional[float],
    current_mrp: Optional[float],
    availability: Optional[Availability],
    deal_score: Optional[float],
    history_windows: Dict[str, Any],
    history_scope: str,
    mrp_findings: List[Dict[str, Any]],
    other_same_offers: List[Dict[str, Any]],
    product_rating: Optional[float] = None,
    review_count: Optional[int] = None,
    source_match_confidence: float = 1.0,
    source_freshness_weight: float = 1.0,
) -> Dict[str, Any]:
    """
    Executes rules 0 (UNAVAILABLE) -> 1 (AVOID) -> 2 (WAIT) -> 3 (BUY NOW) -> 4 (Default WAIT).
    Returns complete verdict dictionary with reasons and historical context.
    """
    reasons: List[Dict[str, Any]] = []

    # Window metrics
    w30 = history_windows.get("30") or history_windows.get("30d") or {}
    w90 = history_windows.get("90") or history_windows.get("90d") or {}
    obs_30 = w30.get("observed_days", 0)
    avg_30 = w30.get("avg")
    low_90 = w90.get("low")
    high_90 = w90.get("high")
    trend_30 = w30.get("trend")

    in_stock_same = [
        o for o in other_same_offers
        if o.get("state") == "AVAILABLE" and o.get("price") is not None and o.get("price") > 0
    ]
    other_stores_count = len(in_stock_same)

    evidence_level = determine_evidence_level(obs_30, other_stores_count)

    # Historical context summary
    historical_context = {
        "current": current_price,
        "avg_30d": avg_30,
        "lowest_observed": low_90 or (w30.get("low") if obs_30 >= 3 else None),
        "observed_days": obs_30,
        "scope": history_scope,
    }

    warning_count = sum(1 for f in mrp_findings if f.get("severity") == "warning")
    notice_count = sum(1 for f in mrp_findings if f.get("severity") == "notice")
    has_dq = any(f.get("code") == "DATA_QUALITY" for f in mrp_findings)

    # 0. Rule 0: UNAVAILABLE
    if (
        current_price is None
        or current_price <= 0
        or current_price > SANITY_MAX_PRICE
        or (current_mrp is not None and current_mrp > current_price * SANITY_MAX_MRP_RATIO)
    ):
        reason_msg = "Could not read a valid price from the product page."
        if current_price is not None and current_price > SANITY_MAX_PRICE:
            reason_msg = f"Listing price (INR {current_price:,.0f}) exceeds verification sanity threshold."
        elif current_mrp is not None and current_price is not None and current_mrp > current_price * SANITY_MAX_MRP_RATIO:
            reason_msg = f"MRP (INR {current_mrp:,.0f}) is more than 10x listing price; data cannot be verified."

        reasons.append({
            "text": reason_msg,
            "polarity": "neutral",
            "evidence": {"current_price": current_price, "current_mrp": current_mrp},
            "provenance": "UNAVAILABLE",
        })
        return {
            "decision": "UNAVAILABLE",
            "confidence": 10,
            "evidence_level": "none",
            "reasons": reasons,
            "historical_context": historical_context,
        }

    # Match & freshness collections for confidence calculation
    all_matches = [source_match_confidence] + [float(o.get("match_confidence", 0.9)) for o in in_stock_same]
    all_fresh = [source_freshness_weight] + [0.95 for _ in in_stock_same]
    confidence = calculate_confidence(obs_30, history_scope, other_stores_count, all_matches, all_fresh, has_dq)

    # 1. Rule 1: AVOID
    # A1: Better verified alternative
    for alt in in_stock_same:
        alt_price = float(alt["price"])
        alt_conf = float(alt.get("match_confidence", 0.0))
        if (
            alt_conf >= AVOID_A1_MIN_CONFIDENCE
            and alt_price <= current_price * AVOID_A1_PRICE_RATIO
            and (current_price - alt_price) >= AVOID_A1_SAVINGS_INR
        ):
            reasons.append({
                "text": f"Found the identical item on {alt.get('store_name', 'another store')} for INR {alt_price:,.0f} (saves INR {current_price - alt_price:,.0f}).",
                "polarity": "negative",
                "evidence": {"alt_store": alt.get("store_name"), "alt_price": alt_price, "savings": current_price - alt_price},
                "provenance": "OBSERVED",
            })
            return {
                "decision": "AVOID",
                "confidence": confidence,
                "evidence_level": evidence_level,
                "reasons": reasons,
                "historical_context": historical_context,
            }

    # A2: Buying near observed peak
    if (
        obs_30 >= AVOID_A2_MIN_DAYS
        and high_90 is not None
        and current_price >= (high_90 * AVOID_A2_HIGH_RATIO)
        and avg_30 is not None
        and current_price >= (avg_30 * AVOID_A2_AVG_RATIO)
    ):
        reasons.append({
            "text": f"Current price (INR {current_price:,.0f}) is near the 90-day high (INR {high_90:,.0f}) and {((current_price - avg_30) / avg_30 * 100):.1f}% above the 30-day average.",
            "polarity": "negative",
            "evidence": {"current_price": current_price, "high_90d": high_90, "avg_30d": avg_30},
            "provenance": "OBSERVED",
        })
        return {
            "decision": "AVOID",
            "confidence": confidence,
            "evidence_level": evidence_level,
            "reasons": reasons,
            "historical_context": historical_context,
        }

    # A3: Repeated unusual pricing
    if warning_count >= AVOID_A3_WARNING_COUNT:
        warn_msgs = [f["message"] for f in mrp_findings if f.get("severity") == "warning"]
        reasons.append({
            "text": f"Multiple unusual discount or MRP patterns detected ({len(warn_msgs)} warnings).",
            "polarity": "negative",
            "evidence": {"warnings": warn_msgs},
            "provenance": "OBSERVED",
        })
        return {
            "decision": "AVOID",
            "confidence": confidence,
            "evidence_level": evidence_level,
            "reasons": reasons,
            "historical_context": historical_context,
        }

    # A4: Low rating at volume
    if (
        product_rating is not None
        and review_count is not None
        and product_rating <= AVOID_A4_MAX_RATING
        and review_count >= AVOID_A4_MIN_REVIEWS
    ):
        reasons.append({
            "text": f"Product has low customer satisfaction ({product_rating:.1f}/5 across {review_count:,} reviews).",
            "polarity": "negative",
            "evidence": {"product_rating": product_rating, "review_count": review_count},
            "provenance": "OBSERVED",
        })
        return {
            "decision": "AVOID",
            "confidence": confidence,
            "evidence_level": evidence_level,
            "reasons": reasons,
            "historical_context": historical_context,
        }

    # 2. Rule 2: WAIT
    # W1: Out of stock or availability not confirmed
    if availability not in (Availability.IN_STOCK, None) and availability == Availability.OUT_OF_STOCK:
        reasons.append({
            "text": "Product is currently out of stock or availability is unconfirmed.",
            "polarity": "negative",
            "evidence": {"availability": str(availability)},
            "provenance": "OBSERVED",
        })
        return {
            "decision": "WAIT",
            "confidence": confidence,
            "evidence_level": evidence_level,
            "reasons": reasons,
            "historical_context": historical_context,
        }

    # W2: 103%-108% of 30-day average
    if (
        obs_30 >= WAIT_W2_MIN_DAYS
        and avg_30 is not None
        and current_price >= (avg_30 * WAIT_W2_AVG_MIN_RATIO)
        and current_price <= (avg_30 * WAIT_W2_AVG_MAX_RATIO)
    ):
        diff_pct = round(((current_price - avg_30) / avg_30) * 100, 1)
        reasons.append({
            "text": f"Current price (INR {current_price:,.0f}) is {diff_pct}% above the observed 30-day average (INR {avg_30:,.0f}).",
            "polarity": "neutral",
            "evidence": {"current_price": current_price, "avg_30d": avg_30, "diff_pct": diff_pct},
            "provenance": "OBSERVED",
        })
        return {
            "decision": "WAIT",
            "confidence": confidence,
            "evidence_level": evidence_level,
            "reasons": reasons,
            "historical_context": historical_context,
        }

    # W3: Observed falling trend
    if (
        obs_30 >= WAIT_W3_MIN_DAYS
        and trend_30 == "falling"
        and low_90 is not None
        and current_price > (low_90 * WAIT_W3_LOW_RATIO)
    ):
        reasons.append({
            "text": f"Price is following an observed downward trajectory and remains above the 90-day low (INR {low_90:,.0f}).",
            "polarity": "neutral",
            "evidence": {"current_price": current_price, "low_90d": low_90, "trend": trend_30},
            "provenance": "OBSERVED",
        })
        return {
            "decision": "WAIT",
            "confidence": confidence,
            "evidence_level": evidence_level,
            "reasons": reasons,
            "historical_context": historical_context,
        }

    # W4: Exactly one warning-level finding
    if warning_count == 1:
        warn_msg = next(f["message"] for f in mrp_findings if f.get("severity") == "warning")
        reasons.append({
            "text": f"Pricing warning: {warn_msg}",
            "polarity": "negative",
            "evidence": {"warning": warn_msg},
            "provenance": "OBSERVED",
        })
        return {
            "decision": "WAIT",
            "confidence": confidence,
            "evidence_level": evidence_level,
            "reasons": reasons,
            "historical_context": historical_context,
        }

    # W5: Insufficient evidence
    if obs_30 < 3 and other_stores_count < 2:
        reasons.append({
            "text": "Not enough history or comparison data to judge yet.",
            "polarity": "neutral",
            "evidence": {"observed_days_30": obs_30, "other_stores_count": other_stores_count},
            "provenance": "OBSERVED",
        })
        return {
            "decision": "WAIT",
            "confidence": min(50, confidence),
            "evidence_level": "none" if obs_30 == 0 and other_stores_count == 0 else "limited",
            "reasons": reasons,
            "historical_context": historical_context,
        }

    # W6: Deal score between 50 and 69.9
    if deal_score is not None and WAIT_W6_MIN_SCORE <= deal_score <= WAIT_W6_MAX_SCORE:
        reasons.append({
            "text": f"Deal score ({deal_score:.0f}/100) reflects fair market value rather than a verified discount.",
            "polarity": "neutral",
            "evidence": {"deal_score": deal_score},
            "provenance": "OBSERVED",
        })
        return {
            "decision": "WAIT",
            "confidence": confidence,
            "evidence_level": evidence_level,
            "reasons": reasons,
            "historical_context": historical_context,
        }

    # 3. Rule 3: BUY NOW
    # B1: History-backed BUY NOW
    b1_price_check = False
    if avg_30 is not None and current_price <= (avg_30 * BUY_B1_AVG_RATIO):
        b1_price_check = True
    elif low_90 is not None and current_price <= (low_90 * BUY_B1_LOW_RATIO):
        b1_price_check = True

    if (
        deal_score is not None
        and deal_score >= BUY_B1_MIN_SCORE
        and warning_count == 0
        and evidence_level in ("moderate", "strong")
        and b1_price_check
    ):
        if avg_30 is not None and current_price <= avg_30:
            diff_below = round(((avg_30 - current_price) / avg_30) * 100, 1)
            reasons.append({
                "text": f"Current price is {diff_below}% below the observed 30-day average (INR {avg_30:,.0f}).",
                "polarity": "positive",
                "evidence": {"current_price": current_price, "avg_30d": avg_30, "savings_pct": diff_below},
                "provenance": "OBSERVED",
            })
        if low_90 is not None and current_price <= (low_90 * 1.01):
            reasons.append({
                "text": f"Price matches or beats the lowest observed price in 90 days (INR {low_90:,.0f}).",
                "polarity": "positive",
                "evidence": {"current_price": current_price, "low_90d": low_90},
                "provenance": "OBSERVED",
            })
        if other_stores_count > 0:
            cheapest_alt = min(float(o["price"]) for o in in_stock_same)
            if current_price < cheapest_alt:
                reasons.append({
                    "text": f"Another store lists the same product INR {cheapest_alt - current_price:,.0f} higher.",
                    "polarity": "positive",
                    "evidence": {"cheapest_alt": cheapest_alt, "difference": cheapest_alt - current_price},
                    "provenance": "OBSERVED",
                })
        if warning_count == 0 and notice_count == 0 and obs_30 >= 7:
            reasons.append({
                "text": f"No unusual MRP movement detected in {obs_30} observed days.",
                "polarity": "positive",
                "evidence": {"observed_days_30": obs_30},
                "provenance": "OBSERVED",
            })
        return {
            "decision": "BUY_NOW",
            "confidence": confidence,
            "evidence_level": evidence_level,
            "reasons": reasons[:5],
            "historical_context": historical_context,
        }

    # B2: Cross-store comparison only BUY NOW (allowed only if B1 is false)
    if (
        other_stores_count >= BUY_B2_MIN_STORES
        and deal_score is not None
        and deal_score >= BUY_B2_MIN_SCORE
        and warning_count == 0
        and notice_count == 0
        and all(current_price <= float(o["price"]) for o in in_stock_same)
    ):
        cheapest_alt = min(float(o["price"]) for o in in_stock_same)
        reasons.append({
            "text": f"Cheapest verified price among {1 + other_stores_count} stores (next best is INR {cheapest_alt:,.0f}).",
            "polarity": "positive",
            "evidence": {"cheapest_alt": cheapest_alt, "stores_compared": 1 + other_stores_count},
            "provenance": "OBSERVED",
        })
        reasons.append({
            "text": "Based on cross-store comparison only; no price history yet.",
            "polarity": "neutral",
            "evidence": {"observed_days_30": obs_30},
            "provenance": "OBSERVED",
        })
        return {
            "decision": "BUY_NOW",
            "confidence": min(BUY_B2_MAX_CONFIDENCE, confidence),
            "evidence_level": evidence_level,
            "reasons": reasons[:5],
            "historical_context": historical_context,
        }

    # 4. Default: WAIT
    reasons.append({
        "text": "Current price does not represent a significant discount against historical baseline.",
        "polarity": "neutral",
        "evidence": {"current_price": current_price, "deal_score": deal_score},
        "provenance": "OBSERVED",
    })
    if obs_30 > 0 and obs_30 < 7:
        reasons.append({
            "text": f"Price history covers only {obs_30} observed days, so confidence is reduced.",
            "polarity": "neutral",
            "evidence": {"observed_days_30": obs_30},
            "provenance": "OBSERVED",
        })

    return {
        "decision": "WAIT",
        "confidence": min(55, confidence),
        "evidence_level": evidence_level,
        "reasons": reasons[:5],
        "historical_context": historical_context,
    }
