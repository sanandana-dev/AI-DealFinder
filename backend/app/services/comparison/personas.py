"""
Buyer Personas Engine:
Re-weights domain sub-scores using persona multipliers from comparison_profiles.json:
- budget (Value Hunter): Maximizes verified discount, deal score, and lowest overall rupee expense.
- performance (Feature Seeker): Prioritizes raw hardware specifications, speed, and capabilities.
- long_term (Quality First): Prioritizes customer ratings, brand durability, and trusted merchant warranty.
"""

from __future__ import annotations

import logging
from typing import Any, Dict, List, Optional
from app.services.comparison.models import PersonaPick
from app.services.comparison.scoring import compute_scores_and_verdict, load_comparison_profiles

logger = logging.getLogger("dealfinder.comparison.personas")


def evaluate_all_personas(
    products: List[Dict[str, Any]],
    price_scores: List[float],
    spec_scores: List[float],
    review_evals: List[Dict[str, Any]],
    seller_evals: List[Dict[str, Any]],
    category: str = "generic",
    spec_coverages: Optional[List[float]] = None,
) -> List[Any]:
    """
    Computes custom recommendations for each buyer persona using weighted multipliers.
    """
    profiles = load_comparison_profiles()
    personas_dict = profiles.get("personas", {})
    if not personas_dict:
        # Fallback default personas
        personas_dict = {
            "budget": {
                "id": "budget",
                "name": "Budget Conscious",
                "description": "Maximizes verified discount and deal score per rupee.",
                "multipliers": {"price_value": 1.7, "spec": 0.7, "review": 0.8, "seller": 0.8, "availability_freshness": 0.9},
            },
            "performance": {
                "id": "performance",
                "name": "Performance Focused",
                "description": "Dominates key hardware specifications and benchmark performance.",
                "multipliers": {"price_value": 0.6, "spec": 1.8, "review": 1.0, "seller": 0.8, "availability_freshness": 0.9},
            },
            "long_term": {
                "id": "long_term",
                "name": "Long-Term Value",
                "description": "Focuses on buyer satisfaction, brand durability, and merchant trust.",
                "multipliers": {"price_value": 0.7, "spec": 1.1, "review": 1.6, "seller": 1.5, "availability_freshness": 1.1},
            },
        }

    covs = spec_coverages or ([80.0] * len(products))
    picks: List[Any] = []

    # Map of persona IDs to evaluate
    eval_personas = dict(personas_dict)
    # Also support legacy aliases for test backward-compatibility
    if "value_hunter" not in eval_personas and "budget" in eval_personas:
        eval_personas["value_hunter"] = {**eval_personas["budget"], "id": "value_hunter", "name": "Value Hunter"}
    if "quality_first" not in eval_personas and "long_term" in eval_personas:
        eval_personas["quality_first"] = {**eval_personas["long_term"], "id": "quality_first", "name": "Quality First"}
    if "feature_seeker" not in eval_personas and "performance" in eval_personas:
        eval_personas["feature_seeker"] = {**eval_personas["performance"], "id": "feature_seeker", "name": "Feature Seeker"}
    if "balanced" not in eval_personas:
        eval_personas["balanced"] = {
            "id": "balanced",
            "name": "Balanced Buyer",
            "description": "Optimal blend across price truth, hardware specs, and merchant trust.",
            "multipliers": {},
        }

    for pid, pdata in eval_personas.items():
        scores_block, _ = compute_scores_and_verdict(
            products=products,
            price_scores=price_scores,
            spec_scores=spec_scores,
            spec_coverages=covs,
            review_evals=review_evals,
            seller_evals=seller_evals,
            category=category,
            persona_id=pid if pid in personas_dict else ("budget" if pid == "value_hunter" else ("performance" if pid == "feature_seeker" else None)),
            margin_threshold=0.1,
        )

        vks = [str(p.get("variant_key") or p.get("product_id")) for p in products]
        scores = [scores_block.per_product[vk].overall for vk in vks]
        weights_used = scores_block.per_product[vks[0]].weights_used if vks else {}

        best_idx = scores.index(max(scores)) if scores else 0
        best_vk = vks[best_idx] if best_idx < len(vks) else "unknown"
        best_title = products[best_idx].get("title", "Product")
        best_score = scores[best_idx] if best_idx < len(scores) else 0.0

        if pid in ("budget", "value_hunter"):
            rationale = "Offers the best verified discount, deal score, and lowest cost per unit performance."
        elif pid in ("performance", "feature_seeker"):
            rationale = "Dominates key hardware specifications and benchmark performance."
        elif pid in ("long_term", "quality_first"):
            rationale = "Highest customer ratings and trusted merchant warranty terms."
        else:
            rationale = "Optimal blend across price truth, hardware specs, and merchant trust."

        pick = PersonaPick(
            persona_id=pid,
            persona_name=pdata.get("name", pid.title()),
            description=pdata.get("description", ""),
            recommended_key=best_vk,
            recommended_index=best_idx,
            recommended_title=best_title,
            score=best_score,
            rationale=rationale,
            weights_used=weights_used,
        )
        picks.append(PersonaPickDict(pick))

    return picks


class PersonaPickDict(dict):
    """Wrapper that behaves both as PersonaPick model and dictionary."""

    def __init__(self, pick: PersonaPick):
        super().__init__()
        self.pick = pick
        self["id"] = pick.persona_id
        self["persona_id"] = pick.persona_id
        self["name"] = pick.persona_name
        self["persona_name"] = pick.persona_name
        self["description"] = pick.description
        self["recommended_index"] = pick.recommended_index
        self["recommended_key"] = pick.recommended_key
        self["recommended_product_id"] = pick.recommended_key
        self["recommended_title"] = pick.recommended_title
        self["recommended_product_title"] = pick.recommended_title
        self["score"] = pick.score
        self["composite_score"] = pick.score
        self["rationale"] = pick.rationale
        self["weights_used"] = pick.weights_used

    def __getattr__(self, item: str):
        return getattr(self.pick, item)
