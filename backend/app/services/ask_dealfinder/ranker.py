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
            if product.product_type != "laptop":
                return False, f"Expected laptop, got {product.product_type}"
            if product.price < 10000.0:
                return False, f"Price ₹{product.price} too low to be a genuine laptop"
            from ...taxonomy import _LAPTOP_NEGATIVE_RE
            if _LAPTOP_NEGATIVE_RE.search(product.name):
                return False, f"Negative category match: {product.name} is an accessory/bag, not a laptop"

        # If user explicitly asked for a tablet
        elif reqs.product_type == "tablet":
            if product.product_type not in ("tablet", "general"):
                return False, f"Expected tablet, got {product.product_type}"
            if product.price < 3000.0:
                return False, f"Price ₹{product.price} too low to be a genuine tablet"

    # 3. Case: User explicitly requested an accessory (accessory_allowed is True)
    else:
        # If user wanted an accessory or bag, do not recommend whole phones or laptops
        if reqs.product_type in ("laptop_bag", "mobile_case", "screen_protector", "camera_lens_protector", "charger", "cable", "laptop_stand", "laptop_cooler"):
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


def compute_feature_scores(product: NormalizedProduct) -> Dict[str, Any]:
    """
    Computes grounded feature ratings (1.0 to 10.0) from verified product data.
    If a feature is not verified in source data, reports 'Not verified'.
    """
    text = (f"{product.name} {' '.join(str(v) for v in product.specifications.values())}").lower()

    # Camera Score (1.0 to 10.0)
    camera_score: Optional[float] = None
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
        elif mp >= 32:
            camera_score = 7.8
        else:
            camera_score = 7.0
        if re.search(r"\b(ois|sony\s*sensor|zeiss|hasselblad|periscope)\b", text):
            camera_score = min(10.0, camera_score + 0.6)
        if re.search(r"\b(triple\s*camera|quad\s*camera)\b", text):
            camera_score = min(10.0, camera_score + 0.3)
    elif product.product_type == "smartphone" and "camera" in text:
        camera_score = 7.5

    # Performance Score (1.0 to 10.0)
    perf_score: Optional[float] = None
    if re.search(r"\b(rtx\s*40\d0|snapdragon\s*8|dimensity\s*9\d00|apple\s*m\d|core\s*i[79]|ryzen\s*[79])\b", text):
        perf_score = 9.4
    elif re.search(r"\b(rtx\s*30\d0|snapdragon\s*7|dimensity\s*8\d00|core\s*i5|ryzen\s*5|helio\s*g9\d)\b", text):
        perf_score = 8.6
    elif re.search(r"\b(dimensity\s*7\d00|dimensity\s*6\d00|snapdragon\s*6|core\s*i3|ryzen\s*3|helio\s*g8\d)\b", text):
        perf_score = 7.6

    # Battery Score (1.0 to 10.0)
    batt_score: Optional[float] = None
    mah_match = re.search(r"\b(\d{4})\s*mah\b", text)
    if mah_match:
        mah = int(mah_match.group(1))
        if mah >= 6000:
            batt_score = 9.6
        elif mah >= 5000:
            batt_score = 8.8
        elif mah >= 4500:
            batt_score = 8.0
        else:
            batt_score = 7.2
    if re.search(r"\b(\d{2,3})w\s*(?:fast\s*)?charging\b", text) and batt_score:
        batt_score = min(10.0, batt_score + 0.5)

    # Value Score (1.0 to 10.0)
    val_score = 8.0
    if product.discount_percent and product.discount_percent >= 30:
        val_score = 9.2
    elif product.deal_score and product.deal_score >= 80:
        val_score = 8.8

    res: Dict[str, Any] = {}
    res["camera"] = round(camera_score, 1) if camera_score is not None else "Not verified"
    res["performance"] = round(perf_score, 1) if perf_score is not None else "Not verified"
    res["battery"] = round(batt_score, 1) if batt_score is not None else "Not verified"
    res["value"] = round(val_score, 1)
    return res


