"""
Engine 2 - ULTRA Verified Cost Intelligence.

Deterministically recomputes what a buyer actually pays by layering verified
fees, coupons and cashback on top of the listed offer price.

Key semantics:
  * Upfront Payable    = listed + verified delivery + verified platform fee
                          + verified mandatory fees - instant discounts - coupons
  * Potential Effective = Upfront Payable - verified cashback/bank-offer value
  * A NULL delivery/platform fee yields delivery_fee_status/platform_fee_status
    UNVERIFIED; it is never silently treated as zero without a flag.
"""
from __future__ import annotations

from datetime import datetime, timezone
from typing import Any, Dict, List, Optional

VERIFIED = "VERIFIED"
UNVERIFIED = "UNVERIFIED"


def _status(value: Any) -> str:
    return VERIFIED if value is not None else UNVERIFIED


def _coupon_value(coupon: Dict[str, Any], listed_price: float) -> float:
    ctype = str(coupon.get("type") or "flat").lower()
    value = coupon.get("value")
    if value is None:
        return 0.0
    try:
        value_f = float(value)
    except (TypeError, ValueError):
        return 0.0
    if ctype in ("percent", "percentage", "%"):
        return round(listed_price * value_f / 100.0, 2)
    return value_f


def _cashback_value(costs: Dict[str, Any], listed_price: float) -> float:
    amount = costs.get("cashback_amount")
    if amount is None:
        return 0.0
    try:
        amount_f = float(amount)
    except (TypeError, ValueError):
        return 0.0
    ctype = str(costs.get("cashback_type") or "flat").lower()
    if ctype in ("percent", "percentage", "%"):
        return round(listed_price * amount_f / 100.0, 2)
    bank_sum = 0.0
    for offer in costs.get("verified_bank_offers") or []:
        if isinstance(offer, dict) and offer.get("value") is not None:
            try:
                bank_sum += float(offer["value"])
            except (TypeError, ValueError):
                pass
    return amount_f + bank_sum


def cost_picture(
    listed_price: Optional[float],
    costs_row: Optional[Dict[str, Any]],
) -> Dict[str, Any]:
    """Build the full cost decomposition for one offer."""
    costs = costs_row or {}
    listed = listed_price if listed_price is not None else costs.get("listed_price")

    delivery_fee = costs.get("delivery_fee")
    platform_fee = costs.get("platform_fee")
    mandatory_fees = costs.get("mandatory_fees") or []
    coupons = costs.get("verified_coupons") or []
    bank_offers = costs.get("verified_bank_offers") or []

    mandatory_total = 0.0
    mandatory_items: List[Dict[str, Any]] = []
    for fee in mandatory_fees:
        if isinstance(fee, dict) and fee.get("amount") is not None:
            try:
                amt = float(fee["amount"])
            except (TypeError, ValueError):
                continue
            label = str(fee.get("label") or "Mandatory fee")
            mandatory_items.append({"label": label, "amount": amt})
            mandatory_total += amt

    coupon_total = 0.0
    coupon_items: List[Dict[str, Any]] = []
    for coupon in coupons:
        if isinstance(coupon, dict) and coupon.get("value") is not None:
            value = _coupon_value(coupon, listed or 0.0)
            coupon_items.append({
                "label": str(coupon.get("label") or "Coupon"),
                "value": value,
                "type": coupon.get("type", "flat"),
            })
            coupon_total += value

    upfront_payable = None
    if listed is not None:
        upfront_payable = round(
            listed
            + (delivery_fee or 0.0)
            + (platform_fee or 0.0)
            + mandatory_total
            - coupon_total,
            2,
        )

    cashback_total = _cashback_value(costs, listed or 0.0)
    effective_cost = (
        None
        if upfront_payable is None
        else round(upfront_payable - cashback_total, 2)
    )

    unverified_components = [
        name
        for name, value in (
            ("delivery_fee", delivery_fee),
            ("platform_fee", platform_fee),
        )
        if value is None
    ]

    return {
        "listed_price": listed,
        "listed_price_status": VERIFIED if listed is not None else UNVERIFIED,
        "components": {
            "delivery_fee": delivery_fee,
            "delivery_fee_status": _status(delivery_fee),
            "platform_fee": platform_fee,
            "platform_fee_status": _status(platform_fee),
            "mandatory_fees": mandatory_items,
            "mandatory_fees_status": (
                VERIFIED if "mandatory_fees" in costs else UNVERIFIED
            ),
            "verified_coupons": coupon_items,
            "verified_bank_offers": bank_offers,
        },
        "instant_discounts": {
            "total": round(coupon_total, 2),
            "items": coupon_items,
        },
        "cashback": {
            "amount": costs.get("cashback_amount"),
            "type": costs.get("cashback_type"),
            "effective_value": round(cashback_total, 2),
        },
        "upfront_payable": upfront_payable,
        "potential_effective_cost": effective_cost,
        "unverified_components": unverified_components,
        "cost_profile_status": (
            VERIFIED
            if upfront_payable is not None and not unverified_components
            else (UNVERIFIED if upfront_payable is None else "PARTIALLY_VERIFIED")
        ),
        "last_verified_at": costs.get("last_verified_at"),
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "_citations": [
            {
                "claim": f"Delivery fee {'verified' if delivery_fee is not None else 'unverified'}",
                "evidence": str(delivery_fee) if delivery_fee is not None else "not provided by retailer",
                "source_attribute": "delivery_fee",
                "status": VERIFIED if delivery_fee is not None else UNVERIFIED,
            },
            {
                "claim": f"Platform fee {'verified' if platform_fee is not None else 'unverified'}",
                "evidence": str(platform_fee) if platform_fee is not None else "not provided by retailer",
                "source_attribute": "platform_fee",
                "status": VERIFIED if platform_fee is not None else UNVERIFIED,
            },
        ],
    }


def compare_listed_vs_total(cost: Dict[str, Any]) -> Dict[str, Any]:
    """Explain the delta between the advertised price and the true cost."""
    listed = cost.get("listed_price")
    upfront = cost.get("upfront_payable")
    if listed is None or upfront is None:
        return {
            "delta": None,
            "delta_kind": "UNCOMPUTABLE",
            "explanation": "Insufficient verified data to compute the true total.",
        }
    delta = round(upfront - listed, 2)
    return {
        "delta": delta,
        "delta_kind": (
            "UNCHANGED" if abs(delta) < 0.01
            else ("ABOVE_LISTED" if delta > 0 else "BELOW_LISTED")
        ),
        "explanation": (
            f"Upfront payable totals ₹{upfront:,.0f} "
            f"({'above' if delta > 0 else 'below' if delta < 0 else 'equal to'}) "
            f"the listed price of ₹{listed:,.0f}."
        ),
    }