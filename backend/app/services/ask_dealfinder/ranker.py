"""
Deterministic Relevance Filtering and Ranking Layer for Ask DealFinder.
Evaluates products against budget constraints, technical hardware specifications,
availability, and empirical deal score prior to AI synthesis.
"""
from __future__ import annotations

import re
from typing import List, Tuple

from .models import NormalizedProduct, ShoppingRequirements


def _matches_spec(spec_type: str, required_value: str, product: NormalizedProduct) -> float:
    """Returns a match score (0.0 to 1.0) indicating how well product satisfies the spec."""
    text_to_search = (
        f"{product.name} {product.brand or ''} "
        f"{' '.join(str(v) for v in product.specifications.values())}"
    ).lower()

    req_val = required_value.lower().strip()

    if spec_type == "ram":
        # Check explicit e.g. "16gb" or "16 gb"
        m = re.search(r"(\d+)\s*gb", req_val)
        if m:
            ram_num = m.group(1)
            if re.search(rf"\b{ram_num}\s*gb(?:\s*ram)?\b", text_to_search):
                return 1.0
            # Higher RAM is also acceptable
            for found_ram in re.findall(r"\b(\d+)\s*gb(?:\s*ram)?\b", text_to_search):
                if int(found_ram) >= int(ram_num):
                    return 0.95
        return 0.0

    elif spec_type == "gpu":
        if req_val in ("dedicated", "discrete", "graphics"):
            # Check for known dedicated GPUs
            if re.search(r"\b(rtx|gtx|radeon|arc\s*a\d|discrete|dedicated|nvidia|geforce)\b", text_to_search):
                return 1.0
            return 0.0
        else:
            # Specific GPU e.g. RTX 4050
            clean_gpu = req_val.replace(" ", "")
            if clean_gpu in text_to_search.replace(" ", ""):
                return 1.0
            tokens = req_val.split()
            if all(t in text_to_search for t in tokens):
                return 0.9
            return 0.0

    elif spec_type == "storage":
        m = re.search(r"(\d+)\s*(gb|tb)", req_val)
        if m:
            cap, unit = m.groups()
            pattern = rf"\b{cap}\s*{unit}\b"
            if re.search(pattern, text_to_search):
                return 1.0
        return 0.0

    elif spec_type in ("camera", "battery"):
        # Smartphone camera/battery keywords
        if spec_type in text_to_search or any(word in text_to_search for word in ("mp", "mah", "camera", "battery")):
            return 0.8
        return 0.5

    return 0.5


def score_product_relevance(product: NormalizedProduct, reqs: ShoppingRequirements) -> float:
    """Calculates deterministic relevance score for a product."""
    score = 50.0

    # 1. Budget compliance
    if reqs.budget_max is not None and reqs.budget_max > 0:
        if product.price <= reqs.budget_max:
            # Within budget bonus
            budget_ratio = product.price / reqs.budget_max
            # Reward good value without severely penalizing cheaper items
            score += 30.0 * (1.0 - (0.2 * abs(1.0 - budget_ratio)))
        elif product.price <= reqs.budget_max * 1.10:
            # Minor 10% overrun penalty
            score -= 15.0
        else:
            # Heavy penalty for over-budget
            score -= 60.0

    if reqs.budget_min is not None and reqs.budget_min > 0:
        if product.price < reqs.budget_min:
            score -= 20.0

    # 2. Spec adherence
    for spec_k, spec_v in reqs.required_specs.items():
        spec_match = _matches_spec(spec_k, spec_v, product)
        if spec_match >= 0.8:
            score += 25.0 * spec_match
        elif spec_match == 0.0:
            score -= 25.0

    # 3. Availability
    avail = (product.availability or "").lower()
    if avail in ("in_stock", "available"):
        score += 15.0
    elif avail in ("out_of_stock", "unavailable"):
        score -= 30.0

    # 4. Deal score integration
    if product.deal_score is not None:
        score += (product.deal_score * 0.2)  # up to +20 points

    # 5. Discount
    if product.discount_percent and product.discount_percent > 10:
        score += min(product.discount_percent * 0.2, 10.0)

    return score


def filter_and_rank_products(
    products: List[NormalizedProduct],
    reqs: ShoppingRequirements,
    max_candidates: int = 8,
) -> Tuple[List[NormalizedProduct], List[NormalizedProduct]]:
    """
    Ranks products deterministically.
    Returns:
      (top_matching_products, alternative_products)
    """
    if not products:
        return [], []

    scored_items: List[Tuple[float, NormalizedProduct]] = []
    for p in products:
        s = score_product_relevance(p, reqs)
        scored_items.append((s, p))

    # Sort descending by relevance score
    scored_items.sort(key=lambda x: x[0], reverse=True)

    # Separate into primary matches vs alternatives
    primary: List[NormalizedProduct] = []
    alternatives: List[NormalizedProduct] = []

    for score, prod in scored_items:
        is_over_budget = (
            reqs.budget_max is not None
            and reqs.budget_max > 0
            and prod.price > reqs.budget_max * 1.05
        )

        if not is_over_budget and score > 20.0:
            if len(primary) < max_candidates:
                primary.append(prod)
            elif len(alternatives) < 4:
                alternatives.append(prod)
        else:
            if len(alternatives) < 4:
                alternatives.append(prod)

    # If no primary matches qualified (e.g. everything is slightly above budget or specs were tight),
    # gracefully promote top 3 scored items so user is never left without answers
    if not primary and scored_items:
        primary = [p for _, p in scored_items[:max_candidates]]
        alternatives = [p for _, p in scored_items[max_candidates : max_candidates + 3]]

    return primary, alternatives
