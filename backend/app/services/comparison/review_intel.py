"""
Comparison Review & Rating Intelligence:
Analyzes user ratings, review counts, Bayesian confidence, and flags data availability.
Strictly adheres to Zero Hallucination Policy: missing reviews are never fabricated.
"""

from __future__ import annotations

import logging
from typing import Any, Dict, List, Optional
from app.services.comparison.models import NullableValue

logger = logging.getLogger("dealfinder.comparison.review_intel")

# Bayesian Prior Constants
DEFAULT_PRIOR_WEIGHT_M = 50.0  # m: prior count
DEFAULT_CATEGORY_MEAN_C = 4.0   # C: category prior mean rating


def evaluate_product_reviews(
    product_item: Dict[str, Any],
    prior_m: float = DEFAULT_PRIOR_WEIGHT_M,
    category_mean_c: float = DEFAULT_CATEGORY_MEAN_C,
) -> Dict[str, Any]:
    """
    Extracts customer ratings from product offers and computes Bayesian adjusted rating:
      RV = (v / (v + m)) * R + (m / (v + m)) * C
    where v is review count, R is raw rating, m is prior weight (50), and C is category mean (4.0).

    Strict Zero Hallucination:
    - If no rating is collected, sub_score is NullableValue(value=None, reason="not_collected").
    - No sentiment, complaints, or subjective review themes are invented without raw data.
    """
    best_offer = product_item.get("best_offer")
    offers = product_item.get("all_offers") or []

    rating: Optional[float] = None
    count: Optional[int] = None

    # Check best offer first
    if best_offer:
        r_val = getattr(best_offer, "product_rating", None) or (
            best_offer.get("product_rating") if isinstance(best_offer, dict) else None
        )
        c_val = getattr(best_offer, "product_rating_count", None) or (
            best_offer.get("product_rating_count") if isinstance(best_offer, dict) else None
        )
        if r_val is not None:
            try:
                rating = float(r_val)
                count = int(c_val) if c_val is not None else None
            except (ValueError, TypeError):
                pass

    # Check remaining offers if best offer lacks rating
    if rating is None and offers:
        for o in offers:
            r_val = getattr(o, "product_rating", None) or (
                o.get("product_rating") if isinstance(o, dict) else None
            )
            c_val = getattr(o, "product_rating_count", None) or (
                o.get("product_rating_count") if isinstance(o, dict) else None
            )
            if r_val is not None:
                try:
                    rating = float(r_val)
                    count = int(c_val) if c_val is not None else None
                    break
                except (ValueError, TypeError):
                    continue

    if rating is None:
        return {
            "has_rating": False,
            "rating": None,
            "rating_count": None,
            "confidence_tier": "none",
            "bayesian_rating": None,
            "sub_score": NullableValue(value=None, reason="not_collected"),
            "review_sub_score": None,
            "disclosure": "No verified customer ratings collected in catalog.",
        }

    # Clamp rating to [1.0, 5.0]
    rating = max(1.0, min(5.0, rating))
    v = float(count) if count is not None and count > 0 else 1.0

    # Confidence tier
    if v >= 500:
        conf_tier = "high"
    elif v >= 50:
        conf_tier = "medium"
    elif v > 1:
        conf_tier = "low"
    else:
        conf_tier = "unverified_sample"

    # Bayesian formula: RV = (v / (v + m)) * R + (m / (v + m)) * C
    rv = ((v / (v + prior_m)) * rating) + ((prior_m / (v + prior_m)) * category_mean_c)
    review_sub_score = round((rv / 5.0) * 100.0, 1)

    return {
        "has_rating": True,
        "rating": round(rating, 1),
        "rating_count": count,
        "confidence_tier": conf_tier,
        "bayesian_rating": round(rv, 2),
        "sub_score": NullableValue(value=review_sub_score, reason=None),
        "review_sub_score": review_sub_score,
        "disclosure": f"Bayesian-weighted star rating ({round(rating, 1)}★ from {count or 0:,} ratings; m={int(prior_m)}, C={category_mean_c}).",
    }
