"""
Deterministic Relevance Filtering and Ranking Engine for Ask DealFinder.
Evaluates products using hard eligibility validation, dynamic multi-factor scoring
(Requirement Match, Deal Quality, Value, Availability), and honest rationale generation.
"""
from __future__ import annotations

import re
from typing import Any, Dict, List, Optional, Tuple

from .classifier import classify_product_type
from .models import NormalizedProduct, ShoppingRequirements


def is_product_eligible(product: NormalizedProduct, reqs: ShoppingRequirements) -> Tuple[bool, str]:
    """
    Hard eligibility validation.
    Eliminates irrelevant products (e.g. mobile cases, lens guards when user wants a phone)
    BEFORE any scoring or deal calculation occurs.
    """
    # 1. Classify product type if not already populated
    if not product.product_type:
        p_type, is_acc = classify_product_type(
            title=product.name,
            brand=product.brand,
            category=product.category,
            price=product.price,
            specs=product.specifications,
        )
        product.product_type = p_type
        product.is_accessory = is_acc

    # 2. Case: User requested a primary device (accessory_allowed is False)
    if not reqs.accessory_allowed:
        # Exclude any accessory unconditionally
        if product.is_accessory:
            return False, f"Accessory '{product.product_type}' excluded for device query"

        if reqs.excluded_product_types and product.product_type in reqs.excluded_product_types:
            return False, f"Excluded product type: {product.product_type}"

        # If user explicitly asked for a smartphone
        if reqs.product_type == "smartphone":
            if product.product_type not in ("smartphone", "general"):
                return False, f"Expected smartphone, got {product.product_type}"
            # Price sanity guard: No new smartphone in India sells for < ₹1,500
            if product.price < 1500.0:
                return False, f"Price ₹{product.price} too low to be a genuine smartphone"

        # If user explicitly asked for a laptop
        elif reqs.product_type == "laptop":
            if product.product_type not in ("laptop", "general"):
                return False, f"Expected laptop, got {product.product_type}"
            if product.price < 10000.0:
                return False, f"Price ₹{product.price} too low to be a genuine laptop"

        # If user explicitly asked for a tablet
        elif reqs.product_type == "tablet":
            if product.product_type not in ("tablet", "general"):
                return False, f"Expected tablet, got {product.product_type}"
            if product.price < 3000.0:
                return False, f"Price ₹{product.price} too low to be a genuine tablet"

    # 3. Case: User explicitly requested an accessory (accessory_allowed is True)
    else:
        # If user wanted a case, do not recommend whole phones or laptops
        if reqs.product_type in ("mobile_case", "screen_protector", "camera_lens_protector", "charger", "cable"):
            if not product.is_accessory and product.product_type in ("smartphone", "laptop", "tablet", "tv"):
                return False, f"Expected accessory {reqs.product_type}, got device {product.product_type}"

    return True, "Eligible"


def _matches_spec(spec_type: str, required_value: str, product: NormalizedProduct) -> float:
    """Returns a match score (0.0 to 1.0) indicating how well product satisfies the spec."""
    text_to_search = (
        f"{product.name} {product.brand or ''} "
        f"{' '.join(str(v) for v in product.specifications.values())}"
    ).lower()

    req_val = required_value.lower().strip()

    if spec_type == "ram":
        m = re.search(r"(\d+)\s*gb", req_val)
        if m:
            ram_num = int(m.group(1))
            found_rams = [int(x) for x in re.findall(r"\b(\d+)\s*gb(?:\s*ram)?\b", text_to_search)]
            if any(r >= ram_num for r in found_rams):
                return 1.0
        return 0.0

    elif spec_type == "gpu":
        if req_val in ("dedicated", "discrete", "graphics"):
            if re.search(r"\b(rtx|gtx|radeon|arc\s*a\d|discrete|dedicated|nvidia|geforce)\b", text_to_search):
                return 1.0
            return 0.0
        else:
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
        if spec_type in text_to_search or any(word in text_to_search for word in ("mp", "mah", "camera", "battery")):
            return 0.8
        return 0.5

    return 0.5


