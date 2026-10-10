"""
Engine 6 - ULTRA Personal Buyer Profile Engine.

Deterministically re-ranks a shortlist using the authenticated buyer's saved
preferences. The profile adds boosts/warnings and contributes *mandatory*
explicit spec preferences into requirement checks (only when the buyer saved
them explicitly). When personalization is disabled the profile exerts zero
influence.
"""
from __future__ import annotations

from datetime import datetime, timezone
from typing import Any, Dict, List, Optional

from ... import requirements as reqmod


def evaluate_profile_order(
    profile: Optional[Dict[str, Any]],
    product_row: Optional[Dict[str, Any]],
    offer_row: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """Compute preference-match signals for a single product."""
    if not profile:
        return {
            "personalization_enabled": True,
            "personalization_score": 0.0,
            "boosts": [], "warnings": [],
            "profile_requirements": {},
            "merged_assertions": {},
            "generated_at": datetime.now(timezone.utc).isoformat(),
        }

    enabled = bool(profile.get("personalization_enabled", True))
    if not enabled:
        return {
            "personalization_enabled": False,
            "personalization_score": 0.0,
            "boosts": [], "warnings": [],
            "profile_requirements": {},
            "merged_assertions": {},
            "generated_at": datetime.now(timezone.utc).isoformat(),
        }

    product = product_row or {}
    offer = offer_row or {}
    boosts: List[Dict[str, Any]] = []
    warnings: List[Dict[str, Any]] = []
    score = 0.0

    brand = (product.get("brand") or "").strip().lower()
    preferred_brands = [str(b).strip().lower() for b in (profile.get("preferred_brands") or [])]
    rejected_brands = [str(b).strip().lower() for b in (profile.get("rejected_brands") or [])]
    preferred_categories = [str(c).strip().lower() for c in (profile.get("preferred_categories") or [])]
    category = ((product.get("category") or product.get("primary_category") or "") or "").strip().lower()

    def _contains(needle: str, haystack: List[str]) -> bool:
        return any(needle and (needle in h or h in needle) for h in haystack)

    if brand and _contains(brand, preferred_brands):
        boosts.append({"type": "preferred_brand", "amount": +0.15,
                       "label": f"Preferred brand {product.get('brand')}."})
        score += 0.15
    if brand and _contains(brand, rejected_brands):
        warnings.append({"type": "rejected_brand",
                         "label": f"Brand {product.get('brand')} is on your rejected brands list."})
        score -= 0.3
    if category and _contains(category, preferred_categories):
        boosts.append({"type": "preferred_category", "amount": +0.10,
                       "label": f"Category '{category}' is a preferred category."})
        score += 0.10

    sensitivity = str(profile.get("budget_sensitivity") or "medium").lower()
    price = None
    if offer:
        price = offer.get("current_price")
    if price is not None and sensitivity in ("high", "low"):
        best = offer_row  # caller already resolved the cheapest verified offer
        value_label = (
            "cost-focused" if sensitivity == "high" else "premium-flexible"
        )
        boosts.append({
            "type": "budget_sensitivity",
            "amount": 0.0,
            "label": f"Budget sensitivity profile is '{value_label}'.",
        })

    priority = str(profile.get("performance_priority") or "balanced").lower()
    if priority in ("performance", "gaming", "high"):
        gpu = product.get("gpu")
        if gpu:
            boosts.append({
                "type": "performance_priority", "amount": +0.10,
                "label": "Performance-first profile matched by dedicated/variant GPU.",
            })
            score += 0.10
        else:
            warnings.append({
                "type": "performance_priority",
                "label": "Performance-first profile but no GPU spec is recorded.",
            })

    return {
        "personalization_enabled": True,
        "personalization_score": round(score, 3),
        "boosts": boosts,
        "warnings": warnings,
        "profile_requirements": profile.get("explicit_spec_preferences") or {},
        "budget_sensitivity": sensitivity,
        "performance_priority": priority,
        "generated_at": datetime.now(timezone.utc).isoformat(),
    }


def merge_profile_requirements(
    query_requirements: Optional[Dict[str, Any]],
    profile_spec_preferences: Optional[Dict[str, Any]],
) -> Dict[str, Any]:
    """Merge explicit profile spec preferences with clear-query requirements.

    Query requirement values take precedence on conflict; profile values fill
    gaps for fields the user has explicitly saved. Returns canonical
    requirements ready for `requirements.evaluate_product_requirements`.
    """
    normalized = reqmod.normalize_requirements(query_requirements)
    profile_reqs = reqmod.normalize_requirements(profile_spec_preferences)
    merged = dict(profile_reqs)
    merged.update(normalized)
    return merged