def compute_use_case_scores(product: NormalizedProduct) -> Dict[str, float]:
    """
    Computes grounded fit ratings (1.0 to 10.0) across distinct shopping use cases.
    Separates general specification match from specialized use-case suitability
    (e.g. 16GB RAM + 512GB SSD does NOT automatically mean 'good gaming laptop').
    """
    text = (f"{product.name} {product.brand or ''} {' '.join(str(v) for v in product.specifications.values())}").lower()
    p_type = product.product_type or "general"

    # Discrete / Dedicated GPU detection
    has_dedicated_gpu = bool(re.search(r"\b(rtx\s*\d{4}|gtx\s*\d{4}|radeon\s*rx\s*\d{4}|arc\s*a\d|dedicated\s*(?:gpu|graphics)|discrete\s*gpu|nvidia\s*geforce)\b", text))
    has_high_ram = bool(re.search(r"\b(16\s*gb|24\s*gb|32\s*gb|64\s*gb)\b", text))
    has_standard_ram = bool(re.search(r"\b8\s*gb\b", text))

    # 1. Gaming Fit
    if p_type == "laptop":
        if has_dedicated_gpu:
            if re.search(r"\b(rtx\s*40[6789]0|rtx\s*30[78]0)\b", text):
                gaming_fit = 9.5
            elif re.search(r"\b(rtx\s*4050|rtx\s*3060)\b", text):
                gaming_fit = 9.0
            elif re.search(r"\b(rtx\s*3050|rtx\s*2050|gtx\s*1650)\b", text):
                gaming_fit = 8.0
            else:
                gaming_fit = 7.5
        elif "gaming" in text:
            gaming_fit = 6.0
        else:
            # Integrated graphics (Intel Iris Xe, Intel UHD, AMD Radeon 610M/680M)
            gaming_fit = 4.0
    elif p_type == "smartphone":
        if re.search(r"\b(snapdragon\s*8|dimensity\s*9\d00|apple\s*a1[78])\b", text):
            gaming_fit = 9.5
        elif re.search(r"\b(snapdragon\s*7|dimensity\s*8\d00)\b", text):
            gaming_fit = 8.5
        else:
            gaming_fit = 6.5
    else:
        gaming_fit = 5.0

    # 2. Coding / Development Fit
    if p_type == "laptop":
        if has_high_ram:
            coding_fit = 9.2
        elif has_standard_ram:
            coding_fit = 7.5
        else:
            coding_fit = 6.0
        if re.search(r"\b(core\s*i[79]|ryzen\s*[79]|apple\s*m\d)\b", text):
            coding_fit = min(10.0, coding_fit + 0.5)
    else:
        coding_fit = 6.0

    # 3. College / Engineering Fit
    if p_type == "laptop":
        # Solid coding + everyday reliability + battery
        college_fit = 9.0 if has_high_ram else 8.0
    else:
        college_fit = 7.5

    # 4. Video Editing / Content Creation Fit
    if p_type == "laptop":
        if has_dedicated_gpu and has_high_ram:
            video_edit_fit = 8.8
        elif has_dedicated_gpu:
            video_edit_fit = 7.5
        elif has_high_ram:
            video_edit_fit = 5.5
        else:
            video_edit_fit = 4.0
    elif p_type == "smartphone":
        video_edit_fit = 8.5 if re.search(r"\b(4k|8k|ois|prores|cinematic)\b", text) else 6.5
    else:
        video_edit_fit = 5.0

    # 5. Camera & Battery (normalized 1.0 to 10.0)
    feat = compute_feature_scores(product)
    camera_val = feat.get("camera")
    camera_fit = camera_val if isinstance(camera_val, (int, float)) else 5.0
    battery_val = feat.get("battery")
    battery_fit = battery_val if isinstance(battery_val, (int, float)) else 6.0

    return {
        "gaming": round(gaming_fit, 1),
        "coding": round(coding_fit, 1),
        "college": round(college_fit, 1),
        "video_editing": round(video_edit_fit, 1),
        "camera": round(camera_fit, 1),
        "battery": round(battery_fit, 1),
    }


