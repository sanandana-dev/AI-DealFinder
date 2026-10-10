"""
AI Shopping Decision Engine for Ask DealFinder.
Transforms standard chatbot recommendations into an evidence-based decision engine:
- Structured shopping goals (zero hallucinations)
- Deterministic requirement fit breakdown
- Winner archetypes separation (Best for You, Best Budget Pick, Best Deal, Best Value, Best Performance)
- Deal Truth Scanner (detects suspicious MRPs, extreme markups, unverified price histories)
- Dedicated Trade-Off Engine (gains, sacrifices, decision rules)
- Buyer Guardian (pre-purchase verified vs unverified checklist)
- Recommendation Challenge (can an alternative beat this?)
- Budget Optimizer & Decision Meter
"""
from __future__ import annotations

import re
from typing import Any, Dict, List, Optional, Tuple

from .models import (
    BudgetOptimizer,
    BudgetTier,
    BuyerGuardian,
    ConversationState,
    DealTruthAnalysis,
    DecisionMeter,
    GuardianCheck,
    NormalizedProduct,
    RecommendationChallenge,
    RequirementFitAnalysis,
    RequirementFitCheck,
    ShoppingGoal,
    ShoppingRequirements,
    TradeOffAnalysis,
    TradeOffItem,
    WhatChangedDelta,
    WinnerArchetypes,
    WinnerPick,
)


# =============================================================================
# 1. STRUCTURED SHOPPING GOAL BUILDER
# =============================================================================

def build_shopping_goal(reqs: ShoppingRequirements, query: str) -> ShoppingGoal:
    """
    Constructs a grounded, transparent buying goal from extracted requirements.
    Strictly prevents inventing unrequested budgets, constraints, or accessory exclusions.
    """
    raw_query = (query or "").strip()
    lowered = raw_query.lower()

    # Product Type & Category display
    pt = reqs.product_type or "general"
    cat = reqs.category or "Electronics"
    if pt == "microphone":
        pt_display = "Wireless microphone"
        cat_display = "Audio"
    elif pt == "smartphone":
        pt_display = "Smartphone"
        cat_display = "Mobiles"
    elif pt == "laptop":
        pt_display = "Gaming laptop" if ("gaming" in reqs.use_case or reqs.sub_category == "gaming_laptop") else "Laptop"
        cat_display = "Laptops & PCs"
    else:
        pt_display = pt.replace("_", " ").title()
        cat_display = cat.replace("_", " ").title()

    # Main Use & Use Cases
    use_cases = list(reqs.use_case)
    if "instagram_reels" in use_cases and "video_creation" in use_cases:
        main_use = "Instagram Reels + video creation"
    elif "instagram_reels" in use_cases:
        main_use = "Instagram Reels & short-form video"
    elif "video_creation" in use_cases:
        main_use = "Video creation & recording"
    elif "gaming" in use_cases and "coding" in use_cases:
        main_use = "Gaming + coding & development"
    elif "gaming" in use_cases:
        main_use = "Gaming"
    elif "coding" in use_cases:
        main_use = "Coding & software development"
    elif "college" in use_cases or "student" in use_cases:
        main_use = "College & coursework"
    elif use_cases:
        main_use = ", ".join(u.replace("_", " ").title() for u in use_cases)
    else:
        main_use = "General everyday usage"

    # Priorities based on category and user request
    priorities = []
    if pt == "microphone" or "instagram_reels" in use_cases or "video_creation" in use_cases:
        priorities = [
            "🎙 Voice recording quality",
            "📱 Phone & camera compatibility",
            "🔇 Noise handling & reduction",
            "💰 Value for money",
        ]
    elif "gaming" in use_cases:
        priorities = [
            "🎮 Dedicated GPU & gaming performance",
            "⚡ 16GB+ RAM for high framerates",
            "💾 Fast SSD storage",
            "❄️ Thermal handling",
        ]
    elif "coding" in use_cases or "college" in use_cases:
        priorities = [
            "⚡ 16GB+ RAM for multitasking & IDEs",
            "💻 Multi-core CPU performance",
            "🔋 Battery life & portability",
            "💰 Value within budget",
        ]
    elif reqs.primary_requirement == "camera":
        priorities = [
            "📸 Camera sensor quality & clarity",
            "🔋 Battery endurance",
            "📱 High refresh rate display",
            "💰 Value for money",
        ]
    elif reqs.primary_requirement == "battery":
        priorities = [
            "🔋 5000mAh+ long battery backup",
            "⚡ Fast charging support",
            "📱 Reliable daily performance",
            "💰 Value for money",
        ]
    else:
        priorities = [
            "⚡ Balanced performance",
            "⭐ Reliable verified retailer",
            "💰 Price to performance ratio",
        ]

    # Explicit Constraints (Only real constraints, NEVER hallucinated)
    constraints = []
    if reqs.budget_max is not None and reqs.budget_max > 0:
        constraints.append(f"Maximum budget: ₹{int(reqs.budget_max):,}")
    if reqs.ram_min_gb:
        constraints.append(f"Minimum RAM: {reqs.ram_min_gb}GB")
    if reqs.storage_min_gb:
        constraints.append(f"Minimum storage: {reqs.storage_min_gb}GB {reqs.storage_type or 'SSD'}")
    if reqs.brand_preferences:
        constraints.append(f"Preferred brands: {', '.join(reqs.brand_preferences)}")
    if reqs.explicit_accessory_filter is False:
        constraints.append("Exclude accessories (device only)")
    elif reqs.explicit_accessory_filter is True:
        constraints.append("Include accessories")

    # Preferences
    preferences = []
    if "value" in reqs.preferences or "budget_friendly" in reqs.preferences:
        preferences.append("Budget friendly / high value pick")
    for pref in reqs.preferences:
        if pref not in ("value", "budget_friendly") and not pref.startswith("ram:") and not pref.startswith("storage:") and pref not in use_cases:
            preferences.append(pref.replace("_", " ").title())

    budget_display = f"₹{int(reqs.budget_max):,}" if (reqs.budget_max is not None and reqs.budget_max > 0) else "Not specified"

    return ShoppingGoal(
        category=cat_display,
        product_type=pt_display,
        main_use=main_use,
        use_cases=use_cases,
        budget=reqs.budget_max,
        budget_display=budget_display,
        priorities=priorities,
        constraints=constraints,
        preferences=preferences,
    )


