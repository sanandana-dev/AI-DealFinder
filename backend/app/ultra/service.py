"""
Assembler for ULTRA Buyer Intelligence.

Combines the deterministic engines into the payloads served by the API and
injected into Ask DealFinder responses for ULTRA callers.
"""
from __future__ import annotations

from datetime import datetime, timezone
from typing import Any, Dict, List, Optional

from . import store
from .engines import (
    alternative_finder,
    cart_optimizer,
    config_intelligence,
    cost_intelligence,
    negotiation,
    policy_guard,
    profile_engine,
    savings_advisor,
)


def build_product_intelligence(
    product_ref: str,
    offer_ref: Optional[str] = None,
    requirements: Optional[Dict[str, Any]] = None,
    profile: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """Assemble the full per-product Buyer Intelligence report."""
    product_row = store.resolve_product(product_ref)
    if not product_row:
        return {
            "error": "PRODUCT_NOT_FOUND",
            "message": f"No catalog product matches reference '{product_ref}'.",
            "generated_at": datetime.now(timezone.utc).isoformat(),
        }

    offer_row = store.resolve_offer(offer_ref, product_row["product_id"])
    product_id = product_row["product_id"]
    offer_id = offer_row["offer_id"] if offer_row else None

    costs_row = store.get_offer_costs(offer_id) if offer_id else None
    policies_row = store.get_offer_policies(offer_id) if offer_id else None

    verification = config_intelligence.verify_configuration(
        product_row, offer_row=offer_row, requirements=requirements
    )
    cost = cost_intelligence.cost_picture(
        (offer_row or {}).get("current_price"), costs_row
    )
    cost_delta = cost_intelligence.compare_listed_vs_total(cost)
    policy = policy_guard.policy_assessment(
        policies_row, offer_row=offer_row
    )
    alternatives = alternative_finder.find_alternatives(
        product_row, offer_row, requirements=requirements
    )
    all_offers = store.list_offers_for_product(product_id)
    savings = savings_advisor.build_savings_advice(
        product_row, offer_row, all_offers=all_offers, costs_row=costs_row
    )
    levers = negotiation.negotiation_levers(
        cost, policy=policy, product_row=product_row
    )

    profile_signal = None
    if profile is not None:
        profile_signal = profile_engine.evaluate_profile_order(
            profile, product_row, offer_row=offer_row
        )
        merged_reqs = profile_engine.merge_profile_requirements(
            requirements, profile.get("explicit_spec_preferences")
        )
        verification = config_intelligence.verify_configuration(
            product_row, offer_row=offer_row, requirements=merged_reqs
        )

    # Deterministic citations for the frontend "how do we know" panel.
    citations = list(verification.get("_citations", []))
    citations.extend(cost.get("_citations", []))
    citations.extend(policy.get("_citations", []))

    recommendations: List[Dict[str, Any]] = []
    if cost_delta.get("delta") is not None and abs(cost_delta.get("delta") or 0) > 0.01:
        recommendations.append({
            "type": "pricing",
            "title": "Advertised vs actual cost",
            "detail": cost_delta["explanation"],
            "confidence": "HIGH",
        })
    if not cost.get("unverified_components"):
        recommendations.append({
            "type": "pricing",
            "title": "Fully verified cost stack",
            "detail": "Delivery and platform fees are verified; the upfront "
                      "payable is a confirmed total.",
            "confidence": "HIGH",
        })
    elif cost["unverified_components"]:
        recommendations.append({
            "type": "pricing",
            "title": "Unverified fees flagged",
            "detail": "Delivery/platform fees are not yet verified for this "
                      "offer; treat the total as an estimate.",
            "confidence": "MEDIUM",
        })
    if policy["flags"]["has_warranty"] and policy["flags"]["has_return_policy"]:
        recommendations.append({
            "type": "protection",
            "title": "Protected purchase",
            "detail": "Warranty and return coverage are verified.",
            "confidence": "HIGH",
        })
    elif not policy["flags"]["has_warranty"] or not policy["flags"]["has_return_policy"]:
        recommendations.append({
            "type": "protection",
            "title": "Coverage gaps",
            "detail": "Warranty or return terms are unverified - confirm with "
                      "the seller before paying.",
            "confidence": "MEDIUM",
        })

    if verification["flags"]["ineligible_for_recommendation"]:
        recommendations.append({
            "type": "eligibility",
            "title": "Does not meet all requirements",
            "detail": "This variant violates one or more mandatory "
                      "requirements and cannot be a primary recommendation.",
            "confidence": "HIGH",
        })

    spec_assurance_level = verification["verification_status"]

    return {
        "product": {
            "product_id": product_id,
            "name": product_row.get("canonical_title"),
            "brand": product_row.get("brand"),
            "variant_key": product_row.get("variant_key"),
            "specifications": {
                k: product_row.get(k) for k in
                ("storage", "ram", "color", "gpu", "screen_size", "cpu")
                if product_row.get(k)
            },
        },
        "selected_offer": {
            "offer_id": offer_id,
            "store": (offer_row or {}).get("store_name"),
            "listed_price": (offer_row or {}).get("current_price"),
            "seller_name": (offer_row or {}).get("seller_name"),
            "seller_rating": (offer_row or {}).get("seller_rating"),
        },
        "configuration_verified": verification["configuration_verified"],
        "spec_assurance_level": spec_assurance_level,
        "eligibility_flags": verification["flags"],
        "cost_intelligence": cost,
        "price_truth": cost_delta,
        "policy_guard": policy,
        "alternative_finder": alternatives,
        "negotiation_intel": levers,
        "savings_intel": savings,
        "how_can_i_pay_less": savings,
        "buyer_profile_signal": profile_signal,
        "recommendations": recommendations,
        "citations": citations[:14],
        "verified_specs": verification["flags"]["verified_fields"],
        "generated_at": datetime.now(timezone.utc).isoformat(),
    }


def build_savings_advice(
    product_ref: str,
    offer_ref: Optional[str] = None,
) -> Dict[str, Any]:
    """Assemble the dedicated 'How Can I Pay Less?' savings advice report."""
    product_row = store.resolve_product(product_ref)
    if not product_row:
        return {
            "status": "DATA_UNAVAILABLE",
            "message": f"No catalog product matches reference '{product_ref}'.",
            "guaranteed_savings": [],
            "total_guaranteed_savings": 0.0,
            "potential_savings": [],
            "total_potential_savings": 0.0,
            "checked_sources": [],
            "generated_at": datetime.now(timezone.utc).isoformat(),
        }

    offer_row = store.resolve_offer(offer_ref, product_row["product_id"])
    all_offers = store.list_offers_for_product(product_row["product_id"])
    offer_id = offer_row["offer_id"] if offer_row else None
    costs_row = store.get_offer_costs(offer_id) if offer_id else None

    return savings_advisor.build_savings_advice(
        product_row,
        offer_row,
        all_offers=all_offers,
        costs_row=costs_row,
    )


def build_cart_optimization(
    user_id: str,
    items: List[Dict[str, Any]],
    target_budget: Optional[float] = None,
    strategy: str = "balanced",
) -> Dict[str, Any]:
    """Optimize a bundle and persist the resulting cart for the ULTRA user."""
    optimized = cart_optimizer.optimize_cart(
        items, target_budget=target_budget, strategy=strategy
    )
    cart = store.create_cart(
        user_id,
        target_budget=target_budget,
        strategy=strategy,
        items=[
            {
                "source_product_id": item.get("product_id"),
                "product_id": item["product_id"],
                "offer_id": item.get("offer_id"),
                "quantity": item.get("quantity") or 1,
                "min_spec_requirements": item.get("min_spec_requirements") or {},
                "line_upfront_payable": item.get("upfront_payable"),
                "line_effective_cost": item.get("potential_effective_cost"),
            }
            for item in optimized["chosen_items"] if item.get("product_id")
        ],
    )
    store.update_cart_totals(
        cart.get("id"),
        optimized["total_upfront_payable"] or 0.0,
        optimized["potential_effective_cost"] or 0.0,
    )
    optimized["cart_id"] = cart.get("id")
    optimized["citations"] = [
        {
            "claim": "Bundle cost stack rebuilt from verified fee/coupon data",
            "evidence": f"chosen {len(optimized['chosen_items'])} items",
            "source_attribute": "offer_costs",
            "status": "VERIFIED",
        }
    ]
    return optimized


def profile_payload(profile: Optional[Dict[str, Any]]) -> Dict[str, Any]:
    if not profile:
        return {}
    return {
        "user_id": profile.get("user_id"),
        "preferred_categories": profile.get("preferred_categories") or [],
        "preferred_brands": profile.get("preferred_brands") or [],
        "rejected_brands": profile.get("rejected_brands") or [],
        "budget_sensitivity": profile.get("budget_sensitivity") or "medium",
        "performance_priority": profile.get("performance_priority") or "balanced",
        "explicit_spec_preferences": profile.get("explicit_spec_preferences") or {},
        "personalization_enabled": bool(profile.get("personalization_enabled", True)),
        "created_at": profile.get("created_at"),
        "updated_at": profile.get("updated_at"),
    }