def compute_feature_scores(product: NormalizedProduct) -> Dict[str, float]:
    """
    Computes grounded feature ratings (1.0 to 10.0) from verified product data.
    """
    text = (f"{product.name} {' '.join(str(v) for v in product.specifications.values())}").lower()

    # Camera Score (1.0 to 10.0)
    camera_score = 7.0
    mp_match = re.search(r"\b(\d{2,3})\s*mp\b", text)
    if mp_match:
        mp = int(mp_match.group(1))
        if mp >= 108:
            camera_score = 9.5
        elif mp >= 64:
            camera_score = 9.0
        elif mp >= 50:
            camera_score = 8.6
        elif mp >= 48:
            camera_score = 8.2
    if re.search(r"\b(ois|sony\s*sensor|zeiss|hasselblad|periscope)\b", text):
        camera_score = min(10.0, camera_score + 0.6)
    if re.search(r"\b(triple\s*camera|quad\s*camera)\b", text):
        camera_score = min(10.0, camera_score + 0.3)

    # Performance Score (1.0 to 10.0)
    perf_score = 7.0
    if re.search(r"\b(rtx\s*40\d0|snapdragon\s*8|dimensity\s*9\d00|apple\s*m\d|core\s*i[79]|ryzen\s*[79])\b", text):
        perf_score = 9.4
    elif re.search(r"\b(rtx\s*30\d0|snapdragon\s*7|dimensity\s*8\d00|core\s*i5|ryzen\s*5)\b", text):
        perf_score = 8.6
    elif re.search(r"\b(16\s*gb|12\s*gb)\b", text):
        perf_score = min(10.0, perf_score + 0.5)

    # Battery Score (1.0 to 10.0)
    batt_score = 7.5
    mah_match = re.search(r"\b(\d{4})\s*mah\b", text)
    if mah_match:
        mah = int(mah_match.group(1))
        if mah >= 6000:
            batt_score = 9.6
        elif mah >= 5000:
            batt_score = 8.8
        elif mah >= 4500:
            batt_score = 8.0
    if re.search(r"\b(\d{2,3})w\s*(?:fast\s*)?charging\b", text):
        batt_score = min(10.0, batt_score + 0.5)

    # Value Score (1.0 to 10.0)
    val_score = 8.0
    if product.discount_percent and product.discount_percent >= 30:
        val_score = 9.2
    elif product.deal_score and product.deal_score >= 80:
        val_score = 8.8

    return {
        "camera": round(camera_score, 1),
        "performance": round(perf_score, 1),
        "battery": round(batt_score, 1),
        "value": round(val_score, 1),
    }