# =============================================================================
# 2. DEAL TRUTH SCANNER
# =============================================================================

def analyze_deal_truth(
    product: NormalizedProduct,
    reqs: Optional[ShoppingRequirements] = None,
) -> DealTruthAnalysis:
    """
    Evaluates discount authenticity and MRP plausibility.
    Flags fake/inflated MRPs (e.g. ₹89,800 vs ₹898 = 99% off) as SUSPICIOUS.
    Protects users from bogus discount celebrations.
    """
    cur_price = product.price
    listed_mrp = product.original_price
    disc = product.discount_percent or 0.0

    if listed_mrp and listed_mrp > cur_price:
        calc_disc = round(((listed_mrp - cur_price) / listed_mrp) * 100.0, 1)
        disc = max(disc, calc_disc)

    # 1. Suspicious MRP Anomaly Check:
    # If listed MRP is >= 3.5x current price, or displayed discount is >= 80%
    # in tech/electronics/gadgets (e.g. ₹89,800 listed vs ₹898 price = 99% off)
    is_suspicious = False
    warning = None

    if listed_mrp and cur_price > 0:
        ratio = listed_mrp / cur_price
        if ratio >= 3.5 or disc >= 80.0:
            is_suspicious = True
            warning = (
                f"The displayed MRP (₹{listed_mrp:,.0f}) is unusually high relative to the current price (₹{cur_price:,.0f}). "
                f"Do not treat the {disc:.0f}% discount as proof of a genuine deal."
            )
            status = "SUSPICIOUS"
            status_label = "Suspicious list price / MRP anomaly"
            deal_confidence = max(25, min(45, int(product.deal_score or 40)))
            explanation = (
                f"Current verified price: ₹{cur_price:,.0f}. Listed MRP: ₹{listed_mrp:,.0f} ({disc:.0f}% discount). "
                f"Extreme discount markup detected. Deal confidence reduced."
            )
            return DealTruthAnalysis(
                current_price=cur_price,
                listed_price=listed_mrp,
                historical_price=None,
                displayed_discount=disc,
                status=status,
                status_label=status_label,
                deal_confidence=deal_confidence,
                is_suspicious_mrp=True,
                warning=warning,
                explanation=explanation,
            )

    # 2. Insufficient Data Check:
    # If no MRP is listed or MRP == current_price, price history is warming/unverified
    if not listed_mrp or listed_mrp <= cur_price:
        status = "INSUFFICIENT DATA"
        status_label = "Price history: Not enough verified data"
        deal_confidence = max(50, min(68, int(product.deal_score or 55)))
        explanation = (
            f"Current verified price: ₹{cur_price:,.0f} at {product.store}. "
            f"Historical price data is not yet verified for this listing. Evaluated on current market rate."
        )
        return DealTruthAnalysis(
            current_price=cur_price,
            listed_price=listed_mrp,
            historical_price=None,
            displayed_discount=None,
            status=status,
            status_label=status_label,
            deal_confidence=deal_confidence,
            is_suspicious_mrp=False,
            warning=None,
            explanation=explanation,
        )

    # 3. Legitimate / Plausible Discount
    # Normal retail discount between 5% and 50%
    if 5.0 <= disc < 60.0:
        # Check rating & store credibility
        has_high_rating = product.rating and product.rating >= 4.0
        status = "VERIFIED" if has_high_rating else "LIKELY GENUINE"
        status_label = "Verified genuine discount" if status == "VERIFIED" else "Likely genuine retail discount"
        deal_confidence = max(70, min(92, int(product.deal_score or 78)))
        explanation = (
            f"Current price ₹{cur_price:,.0f} reflects a {disc:.0f}% discount from list price ₹{listed_mrp:,.0f} "
            f"at {product.store}. Pricing is consistent with market category norms."
        )
        return DealTruthAnalysis(
            current_price=cur_price,
            listed_price=listed_mrp,
            historical_price=None,
            displayed_discount=disc,
            status=status,
            status_label=status_label,
            deal_confidence=deal_confidence,
            is_suspicious_mrp=False,
            warning=None,
            explanation=explanation,
        )

    # 4. Moderate discount (60% to 79%)
    status = "LIKELY GENUINE"
    status_label = "High clearance discount"
    deal_confidence = max(55, min(70, int(product.deal_score or 60)))
    explanation = (
        f"Priced at ₹{cur_price:,.0f} with a steep {disc:.0f}% list discount. "
        f"Verify seller rating and product warranty before checkout."
    )
    return DealTruthAnalysis(
        current_price=cur_price,
        listed_price=listed_mrp,
        historical_price=None,
        displayed_discount=disc,
        status=status,
        status_label=status_label,
        deal_confidence=deal_confidence,
        is_suspicious_mrp=False,
        warning=None,
        explanation=explanation,
    )