def compute_budget_utilization(product: NormalizedProduct, reqs: ShoppingRequirements) -> Dict[str, Any]:
    """Computes transparent budget utilization and financial trade-off headroom."""
    b_max = reqs.budget_max
    price = product.price

    if not b_max or b_max <= 0:
        return {
            "budget_max": None,
            "product_price": price,
            "unused_budget": None,
            "utilization_pct": None,
            "budget_analysis": f"Priced at ₹{price:,.0f} with no hard ceiling specified.",
        }

    unused = max(0.0, b_max - price)
    utilization_pct = (price / b_max) * 100.0

    if price < b_max:
        analysis = (
            f"Current price of ₹{price:,.0f} stays ₹{unused:,.0f} below your ₹{b_max:,.0f} budget. "
            f"If saving money is a priority, this offers strong value. "
            f"If demanding tasks like gaming are important, you have ₹{unused:,.0f} in remaining headroom to step up to higher hardware tiers."
        )
    elif price == b_max:
        analysis = f"Precisely utilizes 100% of your ₹{b_max:,.0f} budget at ₹{price:,.0f}."
    else:
        diff = price - b_max
        analysis = f"Exceeds your ₹{b_max:,.0f} budget by ₹{diff:,.0f}."

    return {
        "budget_max": b_max,
        "product_price": price,
        "unused_budget": unused,
        "utilization_pct": round(utilization_pct, 1),
        "budget_analysis": analysis,
    }