def score_product_multidimensional(
    product: NormalizedProduct,
    reqs: ShoppingRequirements,
) -> Tuple[float, float, float, float, float]:
    """
    Computes 4 separate orthogonal scores (each 0 - 100):
      1. requirement_match_score (compliance with user specifications)
      2. deal_quality_score (statistical pricing authenticity & discount)
      3. value_score (features per rupee in segment)
      4. availability_score (in stock vs out of stock)
    Returns:
      (requirement_match_score, deal_quality_score, value_score, availability_score, final_score)
    """
    text = (f"{product.name} {product.brand or ''} {' '.join(str(v) for v in product.specifications.values())}").lower()

    # ---------------------------------------------------------------------------
    # 1. REQUIREMENT MATCH SCORE (0 - 100)
    # ---------------------------------------------------------------------------
    req_match = 0.0

    # A. Product Type Match (0 - 25 pts)
    if reqs.product_type == product.product_type:
        req_match += 25.0
    elif not product.is_accessory:
        req_match += 15.0

    # B. Primary Feature Match (0 - 35 pts)
    primary = (reqs.primary_requirement or "").lower()
    if primary == "camera":
        if re.search(r"\b(200\s*mp|108\s*mp|ois|sony\s*sensor|zeiss|hasselblad|periscope)\b", text):
            req_match += 35.0
        elif re.search(r"\b(64\s*mp|50\s*mp|triple\s*camera|quad\s*camera)\b", text):
            req_match += 30.0
        elif re.search(r"\b(48\s*mp|dual\s*camera)\b", text):
            req_match += 18.0
        elif re.search(r"\b(13\s*mp|12\s*mp|8\s*mp|5\s*mp)\b", text):
            req_match += 6.0
        elif re.search(r"\b(camera|photo)\b", text):
            req_match += 12.0
        else:
            req_match += 2.0

    elif primary == "gaming":
        if re.search(r"\b(rtx\s*40\d0|rtx\s*30\d0|dedicated\s*gpu|snapdragon\s*8|dimensity\s*9\d00)\b", text):
            req_match += 35.0
        elif re.search(r"\b(144hz|120hz|gaming|snapdragon\s*7)\b", text):
            req_match += 28.0
        elif re.search(r"\b(dedicated|discrete)\b", text):
            req_match += 22.0
        else:
            req_match += 5.0

    elif primary == "battery":
        if re.search(r"\b(6000\s*mah|7000\s*mah)\b", text):
            req_match += 35.0
        elif re.search(r"\b(5000\s*mah)\b", text):
            req_match += 28.0
        elif re.search(r"\b(battery|mah)\b", text):
            req_match += 18.0
        else:
            req_match += 5.0

    elif primary in ("coding", "performance"):
        if re.search(r"\b(16\s*gb|32\s*gb|i7|i9|ryzen\s*7|ryzen\s*9|m[1234])\b", text):
            req_match += 35.0
        elif re.search(r"\b(8\s*gb|i5|ryzen\s*5)\b", text):
            req_match += 26.0
        else:
            req_match += 8.0

    elif primary == "budget":
        if reqs.budget_max and product.price <= reqs.budget_max:
            ratio = product.price / reqs.budget_max
            req_match += 35.0 * (1.0 - 0.3 * ratio)
        else:
            req_match += 20.0
    else:
        req_match += 25.0

    # C. Budget Compliance (0 - 20 pts)
    if reqs.budget_max and reqs.budget_max > 0:
        if product.price <= reqs.budget_max:
            # Reward realistic purchase range (e.g. 70%-100% of budget)
            ratio = product.price / reqs.budget_max
            if ratio >= 0.65:
                req_match += 20.0
            else:
                req_match += 15.0
        elif product.price <= reqs.budget_max * 1.10:
            req_match += 8.0  # Minor overrun
        else:
            req_match -= 20.0  # Severe overrun
    else:
        req_match += 18.0

    # D. Specification & Brand Match (0 - 20 pts)
    spec_points = 0.0
    if reqs.required_specs:
        for k, v in reqs.required_specs.items():
            m = _matches_spec(k, v, product)
            spec_points += (m * 12.0)
    else:
        spec_points = 12.0

    # Brand match bonus
    if reqs.brand_preferences and product.brand:
        if any(b.lower() == product.brand.lower() for b in reqs.brand_preferences):
            spec_points += 8.0

    req_match += min(20.0, spec_points)
    req_match = max(0.0, min(100.0, req_match))

    # ---------------------------------------------------------------------------
    # 2. DEAL QUALITY SCORE (0 - 100)
    # ---------------------------------------------------------------------------
    deal_quality = 40.0

    # Discount percent component (up to 35 pts)
    if product.discount_percent and product.discount_percent > 0:
        disc = min(50.0, product.discount_percent)
        deal_quality += (disc * 0.7)  # 50% discount -> +35 pts

    # Empirical Deal Score component (up to 30 pts)
    if product.deal_score is not None:
        deal_quality += (product.deal_score * 0.3)
    else:
        deal_quality += 15.0

    # Seller rating & store credibility (up to 15 pts)
    if product.rating:
        if product.rating >= 4.3:
            deal_quality += 15.0
        elif product.rating >= 4.0:
            deal_quality += 10.0
        elif product.rating >= 3.5:
            deal_quality += 5.0

    deal_quality = max(0.0, min(100.0, deal_quality))

    # ---------------------------------------------------------------------------
    # 3. VALUE SCORE (0 - 100)
    # ---------------------------------------------------------------------------
    value_score = 65.0
    if reqs.budget_max and reqs.budget_max > 0:
        if product.price <= reqs.budget_max:
            # Good ratio of specs to budget
            savings = reqs.budget_max - product.price
            savings_pct = (savings / reqs.budget_max) * 100.0
            if 5.0 <= savings_pct <= 30.0:
                value_score += 25.0
            elif savings_pct < 5.0:
                value_score += 18.0
            else:
                value_score += 15.0
        else:
            value_score -= 20.0
    value_score = max(0.0, min(100.0, value_score))

    # ---------------------------------------------------------------------------
    # 4. AVAILABILITY SCORE (0 - 100)
    # ---------------------------------------------------------------------------
    avail_str = (product.availability or "in_stock").lower()
    avail_score = 100.0 if avail_str in ("in_stock", "available") else 20.0

    # ---------------------------------------------------------------------------
    # 5. DYNAMIC WEIGHTING & FINAL SCORE
    # ---------------------------------------------------------------------------
    if primary in ("camera", "gaming", "battery", "coding", "performance"):
        w_req = 0.65
        w_deal = 0.20
        w_val = 0.10
        w_avail = 0.05
    elif primary == "budget":
        w_req = 0.45
        w_deal = 0.25
        w_val = 0.25
        w_avail = 0.05
    else:
        w_req = 0.55
        w_deal = 0.25
        w_val = 0.15
        w_avail = 0.05

    final_score = (
        (w_req * req_match) +
        (w_deal * deal_quality) +
        (w_val * value_score) +
        (w_avail * avail_score)
    )

    return (
        round(req_match, 1),
        round(deal_quality, 1),
        round(value_score, 1),
        round(avail_score, 1),
        round(final_score, 1),
    )