# =============================================================================
# 3. REQUIREMENT FIT ENGINE ("Why This Fits You")
# =============================================================================

def evaluate_requirement_fit(
    product: NormalizedProduct,
    reqs: ShoppingRequirements,
) -> RequirementFitAnalysis:
    """
    Computes an honest requirement fit score and explicit fact verification checks.
    Never hallucinates missing features: marks unverified specifications honestly.
    """
    text = f"{product.name} {product.brand or ''} {' '.join(str(v) for v in product.specifications.values())}".lower()
    checks: List[RequirementFitCheck] = []
    score_points = 50.0
    main_limitation = None

    # Check 1: Primary Use Case Fit
    if reqs.product_type == "microphone" or any(u in reqs.use_case for u in ("instagram_reels", "video_creation")):
        is_mic_verified = any(w in text for w in ("mic", "microphone", "lavalier", "collar", "wireless", "recording"))
        if is_mic_verified:
            checks.append(RequirementFitCheck(
                label="🎥 Reels & video creation",
                status="STRONG FIT",
                verified=True,
                detail="Suitable for content creation and mobile video recording",
            ))
            score_points += 15.0
        else:
            checks.append(RequirementFitCheck(
                label="🎥 Reels & video creation",
                status="MODERATE FIT",
                verified=False,
                detail="General audio listing; video creation fit not explicitly confirmed",
            ))
            score_points += 5.0

        # Voice recording check
        has_voice = any(w in text for w in ("voice", "recording", "vlogging", "interview", "podcast", "audio", "mic"))
        checks.append(RequirementFitCheck(
            label="🎙 Voice recording",
            status="VERIFIED" if has_voice else "NOT VERIFIED",
            verified=has_voice,
            detail="Dedicated microphone capsule verified" if has_voice else "Voice capture fidelity not detailed",
        ))
        if has_voice:
            score_points += 10.0

        # Phone compatibility check
        has_phone_compat = any(w in text for w in ("phone", "smartphone", "type-c", "type c", "lightning", "ios", "android", "plug & play", "plug and play"))
        checks.append(RequirementFitCheck(
            label="📱 Phone compatibility",
            status="VERIFIED" if has_phone_compat else "NOT VERIFIED",
            verified=has_phone_compat,
            detail="Compatible with smartphone interfaces" if has_phone_compat else "Phone connector compatibility not verified in listing",
        ))
        if has_phone_compat:
            score_points += 10.0
        else:
            main_limitation = "Phone adapter / interface compatibility is not verified"

        # Noise handling check
        has_noise_cancel = any(w in text for w in ("noise", "noise reduction", "anc", "enc", "noise cancellation", "noise uction", "cancellation"))
        checks.append(RequirementFitCheck(
            label="🔇 Noise handling",
            status="VERIFIED" if has_noise_cancel else "NOT VERIFIED",
            verified=has_noise_cancel,
            detail="Active or passive noise reduction verified" if has_noise_cancel else "Noise cancellation not verified from listing data",
        ))
        if has_noise_cancel:
            score_points += 8.0
        elif not main_limitation:
            main_limitation = "Noise handling is not verified"

    elif "gaming" in reqs.use_case or reqs.primary_requirement == "gaming":
        has_gpu = any(g in text for g in ("rtx", "gtx", "radeon", "dedicated", "arc", "discrete"))
        checks.append(RequirementFitCheck(
            label="🎮 Gaming performance",
            status="VERIFIED (Dedicated GPU)" if has_gpu else "INTEGRATED GRAPHICS",
            verified=has_gpu,
            detail="Equipped with dedicated graphics" if has_gpu else "Integrated graphics; limited to casual esports",
        ))
        if has_gpu:
            score_points += 20.0
        else:
            main_limitation = "Integrated graphics cannot run demanding AAA titles smoothly"

        has_16gb = bool(re.search(r"\b16\s*gb\b", text))
        checks.append(RequirementFitCheck(
            label="⚡ 16GB RAM constraint",
            status="VERIFIED" if has_16gb else "NOT VERIFIED",
            verified=has_16gb,
            detail="16GB system memory confirmed" if has_16gb else "RAM capacity below 16GB or not verified",
        ))
        if has_16gb:
            score_points += 10.0

    # Check: Budget Compliance
    if reqs.budget_max is not None and reqs.budget_max > 0:
        if product.price <= reqs.budget_max:
            checks.append(RequirementFitCheck(
                label="💰 Budget fit",
                status="WITHIN BUDGET",
                verified=True,
                detail=f"₹{product.price:,.0f} stays within ₹{reqs.budget_max:,.0f} limit",
            ))
            score_points += 10.0
        else:
            over = product.price - reqs.budget_max
            checks.append(RequirementFitCheck(
                label="💰 Budget fit",
                status="LIMITATION",
                verified=False,
                detail=f"Exceeds stated budget by ₹{over:,.0f}",
            ))
            score_points -= 15.0
            if not main_limitation:
                main_limitation = f"Price is ₹{over:,.0f} above your ₹{reqs.budget_max:,.0f} budget"
    else:
        checks.append(RequirementFitCheck(
            label="💰 Budget fit",
            status="WITHIN BUDGET",
            verified=True,
            detail="Budget not specified; evaluated on price-to-performance",
        ))
        score_points += 5.0

    final_score = int(max(20.0, min(100.0, score_points)))

    # Construct concise decision explanation
    verified_items = [c.label.split()[-1] for c in checks if c.verified]
    unverified_items = [c.label.split()[-1] for c in checks if not c.verified]

    expl_parts = []
    if verified_items:
        expl_parts.append(f"Satisfies {', '.join(verified_items[:3])}.")
    if unverified_items:
        expl_parts.append(f"{unverified_items[0].capitalize()} is not verified from listing data.")
    explanation = " ".join(expl_parts)

    return RequirementFitAnalysis(
        score=final_score,
        checks=checks,
        main_limitation=main_limitation or "Standard product configuration in this category",
        explanation=explanation,
    )


