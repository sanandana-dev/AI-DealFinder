"""
Engine 7 - ULTRA Negotiation Intelligence.

Deterministically converts verified cost/policy/price-history data into a set
of actionable buyer moves, a best stretch target, and a walkaway price.
No fabricated "inside tips" - every lever maps to verified data.
"""
from __future__ import annotations

from datetime import datetime, timezone
from typing import Any, Dict, List, Optional

from . import cost_intelligence
from ... import db


def _parse_point(price: Any) -> Optional[float]:
    try:
        return float(price)
    except (TypeError, ValueError):
        return None


def negotiation_levers(
    cost: Dict[str, Any],
    policy: Optional[Dict[str, Any]] = None,
    product_row: Optional[Dict[str, Any]] = None,
    history: Optional[List[Dict[str, Any]]] = None,
) -> Dict[str, Any]:
    """Build verified negotiation levers and clear targets."""
    listed = cost.get("listed_price")
    upfront = cost.get("upfront_payable") or listed
    effective = cost.get("potential_effective_cost")
    levers: List[Dict[str, Any]] = []
    unavailable: List[str] = []

    if cost.get("components", {}).get("verified_coupons"):
        levers.append({
            "id": "verified_coupon",
            "kind": "instant_reduction",
            "label": "Verified coupon instant discount",
            "amount": cost.get("instant_discounts", {}).get("total", 0.0),
            "supporting_data": cost.get("instant_discounts", {}).get("items", []),
        })
    else:
        unavailable.append("No verified coupon is currently applied.")

    if cost.get("cashback", {}).get("effective_value"):
        levers.append({
            "id": "verified_cashback",
            "kind": "post_purchase_rebate",
            "label": "Verified cashback / bank offer",
            "amount": cost.get("cashback", {}).get("effective_value", 0.0),
            "supporting_data": cost.get("components", {}).get(
                "verified_bank_offers", []),
        })
    else:
        unavailable.append("No verified cashback or bank offer is available.")

    if policy:
        flags = policy.get("flags", {})
        if flags.get("has_warranty"):
            levers.append({
                "id": "warranty_cover",
                "kind": "risk_reduction",
                "label": "Verified warranty protection",
                "amount": 0.0,
                "supporting_data": policy.get("dimensions", {}).get(
                    "warranty", {}),
            })
        if flags.get("has_return_policy"):
            levers.append({
                "id": "return_cover",
                "kind": "risk_reduction",
                "label": "Verified return/replacement window",
                "amount": 0.0,
                "supporting_data": policy.get("dimensions", {}).get(
                    "returns", {}),
            })
        if not flags.get("has_warranty"):
            unavailable.append("Warranty terms are not verified for this offer.")
        if not flags.get("has_return_policy"):
            unavailable.append("Return terms are not verified for this offer.")

    timing: List[Dict[str, Any]] = []
    price_points = history if history is not None else []
    if product_row:
        try:
            price_points = db.get_history(product_row.get("variant_key") or "")
        except Exception:
            price_points = []

    numeric_points = [_parse_point(p.get("price")) for p in price_points]
    numeric_points = [p for p in numeric_points if p is not None]
    if upfront is not None and numeric_points:
        low, high = min(numeric_points), max(numeric_points)
        position = (float(upfront) - low) / max(1e-9, (high - low))
        timing.append({
            "signal": "Price history signals entry point",
            "current_price": upfront,
            "historical_min": low,
            "historical_max": high,
            "position_in_observed_range": round(position, 3),
            "advice": (
                "Current price is near the low end of its observed range - "
                "reasonable entry without waiting."
                if position < 0.35 else
                "Current price is elevated versus observed range - consider "
                "waiting for a better window."
            ),
        })
    else:
        timing.append({
            "signal": "Insufficient price history",
            "advice": "Price history is unavailable; base any wait decision on "
                      "verified cost data only.",
        })

    stretch = effective if effective is not None else upfront
    savings_vs_listed = (
        round(upfront - listed, 2)
        if upfront is not None and listed is not None else 0.0
    )
    cashback_amount = cost.get("cashback", {}).get("effective_value", 0.0)

    return {
        "levers": levers,
        "unavailable_levers": unavailable,
        "timing": timing,
        "targets": {
            "listed_price": listed,
            "upfront_payable": upfront,
            "stretch_target": stretch,
            "walkaway_price": upfront,
            "max_safe_cashback": cashback_amount,
            "recommended_entry_price": round(stretch - cashback_amount, 2)
            if stretch is not None else None,
        },
        "summary": (
            f"With verified levers, an informed buyer can target around "
            f"₹{stretch:,.0f} (₹{upfront:,.0f} upfront, ₹{cashback_amount:,.0f} "
            f"in verified cashback)."
        ),
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "_citations": [
            {
                "claim": "Discount/cashback levers computed from verified costs",
                "evidence": f"₹{savings_vs_listed:,.0f} below listed price",
                "source_attribute": "offer_costs",
                "status": "VERIFIED",
            }
        ],
    }