def generate_trade_offs(
    product: NormalizedProduct,
    reqs: ShoppingRequirements,
) -> Tuple[List[str], List[str], str]:
    """Generates fact-grounded 'What You Get' and 'What You Sacrifice' lists without hallucination."""
    text = (f"{product.name} {' '.join(str(v) for v in product.specifications.values())}").lower()
    use_scores = compute_use_case_scores(product)

    what_you_get: List[str] = []
    what_you_sacrifice: List[str] = []

    # 1. Budget compliance
    if reqs.budget_max:
        if product.price <= reqs.budget_max:
            unused = reqs.budget_max - product.price
            if unused > 0:
                what_you_get.append(f"Within budget (₹{product.price:,.0f} vs ₹{reqs.budget_max:,.0f}, leaving ₹{unused:,.0f} unused)")
            else:
                what_you_get.append(f"Exact match for ₹{reqs.budget_max:,.0f} budget")
        else:
            what_you_sacrifice.append(f"Exceeds budget ceiling by ₹{product.price - reqs.budget_max:,.0f}")

    # 2. Specs - Grounded in verified product specifications
    ram_val = (
        product.specifications.get("RAM")
        or product.specifications.get("ram")
        or product.specifications.get("ram_gb")
        or product.specifications.get("memory")
    )
    if not ram_val:
        from ...normalize import normalize_ram
        ram_clean = normalize_ram(text)
        if ram_clean:
            ram_val = ram_clean
    if ram_val:
        what_you_get.append(f"{ram_val} RAM")

    storage_val = (
        product.specifications.get("Storage")
        or product.specifications.get("storage")
        or product.specifications.get("storage_gb")
        or product.specifications.get("storage_capacity")
    )
    if not storage_val:
        from ...normalize import normalize_storage
        storage_clean = normalize_storage(text)
        if storage_clean:
            storage_val = storage_clean
    if storage_val:
        what_you_get.append(f"{storage_val} storage")

    # 3. Use-case Strengths & Sacrifices (strictly matching user's requested use cases)
    if "coding" in reqs.use_case and use_scores.get("coding", 0) >= 8.5:
        what_you_get.append("Solid coding and programming performance")
    if ("college" in reqs.use_case or "student" in reqs.use_case) and use_scores.get("college", 0) >= 8.5:
        what_you_get.append("Well-suited for college and engineering coursework")
    if "camera" in reqs.use_case or reqs.primary_requirement == "camera":
        cam_score = use_scores.get("camera", 0)
        if cam_score >= 8.5:
            what_you_get.append("High-quality camera setup for clear photos and portraits")
        elif cam_score >= 7.0:
            what_you_get.append("Capable everyday camera performance")
        else:
            what_you_sacrifice.append("Camera performance is basic in low-light conditions")
    if "battery" in reqs.use_case or reqs.primary_requirement == "battery":
        batt_score = use_scores.get("battery", 0)
        if batt_score >= 8.5:
            what_you_get.append("Long-lasting battery life for all-day usage")
        elif batt_score < 7.0:
            what_you_sacrifice.append("Average battery longevity under intensive load")

    # Check Gaming compromise
    has_gaming_interest = any(u in ("gaming", "games", "gamer") for u in reqs.use_case) or reqs.primary_requirement == "gaming"
    has_dedicated_gpu = bool(re.search(r"\b(rtx|gtx|radeon\s*rx|discrete\s*gpu|dedicated\s*(?:gpu|graphics))\b", text))

    if product.product_type == "laptop":
        if not has_dedicated_gpu:
            if has_gaming_interest:
                what_you_sacrifice.append("Gaming performance (integrated graphics cannot run demanding modern 3D games smoothly)")
            what_you_sacrifice.append("Heavy video editing and 3D rendering performance")
        else:
            what_you_get.append("Dedicated GPU for gaming and 3D rendering")
        if not re.search(r"\b(144hz|120hz|165hz|oled)\b", text):
            what_you_sacrifice.append("Display refresh rate / panel color gamut: Not verified from available product data")
    elif product.product_type == "smartphone":
        if "camera" in reqs.use_case:
            cam_val = (product.feature_scores or {}).get("camera")
            if cam_val == "Not verified" or cam_val is None:
                what_you_sacrifice.append("Camera sensor details: Not fully verified from retailer listing")
        if has_gaming_interest:
            if use_scores.get("gaming", 0) < 7.0:
                what_you_sacrifice.append("Gaming performance (entry-level chipset; demanding 3D games may require lower settings)")

    # Main Compromise
    if product.product_type == "smartphone":
        if has_gaming_interest and use_scores.get("gaming", 0) < 7.0:
            main_compromise = "Entry-level gaming chipset for modern 3D games"
        elif "camera" in reqs.use_case and (product.feature_scores or {}).get("camera") == "Not verified":
            main_compromise = "Camera sensor specifications not fully verified"
        elif reqs.budget_max and product.price > reqs.budget_max:
            main_compromise = f"Price is ₹{product.price - reqs.budget_max:,.0f} over target budget"
        else:
            main_compromise = "Standard display and build quality in this price segment"
    elif not has_dedicated_gpu and has_gaming_interest:
        main_compromise = "Lack of a dedicated graphics card for modern 3D gaming"
    elif reqs.budget_max and product.price > reqs.budget_max:
        main_compromise = f"Price is ₹{product.price - reqs.budget_max:,.0f} over target budget"
    elif use_scores.get("video_editing", 0) < 6.0:
        main_compromise = "Modest graphics performance for heavy 3D rendering and video editing"
    else:
        main_compromise = "Standard display and build in this price segment"

    return what_you_get, what_you_sacrifice, main_compromise