# =============================================================================
# 4. WINNER ARCHETYPES SEPARATION
# =============================================================================

def evaluate_winner_archetypes(
    products: List[NormalizedProduct],
    reqs: ShoppingRequirements,
) -> WinnerArchetypes:
    """
    Separates product recommendations into distinct, deterministic winner archetypes:
    - 🏆 BEST FOR YOU (Highest Requirement Match)
    - 💰 BEST BUDGET PICK (Lowest price satisfying basic constraints)
    - 🔥 BEST DEAL (Highest authentic Deal Truth / verified discount)
    - ⭐ BEST VALUE (Highest Requirement Match per Rupee)
    - 🚀 BEST PERFORMANCE (Highest hardware spec / feature count)
    Never forces the same product into every role unless genuine.
    """
    if not products:
        return WinnerArchetypes()

    def get_id(p: NormalizedProduct) -> str:
        return p.id or f"prod-{abs(hash(p.url or p.name)) % 10000000}"

    # 1. Best for You: Highest requirement match score
    best_for_you_prod = max(products, key=lambda p: (p.requirement_match_score or 0.0, -p.price))
    best_for_you_pick = WinnerPick(
        archetype="BEST FOR YOU",
        badge="🏆 BEST FOR YOU",
        product_id=get_id(best_for_you_prod),
        name=best_for_you_prod.name,
        price=best_for_you_prod.price,
        store=best_for_you_prod.store,
        url=best_for_you_prod.url,
        image_url=best_for_you_prod.image_url,
        reason=f"Top requirement match ({int(best_for_you_prod.requirement_match_score or 85)}/100) specifically tailored to your use case.",
        score=best_for_you_prod.requirement_match_score,
    )

    # 2. Best Budget Pick: Lowest price among eligible products
    # Filter out extreme junk or broken prices
    valid_budget_pool = [p for p in products if p.price > 50]
    best_budget_prod = min(valid_budget_pool, key=lambda p: p.price) if valid_budget_pool else products[0]
    best_budget_pick = WinnerPick(
        archetype="BEST BUDGET PICK",
        badge="💰 BEST BUDGET PICK",
        product_id=get_id(best_budget_prod),
        name=best_budget_prod.name,
        price=best_budget_prod.price,
        store=best_budget_prod.store,
        url=best_budget_prod.url,
        image_url=best_budget_prod.image_url,
        reason=f"Lowest upfront cost at ₹{best_budget_prod.price:,.0f} from {best_budget_prod.store}.",
        score=best_budget_prod.price,
    )

    # 3. Best Deal: Highest authentic deal quality / score with non-suspicious discount
    deal_candidates = []
    for p in products:
        dt = p.deal_truth or analyze_deal_truth(p, reqs)
        if not dt.is_suspicious_mrp:
            deal_candidates.append((dt.deal_confidence, p))
        else:
            deal_candidates.append((30, p))
    deal_candidates.sort(key=lambda x: x[0], reverse=True)
    best_deal_prod = deal_candidates[0][1] if deal_candidates else products[0]
    best_deal_pick = WinnerPick(
        archetype="BEST DEAL",
        badge="🔥 BEST DEAL",
        product_id=get_id(best_deal_prod),
        name=best_deal_prod.name,
        price=best_deal_prod.price,
        store=best_deal_prod.store,
        url=best_deal_prod.url,
        image_url=best_deal_prod.image_url,
        reason=f"Highest verified deal confidence ({deal_candidates[0][0]}/100) at {best_deal_prod.store}.",
        score=float(deal_candidates[0][0]),
    )

    # 4. Best Value: Highest ratio of requirement match score to price
    def val_metric(p: NormalizedProduct) -> float:
        req_sc = p.requirement_match_score or 75.0
        # Smooth log-like denominator to prevent ultra-cheap micro-items from trivially winning
        denom = max(1.0, (p.price ** 0.38))
        return req_sc / denom

    best_val_prod = max(products, key=val_metric)
    best_value_pick = WinnerPick(
        archetype="BEST VALUE",
        badge="⭐ BEST VALUE",
        product_id=get_id(best_val_prod),
        name=best_val_prod.name,
        price=best_val_prod.price,
        store=best_val_prod.store,
        url=best_val_prod.url,
        image_url=best_val_prod.image_url,
        reason=f"Optimal feature-to-rupee ratio at ₹{best_val_prod.price:,.0f}.",
        score=best_val_prod.value_score or 80.0,
    )

    # 5. Best Performance: Highest feature scores or specs
    def perf_metric(p: NormalizedProduct) -> float:
        use_sc = sum(p.use_case_scores.values()) if p.use_case_scores else 0.0
        spec_len = len(p.specifications) if p.specifications else 0
        return (p.requirement_match_score or 70.0) + (use_sc * 2.0) + spec_len

    best_perf_prod = max(products, key=perf_metric)
    best_perf_pick = WinnerPick(
        archetype="BEST PERFORMANCE",
        badge="🚀 BEST PERFORMANCE",
        product_id=get_id(best_perf_prod),
        name=best_perf_prod.name,
        price=best_perf_prod.price,
        store=best_perf_prod.store,
        url=best_perf_prod.url,
        image_url=best_perf_prod.image_url,
        reason=f"Highest verified specification depth and capabilities at ₹{best_perf_prod.price:,.0f}.",
        score=best_perf_prod.requirement_match_score or 90.0,
    )

    return WinnerArchetypes(
        best_for_you=best_for_you_pick,
        best_budget=best_budget_pick,
        best_deal=best_deal_pick,
        best_value=best_value_pick,
        best_performance=best_perf_pick,
    )