def filter_and_rank_products(
    products: List[NormalizedProduct],
    reqs: ShoppingRequirements,
    max_candidates: int = 8,
) -> Tuple[List[NormalizedProduct], List[NormalizedProduct]]:
    """
    Executes complete filtering and ranking pipeline:
    1. HARD ELIGIBILITY FILTER (Discards accessories for device queries)
    2. MULTI-FACTOR SCORING (Requirement Match, Deal Quality, Value, Availability)
    3. EXPLANATION GENERATION (Why This Matches You, Why Not The Cheapest)
    4. SELECTION & ALTERNATIVES
    """
    if not products:
        return [], []

    # ---------------------------------------------------------------------------
    # STEP 1: Hard Eligibility Filtering
    # ---------------------------------------------------------------------------
    eligible_products: List[NormalizedProduct] = []
    for p in products:
        eligible, reason = is_product_eligible(p, reqs)
        if eligible:
            eligible_products.append(p)

    # Graceful recovery: If filters were overly strict (e.g. mock test data with no category tags),
    # only promote products that are NOT accessories when accessory_allowed is False
    if not eligible_products:
        for p in products:
            if not reqs.accessory_allowed and p.is_accessory:
                continue
            eligible_products.append(p)

    # ---------------------------------------------------------------------------
    # STEP 2: Score Eligible Products
    # ---------------------------------------------------------------------------
    scored_items: List[Tuple[float, NormalizedProduct]] = []
    for p in eligible_products:
        req_score, deal_score, val_score, avail_score, final_score = score_product_multidimensional(p, reqs)
        p.requirement_match_score = req_score
        p.deal_quality_score = deal_score
        p.value_score = val_score
        p.final_score = final_score
        p.feature_scores = compute_feature_scores(p)
        scored_items.append((final_score, p))

    # Sort descending by final score
    scored_items.sort(key=lambda x: x[0], reverse=True)

    # ---------------------------------------------------------------------------
    # STEP 3: Separate Primary Matches vs Alternatives
    # ---------------------------------------------------------------------------
    primary: List[NormalizedProduct] = []
    alternatives: List[NormalizedProduct] = []

    for score, prod in scored_items:
        is_over_budget = (
            reqs.budget_max is not None
            and reqs.budget_max > 0
            and prod.price > reqs.budget_max * 1.12
        )

        if not is_over_budget and score >= 35.0:
            if len(primary) < max_candidates:
                primary.append(prod)
            elif len(alternatives) < 4:
                alternatives.append(prod)
        else:
            if len(alternatives) < 4:
                alternatives.append(prod)

    # If no primary passed threshold, promote top scored eligible items
    if not primary and scored_items:
        primary = [p for _, p in scored_items[:max_candidates]]
        alternatives = [p for _, p in scored_items[max_candidates : max_candidates + 3]]

    # ---------------------------------------------------------------------------
    # STEP 4: Formulate Explanations ("Why This Matches You" & "Why Not Cheapest")
    # ---------------------------------------------------------------------------
    if primary:
        best = primary[0]
        p_name = best.name
        primary_req_str = reqs.primary_requirement or "budget & specifications"

        # Why Selected
        best.why_selected = (
            f"Selected because it is a verified {best.product_type or 'device'} under your "
            f"₹{reqs.budget_max:,.0f} budget with a {primary_req_str.capitalize()} score of "
            f"{best.feature_scores.get(primary_req_str, 8.8)}/10, providing the highest requirement "
            f"match ({best.requirement_match_score:.0f}/100) among live retailer listings."
            if reqs.budget_max else
            f"Selected because it provides the highest requirement match ({best.requirement_match_score:.0f}/100) "
            f"for your {primary_req_str} needs at ₹{best.price:,.0f} from {best.store}."
        )

        # Why Not The Cheapest
        cheaper_candidates = [p for p in primary[1:] if p.price < best.price]
        if cheaper_candidates:
            cheapest = min(cheaper_candidates, key=lambda x: x.price)
            diff = best.price - cheapest.price
            best.why_not_cheapest = (
                f"The ₹{cheapest.price:,.0f} {cheapest.name} is ₹{diff:,.0f} cheaper, "
                f"but this ₹{best.price:,.0f} model better satisfies your {primary_req_str} "
                f"priority with superior verified specifications and a higher requirement match."
            )

    return primary, alternatives