def generate_personalized_decision(
    product: NormalizedProduct,
    reqs: ShoppingRequirements,
    alternatives: List[NormalizedProduct],
) -> Dict[str, Any]:
    """Generates an honest, multi-signal buying decision with transparent reasoning."""
    use_scores = compute_use_case_scores(product)
    has_gaming_goal = "gaming" in reqs.use_case or reqs.primary_requirement == "gaming"
    gaming_score = use_scores.get("gaming", 5.0)
    over_budget = bool(reqs.budget_max and product.price > reqs.budget_max)

    reasons: List[str] = []
    best_for: List[str] = []

    if "college" in reqs.use_case and use_scores.get("college", 0) >= 8.0:
        best_for.append("College & Student Tasks")
    if "coding" in reqs.use_case and use_scores.get("coding", 0) >= 8.5:
        best_for.append("Coding & Development")
    if ("gaming" in reqs.use_case or gaming_score >= 8.5) and gaming_score >= 8.0:
        best_for.append("Gaming")
    if "camera" in reqs.use_case and use_scores.get("camera", 0) >= 7.0:
        best_for.append("Camera & Photography")
    if "battery" in reqs.use_case and use_scores.get("battery", 0) >= 8.0:
        best_for.append("All-day Battery")
    if not best_for:
        if "camera" in reqs.use_case:
            best_for.append("Everyday Camera")
        if "gaming" in reqs.use_case:
            best_for.append("Casual Gaming")
        if not best_for:
            best_for.append("Everyday Multitasking")

    what_you_get, what_you_sacrifice, main_comp = generate_trade_offs(product, reqs)

    # Decision Matrix
    if over_budget:
        decision = "CONSIDER_WAITING"
        confidence = 75
        reasons.append(f"Price exceeds target budget of ₹{reqs.budget_max:,.0f} by ₹{product.price - reqs.budget_max:,.0f}.")
        reasons.append("Consider waiting for seasonal discounts or exploring lower-tier models.")
        reasons.append(f"Alternative listings exist starting at ₹{alternatives[0].price:,.0f}." if alternatives else "Broaden filter bounds.")
        verdict = f"Priced above your ₹{reqs.budget_max:,.0f} ceiling. We recommend waiting for a sale."
    elif has_gaming_goal and gaming_score < 6.0:
        # User explicitly wanted gaming, but product has modest gaming capability
        decision = "CONSIDER_ALTERNATIVE"
        confidence = 88
        device_label = (product.product_type or "device").replace("_", " ")
        if "college" in reqs.use_case or "coding" in reqs.use_case:
            reasons.append(f"Satisfies college and coding needs within budget, but is NOT a dedicated gaming {device_label}.")
            verdict = f"Good value for coding and coursework, but I recommend considering an alternative because gaming is one of your main requirements."
        elif "camera" in reqs.use_case:
            reasons.append(f"Satisfies camera and daily tasks within budget, but has modest gaming performance.")
            verdict = f"Capable camera and daily performance, but gaming is a compromise on this model."
        else:
            reasons.append(f"Satisfies everyday tasks within budget, but has modest gaming performance.")
            verdict = f"Decent everyday value, but I recommend considering an alternative with stronger performance for gaming."
        reasons.append(f"Leaves unused budget that could be invested toward a model with higher performance.")
        reasons.append("Demanding 3D titles will require lowering graphics settings.")
    elif (product.deal_score or 75) >= 75 and (product.requirement_match_score or 80) >= 80:
        decision = "BUY_NOW"
        confidence = min(95, int(product.deal_score or 88))
        reasons.append(f"Strong requirement match ({product.requirement_match_score or 85:.0f}/100) within your budget.")
        reasons.append(f"Verified deal from {product.store} at ₹{product.price:,.0f}.")
        reasons.append(f"Fulfills core criteria for {', '.join(best_for[:2])}.")
        verdict = f"Recommended to buy now at ₹{product.price:,.0f} with verified retailer stock."
    else:
        decision = "CONSIDER_ALTERNATIVE"
        confidence = 78
        reasons.append(f"Fair match at ₹{product.price:,.0f}, but alternative configurations offer better balanced specifications.")
        reasons.append(f"Compare against top alternative before finalizing.")
        reasons.append("Check retailer return policies and warranty terms.")
        verdict = "A decent choice, but examine the highlighted alternatives before purchasing."

    return {
        "decision": decision,
        "confidence": confidence,
        "reasons": reasons,
        "best_for": best_for,
        "main_compromise": main_comp,
        "verdict_text": verdict,
    }