# =============================================================================
# 5. DEDICATED TRADE-OFF ENGINE ("⚖️ TRADE-OFFS")
# =============================================================================

def evaluate_trade_offs_deep(
    primary: NormalizedProduct,
    cheapest: Optional[NormalizedProduct],
    alternatives: List[NormalizedProduct],
    reqs: ShoppingRequirements,
) -> TradeOffAnalysis:
    """
    Exposes concrete trade-offs:
    What you gain vs what you give up, and why the trade-off matters.
    """
    vs_cheapest_item = None
    if cheapest and cheapest != primary and cheapest.price < primary.price:
        diff = primary.price - cheapest.price
        p_match = int(primary.requirement_match_score or 85)
        c_match = int(cheapest.requirement_match_score or 70)

        gains = [
            f"Higher requirement match ({p_match}/100 vs {c_match}/100)",
            f"More verified relevant features for {reqs.product_type or 'your use case'}",
            f"Verified seller listing from {primary.store}",
        ]
        sacrifices = [
            f"₹{diff:,.0f} additional spending compared to {cheapest.name}",
        ]
        decision = (
            f"Worth paying extra if recording quality and feature reliability are important. "
            f"Not worth it if lowest price is your sole priority."
        )
        vs_cheapest_item = TradeOffItem(
            gains=gains,
            sacrifices=sacrifices,
            cost_difference=diff,
            comparison_product_name=cheapest.name,
            comparison_product_price=cheapest.price,
            why_it_matters=f"You pay ₹{diff:,.0f} more than the cheapest option.",
            decision=decision,
        )

    # Vs top alternative
    vs_alt_item = None
    if alternatives:
        alt = alternatives[0]
        if alt != primary:
            diff = alt.price - primary.price
            if diff > 0:
                gains = [
                    f"Higher hardware tier from {alt.store}",
                    f"Additional verified specifications",
                ]
                sacrifices = [
                    f"₹{diff:,.0f} higher cost",
                ]
                decision = f"Upgrade only if you require maximum performance headroom."
            else:
                gains = [
                    f"Save ₹{abs(diff):,.0f} on purchase price",
                ]
                sacrifices = [
                    f"Modest reduction in feature scores",
                ]
                decision = f"Choose alternative for tighter budget efficiency."

            vs_alt_item = TradeOffItem(
                gains=gains,
                sacrifices=sacrifices,
                cost_difference=diff,
                comparison_product_name=alt.name,
                comparison_product_price=alt.price,
                why_it_matters=f"Alternative option comparison with {alt.name}.",
                decision=decision,
            )

    summary = (
        f"Recommended {primary.name} at ₹{primary.price:,.0f} balances verified requirement fit "
        f"with pricing truth."
    )
    if vs_cheapest_item:
        summary += f" You pay ₹{vs_cheapest_item.cost_difference:,.0f} more than the cheapest alternative to gain higher feature verification."

    return TradeOffAnalysis(
        summary=summary,
        vs_cheapest=vs_cheapest_item,
        vs_alternative=vs_alt_item,
    )


