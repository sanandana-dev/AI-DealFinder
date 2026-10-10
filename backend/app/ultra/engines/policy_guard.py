"""
Engine 3 - ULTRA Warranty / Return / Seller Policy Guard.

Deterministically reports whether an offer is protected across warranty,
returns/refunds and seller integrity. Missing data is UNVERIFIED, never
assumed safe.
"""
from __future__ import annotations

from datetime import datetime, timezone
from typing import Any, Dict, List, Optional

VERIFIED = "VERIFIED"
UNVERIFIED = "UNVERIFIED"


def _b(value: Any) -> bool:
    return bool(value)


def policy_assessment(
    policies_row: Optional[Dict[str, Any]],
    offer_row: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    policies = policies_row or {}
    offer = offer_row or {}

    warranty_verified = _b(policies.get("warranty_verified"))
    warranty_months = policies.get("warranty_months")
    warranty_coverage = policies.get("warranty_coverage")

    return_verified = policies.get("return_window_days") is not None
    return_window_days = policies.get("return_window_days")
    replacement = policies.get("replacement_allowed")
    refund = policies.get("refund_allowed")
    has_return_policy = return_verified or replacement is not None or refund is not None

    seller_name = policies.get("seller_name") or offer.get("seller_name")
    seller_rating = policies.get("seller_rating")
    if seller_rating is None:
        seller_rating = offer.get("seller_rating")
    seller_verified = seller_rating is not None and seller_name is not None

    dimensions = {
        "warranty": {
            "status": VERIFIED if warranty_verified else UNVERIFIED,
            "months": warranty_months,
            "coverage": warranty_coverage,
            "detail": (
                f"{warranty_months} months warranty" if warranty_months is not None
                else ("Warranty coverage: " + warranty_coverage if warranty_coverage else
                      "Warranty scope not verified from retailer data.")
            ),
        },
        "returns": {
            "status": VERIFIED if has_return_policy else UNVERIFIED,
            "return_window_days": return_window_days,
            "replacement_allowed": replacement,
            "refund_allowed": refund,
            "detail": _return_detail(return_window_days, replacement, refund),
        },
        "seller_integrity": {
            "status": VERIFIED if seller_verified else UNVERIFIED,
            "seller_name": seller_name,
            "seller_rating": seller_rating,
            "detail": (
                f"Seller '{seller_name}' rated {seller_rating}/5"
                if seller_verified else "Seller identity/rating not verified."
            ),
        },
    }

    verified_count = sum(
        1 for d in dimensions.values() if d["status"] == VERIFIED
    )
    if verified_count == 0:
        overall = UNVERIFIED
    elif verified_count < len(dimensions):
        overall = "PARTIALLY_VERIFIED"
    else:
        overall = VERIFIED

    return {
        "policy_verified": _b(policies.get("policy_verified")),
        "overall_policy_status": overall,
        "dimensions": dimensions,
        "flags": {
            "has_warranty": bool(warranty_months is not None) or warranty_verified,
            "has_return_policy": has_return_policy,
            "seller_verified": seller_verified,
            "unverified_dimensions": [
                k for k, d in dimensions.items() if d["status"] != VERIFIED
            ],
        },
        "fulfillment_type": policies.get("fulfillment_type"),
        "last_verified_at": policies.get("last_verified_at"),
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "_citations": [
            {
                "claim": "Warranty verified" if warranty_verified else "Warranty unverified",
                "evidence": f"{warranty_months} months" if warranty_months else "not provided",
                "source_attribute": "warranty",
                "status": VERIFIED if warranty_verified else UNVERIFIED,
            },
            {
                "claim": "Return policy present" if has_return_policy else "Return policy unknown",
                "evidence": f"{return_window_days} days" if return_window_days else "not provided",
                "source_attribute": "returns",
                "status": VERIFIED if has_return_policy else UNVERIFIED,
            },
        ],
    }


def _return_detail(
    window_days: Any, replacement: Any, refund: Any
) -> str:
    bits: List[str] = []
    if window_days is not None:
        bits.append(f"{window_days}-day return window")
    if replacement is not None:
        bits.append("replacement covered" if replacement else "replacement not covered")
    if refund is not None:
        bits.append("refund covered" if refund else "refund not covered")
    return "; ".join(bits) if bits else "Return/refund terms not verified from retailer data."