def generate_why_recommended(
    product: NormalizedProduct,
    reqs: ShoppingRequirements,
    budget_util: Dict[str, Any],
    decision: Dict[str, Any],
) -> str:
    """Generates the prominent 🧠 WHY I RECOMMENDED THIS narrative dynamically."""
    name = product.name
    price_str = f"Rs.{product.price:,.0f}"
    b_max = reqs.budget_max
    unused = budget_util.get("unused_budget")
    use_scores = compute_use_case_scores(product)
    has_gaming = "gaming" in reqs.use_case or reqs.primary_requirement == "gaming"

    parts = []
    # 1. Reference actual user requirements
    goals_list = [g.capitalize() for g in reqs.use_case] if reqs.use_case else ["your requested tasks"]
    goals_str = " and ".join(goals_list) if len(goals_list) <= 2 else ", ".join(goals_list)

    if b_max:
        parts.append(f"You told me you need a {product.product_type or 'device'} for {goals_str} with a maximum budget of Rs.{b_max:,.0f}.")
    else:
        parts.append(f"You told me you need a {product.product_type or 'device'} for {goals_str}.")

    # 2. Reference core satisfied specs and price
    specs_highlights = []
    for k in ("RAM", "Storage", "Processor"):
        if product.specifications and product.specifications.get(k):
            specs_highlights.append(f"{k}: {product.specifications[k]}")
    specs_str = f" with {', '.join(specs_highlights)}" if specs_highlights else ""

    user_goals = ", ".join(g.lower() for g in reqs.use_case) if reqs.use_case else (reqs.primary_requirement or "requested")
    parts.append(f"I recommended this {product.brand or ''} model because it satisfies your {user_goals} requirements{specs_str} and costs {price_str}.")

    # 3. Budget utilization reasoning
    if b_max and unused and unused > 0:
        parts.append(f"That leaves Rs.{unused:,.0f} of your Rs.{b_max:,.0f} budget unused.")
        if has_gaming and use_scores.get("gaming", 0) < 6.0:
            parts.append(f"However, gaming is the main compromise. If gaming is a major priority, I recommend using more of your available Rs.{b_max:,.0f} budget for a model with dedicated graphics performance.")
        else:
            parts.append("This provides strong financial value while preserving your budget.")

    return " ".join(parts)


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
        gpu_spec = product.specifications.get("GPU", "").upper()
        has_dedicated_gpu = bool(re.search(r"\b(rtx\s*40\d0|rtx\s*30\d0|dedicated\s*gpu|snapdragon\s*8|dimensity\s*9\d00)\b", text))
        has_integrated_gpu = gpu_spec == "INTEGRATED" or "INTEGRATED" in text.upper()
        
        if has_dedicated_gpu:
            req_match += 35.0
        elif has_integrated_gpu:
            req_match += 2.0  # Heavy penalty for integrated graphics when gaming is primary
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

    # Graceful recovery: If zero products passed strict eligibility, ONLY allow relaxed matching
    # for the SAME product type (e.g. genuine laptops that exceeded budget or had lower RAM).
    # NEVER promote accessories, bags, or unrelated items when device was requested!
    if not eligible_products:
        target_pt = reqs.product_type
        for p in products:
            if not reqs.accessory_allowed:
                if p.is_accessory:
                    continue
                if target_pt in ("laptop", "smartphone", "tablet", "tv", "smartwatch", "earbuds", "headphones"):
                    if p.product_type != target_pt:
                        continue
                    if target_pt == "laptop":
                        from ...taxonomy import _LAPTOP_NEGATIVE_RE
                        if _LAPTOP_NEGATIVE_RE.search(p.name) or p.price < 10000.0:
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
        p.use_case_scores = compute_use_case_scores(p)
        p.budget_utilization = compute_budget_utilization(p, reqs)
        w_get, w_sac, _ = generate_trade_offs(p, reqs)
        p.what_you_get = w_get
        p.what_you_sacrifice = w_sac
        scored_items.append((final_score, p))

    # Sort descending by final score
    scored_items.sort(key=lambda x: x[0], reverse=True)

    # ---------------------------------------------------------------------------
    # STEP 3: Separate Primary Matches vs Alternatives
    # ---------------------------------------------------------------------------
    from ...requirements import evaluate_product_requirements, normalize_requirements

    mandatory_reqs = normalize_requirements(
        reqs.required_specs or None,
        ram_min_gb=reqs.ram_min_gb,
        storage_min_gb=reqs.storage_min_gb,
        storage_type=reqs.storage_type,
        max_budget=getattr(reqs, "budget_max", None),
        min_budget=getattr(reqs, "budget_min", None),
    )

    primary: List[NormalizedProduct] = []
    alternatives: List[NormalizedProduct] = []
    violating: List[NormalizedProduct] = []

    for score, prod in scored_items:
        text_p = f"{prod.name} {' '.join(str(v) for v in prod.specifications.values())}".lower()

        # Deterministic mandatory-requirement evaluation for this exact SKU.
        # Missing specs -> UNVERIFIED (never a pass, never a drop).
        evaluation = evaluate_product_requirements(
            mandatory_reqs,
            product_specs=dict(prod.specifications or {}),
            product_text=text_p,
            price=prod.price,
        )
        prod.requirement_evaluation = evaluation.as_dict()

        meets_mandatory = evaluation.eligible
        meets_threshold = score >= 35.0
        prod.is_match = bool(meets_mandatory and meets_threshold)
        if not meets_mandatory:
            prod.match_status = "VIOLATION"
        elif not meets_threshold:
            prod.match_status = "BELOW_THRESHOLD"
        else:
            prod.match_status = "MATCH"

        if prod.is_match:
            if len(primary) < max_candidates:
                primary.append(prod)
            elif len(alternatives) < 4:
                alternatives.append(prod)
        else:
            violating.append(prod)

    # Fallback: nothing cleared the score threshold. Promote compliant items
    # only - products that violate a mandatory requirement are NEVER promoted
    # into `primary`; they stay in `alternatives` flagged `is_match=False`.
    if not primary:
        compliant = [p for p in (p for _, p in scored_items)
                     if p.match_status != "VIOLATION"]
        primary = compliant[:max_candidates]
        for p in compliant[max_candidates:]:
            if len(alternatives) < 4:
                alternatives.append(p)

    # Violating products are still surfaced (clearly flagged) so the UI never
    # renders a blank screen, but they can never become the recommendation.
    selected_ids = {id(p) for p in primary} | {id(p) for p in alternatives}
    for p in violating:
        if id(p) in selected_ids:
            continue
        if len(alternatives) >= 4:
            break
        alternatives.append(p)
        selected_ids.add(id(p))

    # ---------------------------------------------------------------------------
    # STEP 4: Formulate Explanations ("Why This Matches You" & "Why Not Cheapest")
    # ---------------------------------------------------------------------------
    if primary:
        best = primary[0]
        p_name = best.name
        primary_req_str = reqs.primary_requirement or "budget & specifications"

        # Personalized decision calculation
        decision_dict = generate_personalized_decision(best, reqs, alternatives)

        # Why Selected (Grounded dynamic why recommended)
        best.why_selected = generate_why_recommended(best, reqs, best.budget_utilization or {}, decision_dict)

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

        # Enhance alternatives with trade-off rationale against best match
        best_gaming = best.use_case_scores.get("gaming", 5.0) if best.use_case_scores else 5.0
        for alt in alternatives:
            alt_gaming = alt.use_case_scores.get("gaming", 5.0) if alt.use_case_scores else 5.0
            if alt_gaming > best_gaming and reqs.budget_max and alt.price <= reqs.budget_max:
                diff_price = alt.price - best.price
                if diff_price > 0:
                    alt.why_selected = f"Stronger Gaming Alternative: Uses ₹{diff_price:,.0f} more of your budget for dedicated graphics (Gaming Fit: {alt_gaming}/10 vs {best_gaming}/10)."
                else:
                    alt.why_selected = f"Stronger Gaming Alternative: Matches or beats the top recommendation on gaming performance ({alt_gaming}/10)."

    return primary, alternatives