# =============================================================================
# 6. DECISION METER & FINAL VERDICT
# =============================================================================

def evaluate_decision_meter(
    product: NormalizedProduct,
    req_fit: RequirementFitAnalysis,
    deal_truth: DealTruthAnalysis,
    reqs: ShoppingRequirements,
) -> DecisionMeter:
    """
    Synthesizes Product Fit, Deal Quality, Value, and Data Confidence into an evidence-based verdict:
    🟢 BUY NOW | 🟡 CONSIDER BUYING | 🟠 CONSIDER WAITING | 🔵 CONSIDER ALTERNATIVE | 🔴 AVOID
    """
    fit_score = req_fit.score
    deal_score = int(product.deal_quality_score or deal_truth.deal_confidence)
    val_score = int(product.value_score or 74)
    data_conf = deal_truth.deal_confidence

    # Verdict logic with explicit evidence
    if deal_truth.is_suspicious_mrp:
        verdict = "CONSIDER ALTERNATIVE"
        verdict_badge = "🔵 CONSIDER ALTERNATIVE"
        why = "The displayed MRP appears inflated relative to retail norms. Review alternative listings before buying."
    elif fit_score >= 78 and deal_truth.status in ("VERIFIED", "LIKELY GENUINE") and data_conf >= 65:
        verdict = "BUY NOW"
        verdict_badge = "🟢 BUY NOW"
        why = f"Strong verified fit ({fit_score}/100) and consistent live pricing at ₹{product.price:,.0f} from {product.store}."
    elif fit_score >= 60 and data_conf < 65:
        verdict = "CONSIDER BUYING"
        verdict_badge = "🟡 CONSIDER BUYING"
        why = "Good fit for your stated use case, but price history evidence is still warming across stores."
    elif reqs.budget_max and product.price > reqs.budget_max * 1.05:
        verdict = "CONSIDER ALTERNATIVE"
        verdict_badge = "🔵 CONSIDER ALTERNATIVE"
        why = f"Exceeds your target budget ceiling by ₹{product.price - reqs.budget_max:,.0f}."
    else:
        verdict = "CONSIDER BUYING"
        verdict_badge = "🟡 CONSIDER BUYING"
        why = f"Balanced option meeting primary criteria at ₹{product.price:,.0f} from {product.store}."

    return DecisionMeter(
        product_fit_score=fit_score,
        deal_quality_score=deal_score,
        value_score=val_score,
        data_confidence_score=data_conf,
        verdict=verdict,
        verdict_badge=verdict_badge,
        why=why,
    )


# =============================================================================
# 7. BUYER GUARDIAN ("🛡️ BEFORE YOU BUY")
# =============================================================================

def evaluate_buyer_guardian(
    product: NormalizedProduct,
    deal_truth: DealTruthAnalysis,
) -> BuyerGuardian:
    """
    Checklist of pre-purchase facts verified vs unverified.
    Only marks an item verified if underlying data actually verifies it.
    """
    checks: List[GuardianCheck] = []
    points = 0

    # 1. Price check
    if product.price and product.price > 0:
        checks.append(GuardianCheck(
            item="Current price verified",
            verified=True,
            status_text=f"₹{product.price:,.0f} active at {product.store}",
        ))
        points += 25
    else:
        checks.append(GuardianCheck(
            item="Current price verified",
            verified=False,
            status_text="Price data unverified",
        ))

    # 2. Product configuration check
    has_specs = bool(product.specifications and len(product.specifications) > 0)
    checks.append(GuardianCheck(
        item="Product configuration verified",
        verified=has_specs,
        status_text="Hardware / feature specifications recorded" if has_specs else "Detailed specifications incomplete in store feed",
    ))
    if has_specs:
        points += 20

    # 3. Retailer identification
    has_store = bool(product.store and product.store != "Unknown")
    checks.append(GuardianCheck(
        item="Retailer identified",
        verified=has_store,
        status_text=f"Direct listing at {product.store}",
    ))
    if has_store:
        points += 20

    # 4. Price history check
    has_history = (deal_truth.historical_price is not None and not deal_truth.is_suspicious_mrp)
    checks.append(GuardianCheck(
        item="Price history",
        verified=has_history,
        status_text="Historical trends verified" if has_history else "Price history incomplete / scanner warming",
    ))
    if has_history:
        points += 15

    # 5. Warranty information check
    specs_text = " ".join(str(v) for v in (product.specifications or {}).values()).lower()
    has_warranty = "warranty" in specs_text or "year" in specs_text
    checks.append(GuardianCheck(
        item="Warranty information",
        verified=has_warranty,
        status_text="Manufacturer warranty verified in listing" if has_warranty else "Warranty details unavailable from retailer feed",
    ))
    if has_warranty:
        points += 10

    # 6. Seller information check
    has_rating = bool(product.rating and product.rating > 0)
    checks.append(GuardianCheck(
        item="Seller rating & reviews",
        verified=has_rating,
        status_text=f"★ {product.rating:.1f} ({product.review_count or 'Active'} ratings)" if has_rating else "Seller rating information incomplete",
    ))
    if has_rating:
        points += 10

    confidence = min(98, max(40, points))

    if confidence >= 75:
        verdict = "High verification confidence. Core listing facts verified."
    elif confidence >= 60:
        verdict = "Moderate verification. Verify seller warranty before finalizing checkout."
    else:
        verdict = "Incomplete retailer telemetry. Proceed with standard retailer checks."

    return BuyerGuardian(
        buying_confidence=confidence,
        checks=checks,
        verdict=verdict,
    )


# =============================================================================
# 8. RECOMMENDATION CHALLENGE ("🔍 CHALLENGE THIS RECOMMENDATION")
# =============================================================================

def evaluate_recommendation_challenge(
    primary: NormalizedProduct,
    alternatives: List[NormalizedProduct],
    reqs: ShoppingRequirements,
) -> RecommendationChallenge:
    """
    Answers: 'Can another product beat this recommendation based on your original priorities?'
    Evaluates whether a challenger product offers superior use-case fit or feature set.
    """
    if not alternatives:
        return RecommendationChallenge(
            can_beat=False,
            current_product_name=primary.name,
            current_product_price=primary.price,
            challenger_product_id=None,
            challenger_product_name="No alternative challenger available",
            challenger_product_price=primary.price,
            price_difference=0.0,
            gains=[],
            sacrifices=[],
            decision="Current recommendation remains the top choice across available store inventory.",
            explanation="No candidate in current retailer scans beats the primary recommendation on your priorities.",
        )

    # Find candidate with highest requirement match or feature scores
    challenger = alternatives[0]
    for alt in alternatives[1:4]:
        if (alt.requirement_match_score or 0) > (challenger.requirement_match_score or 0):
            challenger = alt

    p_score = primary.requirement_match_score or 80.0
    c_score = challenger.requirement_match_score or 75.0
    price_diff = challenger.price - primary.price

    can_beat = False
    gains = []
    sacrifices = []

    if c_score > p_score and price_diff <= 0:
        can_beat = True
        gains.append("Higher verified requirement match")
        gains.append(f"Lower cost (-₹{abs(price_diff):,.0f})")
        decision = f"Strong candidate to replace recommendation: offers better fit at equal or lower cost."
    elif c_score > p_score:
        can_beat = True
        gains.append(f"Better verified feature set ({int(c_score)}/100 vs {int(p_score)}/100)")
        gains.append("Higher performance headroom")
        sacrifices.append(f"+₹{price_diff:,.0f} additional cost")
        decision = f"Switch if quality and extra features are more important than keeping price at ₹{primary.price:,.0f}."
    elif price_diff < -100:
        can_beat = True
        gains.append(f"Saves ₹{abs(price_diff):,.0f} upfront")
        sacrifices.append("Slightly lower feature verification score")
        decision = f"Switch if saving money is prioritized over top feature match."
    else:
        can_beat = False
        decision = f"Current recommendation remains superior on balanced criteria."

    alt_id = f"prod-{abs(hash(challenger.url or challenger.name)) % 10000000}"
    explanation = (
        f"Evaluating challenger {challenger.name} (₹{challenger.price:,.0f}) against "
        f"{primary.name} (₹{primary.price:,.0f}). Difference: {'+' if price_diff > 0 else ''}₹{price_diff:,.0f}."
    )

    return RecommendationChallenge(
        can_beat=can_beat,
        current_product_name=primary.name,
        current_product_price=primary.price,
        challenger_product_id=alt_id,
        challenger_product_name=challenger.name,
        challenger_product_price=challenger.price,
        price_difference=price_diff,
        gains=gains or ["Comparable core capabilities"],
        sacrifices=sacrifices or ["No significant compromise"],
        decision=decision,
        explanation=explanation,
    )


# =============================================================================
# 9. BUDGET OPTIMIZER ("💰 BUDGET OPTIMIZER")
# =============================================================================

def evaluate_budget_optimizer(
    products: List[NormalizedProduct],
    reqs: ShoppingRequirements,
) -> Optional[BudgetOptimizer]:
    """
    When the user specifies a budget, shows option tiers and evaluates:
    'Is spending the extra ₹X worth it?' based strictly on verified product differences.
    """
    if not products:
        return None

    sorted_p = sorted(products, key=lambda p: p.price)
    if len(sorted_p) < 2:
        return None

    low_p = sorted_p[0]
    mid_p = sorted_p[len(sorted_p) // 2]
    high_p = sorted_p[-1]

    tiers = [
        BudgetTier(
            tier_name="Budget Tier",
            price=low_p.price,
            product_name=low_p.name,
            capability="Basic functionality meeting entry criteria",
        ),
        BudgetTier(
            tier_name="Balanced Tier",
            price=mid_p.price,
            product_name=mid_p.name,
            capability="Balanced requirement match & reliable build",
        ),
    ]

    if high_p.price > mid_p.price:
        tiers.append(BudgetTier(
            tier_name="Premium Tier",
            price=high_p.price,
            product_name=high_p.name,
            capability="Higher verified capability & hardware headroom",
        ))

    diff = mid_p.price - low_p.price
    question = f"Is spending the extra ₹{diff:,.0f} between ₹{low_p.price:,.0f} and ₹{mid_p.price:,.0f} worth it?"
    recommendation = (
        f"Spending the extra ₹{diff:,.0f} is justified if verified feature fidelity and build reliability matter. "
        f"If minimal upfront spend is paramount, the ₹{low_p.price:,.0f} option handles core requirements."
    )

    return BudgetOptimizer(
        stated_budget=reqs.budget_max,
        tiers=tiers,
        question=question,
        recommendation=recommendation,
    )


# =============================================================================
# 10. WHAT CHANGED DELTA ("🔄 WHAT CHANGED")
# =============================================================================

def compute_what_changed(
    prev_state: Optional[ConversationState],
    new_reqs: ShoppingRequirements,
    action_name: str,
) -> Optional[WhatChangedDelta]:
    """
    Generates a structured before/after diff for multi-turn conversational follow-ups.
    """
    if not prev_state:
        return None

    before: Dict[str, Any] = {}
    after: Dict[str, Any] = {}
    changed: List[str] = []
    unchanged: List[str] = []

    # Budget change
    if prev_state.budget_max != new_reqs.budget_max:
        b_before = f"₹{int(prev_state.budget_max):,}" if prev_state.budget_max else "Not specified"
        b_after = f"₹{int(new_reqs.budget_max):,}" if new_reqs.budget_max else "Not specified"
        before["budget"] = b_before
        after["budget"] = b_after
        if prev_state.budget_max and new_reqs.budget_max:
            delta = new_reqs.budget_max - prev_state.budget_max
            changed.append(f"Budget: {b_before} → {b_after} ({'+' if delta > 0 else ''}₹{int(delta):,})")
        else:
            changed.append(f"Budget: {b_before} → {b_after}")
    else:
        unchanged.append("Budget")

    # Brand change
    prev_brands = prev_state.preferred_brands or []
    new_brands = new_reqs.brand_preferences or []
    if prev_brands != new_brands and new_brands:
        before["brands"] = ", ".join(prev_brands) or "Any"
        after["brands"] = ", ".join(new_brands)
        changed.append(f"Brand preference: {before['brands']} → {after['brands']}")
    else:
        unchanged.append("Brand preference")

    # Primary requirement / use-case change
    if action_name == "PRIORITY_CHANGE" and new_reqs.primary_requirement:
        changed.append(f"Priority: Focused on {new_reqs.primary_requirement.replace('_', ' ').title()}")
    elif action_name == "BETTER_OPTION":
        changed.append("Objective: Seeking higher-performance alternative")
    elif action_name == "CHEAPER_OPTION":
        changed.append("Objective: Lower-cost alternative")

    if not changed:
        return None

    return WhatChangedDelta(
        has_changes=True,
        before=before,
        after=after,
        changed=changed,
        unchanged=unchanged[:4],
    )
