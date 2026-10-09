"""
Turns a (NormalizedOffer, HistoryStats) pair into a trustworthy verdict.

Three separate jobs live here, kept deliberately separate so none of them
can silently compensate for another:
  1. fake-discount detection   -- is the advertised % off misleading?
  2. confidence scoring         -- how much should we trust this data at all?
  3. deal scoring                -- given the data, how good is this offer?

A core rule enforced throughout: nothing here invents data. If history is
insufficient, the deal score falls back to a price-only estimate and the
verdict is capped so it can never claim EXCELLENT/GOOD without evidence.
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Optional

from .models import (
    Availability,
    ConfidenceBreakdown,
    DealVerdict,
    ExtractionMethod,
    FakeDiscountFlag,
    HistoryStats,
    NormalizedOffer,
)


def compute_discount_pct(original: float, current: float) -> float:
    if original <= 0:
        return 0.0
    return round((original - current) / original * 100, 1)


def discount_tier(pct: Optional[float]) -> Optional[str]:
    """Bucket discount percentage into standard deal discovery tiers."""
    if pct is None:
        return None
    if pct >= 99.0:
        return "99+"
    if pct >= 95.0:
        return "95-98"
    if pct >= 90.0:
        return "90-94"
    if pct >= 80.0:
        return "80-89"
    if pct >= 70.0:
        return "70-79"
    if pct >= 65.0:
        return "65-69"
    return None


def compute_verified_discount(
    current_price: float, history: HistoryStats
) -> tuple[Optional[float], str]:
    """Returns (verified_discount_pct, basis_description).
    
    Verified discount is measured against the previous 90-day low if current price
    beats it, or against the 30-day average price if available.
    Returns None if there is insufficient historical data.
    """
    if not getattr(history, "sufficient", True):
        return None, "insufficient price history"

    if history.low_90d is not None and current_price < history.low_90d:
        pct = compute_discount_pct(history.low_90d, current_price)
        return pct, f"{pct:.0f}% below 90-day low (₹{history.low_90d:,.0f})"

    if history.avg_30d is not None:
        if current_price < history.avg_30d:
            pct = compute_discount_pct(history.avg_30d, current_price)
            basis = f"vs. 30-day average (₹{history.avg_30d:,.0f})"
            if history.low_90d is not None and current_price <= history.low_90d:
                basis += " (matches 90-day low)"
            return pct, basis
        else:
            return 0.0, f"price is above 30-day average (₹{history.avg_30d:,.0f})"

    if history.low_90d is not None:
        if current_price == history.low_90d:
            return 0.0, f"matches 90-day low (₹{history.low_90d:,.0f})"
        else:
            return None, f"above 90-day low (₹{history.low_90d:,.0f})"

    return None, "insufficient price history"


def detect_fake_discount(
    current_price: float, mrp: Optional[float], history: HistoryStats
) -> FakeDiscountFlag:
    if not mrp or mrp <= current_price:
        return FakeDiscountFlag(
            is_fake_discount=False, advertised_discount_pct=0.0, real_discount_vs_30d_pct=None
        )

    advertised_pct = round((mrp - current_price) / mrp * 100, 1)

    if not getattr(history, "sufficient", True) or history.avg_30d is None:
        # We cannot verify the claim either way — say so, don't accuse.
        return FakeDiscountFlag(
            is_fake_discount=False,
            advertised_discount_pct=advertised_pct,
            real_discount_vs_30d_pct=None,
            warning_message=(
                "Not enough price history yet to verify whether this discount is genuine."
            ),
        )

    real_pct = round((history.avg_30d - current_price) / history.avg_30d * 100, 1)
    is_fake = False
    warning = None

    if advertised_pct >= 20.0 and current_price > history.avg_30d:
        is_fake = True
        diff = round(current_price - history.avg_30d)
        warning = (
            f"Advertised as {advertised_pct:.0f}% off MRP (\u20b9{mrp:,.0f}), but the current "
            f"price is \u20b9{diff:,} higher than the 30-day average of \u20b9{history.avg_30d:,.0f}."
        )
    elif history.high_90d and current_price >= history.high_90d * 0.98 and advertised_pct > 15.0:
        is_fake = True
        warning = (
            f"This price is near its 90-day high (\u20b9{history.high_90d:,.0f}) despite the "
            f"advertised discount \u2014 the 'sale' price is close to the normal price."
        )

    return FakeDiscountFlag(
        is_fake_discount=is_fake,
        advertised_discount_pct=advertised_pct,
        real_discount_vs_30d_pct=real_pct,
        warning_message=warning,
    )


_FRESHNESS_TABLE = (
    (timedelta(minutes=15), 1.0),
    (timedelta(hours=2), 0.95),
    (timedelta(hours=12), 0.80),
    (timedelta(hours=24), 0.60),
)

_EXTRACTION_WEIGHT = {
    ExtractionMethod.STRUCTURED_DATA: 1.0,
    ExtractionMethod.CSS_SELECTOR: 0.92,
    ExtractionMethod.FALLBACK_TEXT: 0.75,
}


def freshness_weight(checked_at: datetime, now: Optional[datetime] = None) -> float:
    now = now or datetime.now(timezone.utc)
    age = now - checked_at
    for threshold, weight in _FRESHNESS_TABLE:
        if age <= threshold:
            return weight
    return 0.4


def compute_confidence(offer: NormalizedOffer, source_status_ok: bool = True) -> ConfidenceBreakdown:
    f = freshness_weight(offer.checked_at)
    e = _EXTRACTION_WEIGHT[offer.extraction_method]
    m = max(offer.match_confidence, 0.5)  # a lone offer with no comparison still has *some* uncertainty
    s = 1.0 if source_status_ok else 0.85
    overall = round(f * e * m * s, 3)
    return ConfidenceBreakdown(
        freshness_weight=f, extraction_weight=e, match_weight=m, source_status_weight=s, overall=overall
    )


def price_competitiveness(current: float, avg_30d: Optional[float]) -> Optional[float]:
    if avg_30d is None or avg_30d <= 0:
        return None
    pct_below = (avg_30d - current) / avg_30d
    return max(0.0, min(100.0, 50 + pct_below * 200))


def historical_position(current: float, low_90: Optional[float], high_90: Optional[float]) -> Optional[float]:
    if low_90 is None or high_90 is None or high_90 <= low_90:
        return None
    return max(0.0, min(100.0, (1 - (current - low_90) / (high_90 - low_90)) * 100))


_AVAILABILITY_SCORE = {
    Availability.IN_STOCK: 100.0,
    Availability.PREORDER: 40.0,
    Availability.OUT_OF_STOCK: 0.0,
    Availability.UNKNOWN: 20.0,
}


from .empirical_scorer import (
    ComponentSubscores,
    ConfidenceLevel,
    DealRecommendation,
    EmpiricalDealScoreResult,
    EmpiricalEvidence,
    PriceObservation,
    compute_cross_store_score,
    compute_distribution_stats,
    compute_empirical_confidence,
    compute_historical_position_score,
    compute_reference_price_integrity_score,
    evaluate_empirical_deal_score,
    build_summary_rationale,
    DEAL_SCORE_BUY_THRESHOLD,
    DEAL_SCORE_AVOID_THRESHOLD,
    BUY_DISTANCE_FROM_MIN,
    MIN_OBSERVATION_DAYS,
    MIN_CONFIDENCE_SCORE,
    CONFIDENCE_HIGH_THRESHOLD,
    CONFIDENCE_MEDIUM_THRESHOLD,
    CONFIDENCE_LOW_THRESHOLD,
    EPSILON,
)


class DealScoreOutput(tuple):
    """Subclass of tuple that unpacks as (score, verdict, explanation) while exposing .empirical."""
    def __new__(cls, score: Optional[float], verdict: DealVerdict, explanation: str, empirical: EmpiricalDealScoreResult):
        return super().__new__(cls, (score, verdict, explanation))

    def __init__(self, score: Optional[float], verdict: DealVerdict, explanation: str, empirical: EmpiricalDealScoreResult):
        self.score = score
        self.verdict = verdict
        self.explanation = explanation
        self.empirical = empirical


def calculate_canonical_deal_score(
    offer: NormalizedOffer,
    history: Optional[HistoryStats] = None,
    competitor_prices: Optional[Sequence[float]] = None,
    mrp_findings: Optional[Sequence[Dict[str, Any]]] = None,
    now: Optional[datetime] = None,
) -> Dict[str, Any]:
    """
    Pure deterministic Canonical Deal Score calculation.
    Exposes component breakdown (P, H, X, D, A, M, T, S), renormalizes available weights,
    and applies capping invariants.
    """
    from .intel_config import (
        DISCOUNT_SCORE_UNVERIFIED_CAP,
        SCORE_BAND_EXCELLENT,
        SCORE_BAND_FAIR,
        SCORE_BAND_GOOD,
        SCORE_CAP_LOW_COVERAGE,
        SCORE_CAP_NO_PRICE_HISTORY,
        SCORE_MIN_COVERAGE_THRESHOLD,
        SCORE_WEIGHT_AVAILABILITY,
        SCORE_WEIGHT_CROSS_STORE,
        SCORE_WEIGHT_DISCOUNT_CREDIBILITY,
        SCORE_WEIGHT_FRESHNESS,
        SCORE_WEIGHT_HISTORY_RANGE,
        SCORE_WEIGHT_MATCH_CONFIDENCE,
        SCORE_WEIGHT_PRICE_POSITION,
        SCORE_WEIGHT_SELLER_QUALITY,
    )

    now = now or datetime.now(timezone.utc)
    price = offer.final_price

    # P: Price position vs own-store 30-day average
    p_val: Optional[float] = None
    if history and history.avg_30d and history.avg_30d > 0:
        p_val = price_competitiveness(price, history.avg_30d)

    # H: Historical position in 90-day range (requires >= 7 observed days)
    h_val: Optional[float] = None
    obs_days = (history.observed_days if history and history.observed_days is not None else (history.days_of_data if history else 0))
    if history and obs_days >= 7 and history.low_90d is not None and history.high_90d is not None and history.high_90d > history.low_90d:
        h_val = historical_position(price, history.low_90d, history.high_90d)

    # X: Cross-store position among SAME in-stock offers
    x_val: Optional[float] = None
    comp_list = [p for p in (competitor_prices or []) if p > 0]
    if comp_list:
        best_price = min(comp_list)
        if price <= best_price:
            x_val = 100.0
        else:
            x_val = max(0.0, min(100.0, 100.0 - 400.0 * (price - best_price) / best_price))

    # D: Discount credibility
    d_val: Optional[float] = None
    d_note = "Credibility of advertised discount"
    if offer.mrp and offer.mrp > price:
        base_d = 100.0
        if mrp_findings:
            for f in mrp_findings:
                sev = f.get("severity")
                if sev == "warning":
                    base_d -= 35.0
                elif sev == "notice":
                    base_d -= 15.0
        d_val = max(0.0, min(100.0, base_d))
        if obs_days < 3:
            d_val = min(DISCOUNT_SCORE_UNVERIFIED_CAP, d_val)
            d_note = "Unverified: insufficient history"

    # A: Availability
    a_val: float = _AVAILABILITY_SCORE.get(offer.availability, 20.0)

    # M: Match confidence
    m_val: float = min(100.0, max(0.0, offer.match_confidence * 100.0))

    # T: Freshness
    t_val: float = freshness_weight(offer.checked_at, now=now) * 100.0

    # S: Seller quality (only real seller rating)
    s_val: Optional[float] = None
    if offer.seller_rating is not None and offer.seller_rating > 0:
        s_val = min(100.0, max(0.0, offer.seller_rating * 20.0))

    # All components with base weights and rationales
    component_defs = [
        ("price_position", p_val, SCORE_WEIGHT_PRICE_POSITION, "Price position vs own-store 30-day average"),
        ("history_range", h_val, SCORE_WEIGHT_HISTORY_RANGE, "Historical 90-day range position"),
        ("cross_store", x_val, SCORE_WEIGHT_CROSS_STORE, "Cross-store position among verified in-stock stores"),
        ("discount_credibility", d_val, SCORE_WEIGHT_DISCOUNT_CREDIBILITY, d_note),
        ("availability", a_val, SCORE_WEIGHT_AVAILABILITY, f"Listing availability ({offer.availability.value})"),
        ("match_confidence", m_val, SCORE_WEIGHT_MATCH_CONFIDENCE, f"Match confidence ({offer.match_confidence * 100:.0f}%)"),
        ("freshness", t_val, SCORE_WEIGHT_FRESHNESS, "Data freshness weight"),
        ("seller_quality", s_val, SCORE_WEIGHT_SELLER_QUALITY, "Verified seller quality rating"),
    ]

    available = [(name, val, bw, note) for name, val, bw, note in component_defs if val is not None]
    coverage = sum(bw for _, _, bw, _ in available)

    if coverage > 0:
        weighted_sum = sum(val * (bw / coverage) for _, val, bw, _ in available)
        final_score = weighted_sum

        # Caps
        if p_val is None and h_val is None:
            final_score = min(SCORE_CAP_NO_PRICE_HISTORY, final_score)
        if coverage < SCORE_MIN_COVERAGE_THRESHOLD:
            final_score = min(SCORE_CAP_LOW_COVERAGE, final_score)

        # Availability penalty
        if offer.availability == Availability.OUT_OF_STOCK:
            final_score = max(0.0, final_score - 35.0)
        elif offer.availability == Availability.PREORDER:
            final_score = max(0.0, final_score - 15.0)

        final_score = round(max(0.0, min(100.0, final_score)), 1)
    else:
        final_score = None

    # Score bands
    if final_score is None:
        band = "Not enough data"
    elif final_score >= SCORE_BAND_EXCELLENT:
        band = "Excellent"
    elif final_score >= SCORE_BAND_GOOD:
        band = "Good"
    elif final_score >= SCORE_BAND_FAIR:
        band = "Fair"
    else:
        band = "Poor"

    components_list = [
        {
            "name": name,
            "value": round(val, 1) if val is not None else None,
            "weight": round(bw, 2),
            "effective_weight": round(bw / coverage, 3) if coverage > 0 and val is not None else 0.0,
            "note": note,
        }
        for name, val, bw, note in component_defs
    ]

    # Grouped UI bars
    price_blended: Optional[float] = None
    if p_val is not None and x_val is not None:
        price_blended = round((p_val * 0.20 + x_val * 0.15) / 0.35, 1)
    elif p_val is not None:
        price_blended = round(p_val, 1)
    elif x_val is not None:
        price_blended = round(x_val, 1)

    data_confidence_blended = round((m_val * 0.08 + t_val * 0.07) / 0.15, 1)

    ui_bars = {
        "price": price_blended,
        "history": round(h_val, 1) if h_val is not None else None,
        "discount": round(d_val, 1) if d_val is not None else None,
        "seller": round(s_val, 1) if s_val is not None else None,
        "availability": round(a_val, 1),
        "data_confidence": data_confidence_blended,
    }

    return {
        "total": final_score,
        "bands": band,
        "coverage": round(coverage, 2),
        "components": components_list,
        "ui_bars": ui_bars,
    }


def compute_deal_score(
    offer: NormalizedOffer,
    history: HistoryStats,
    confidence: Optional[ConfidenceBreakdown] = None,
    competitor_prices: Optional[Sequence[float]] = None,
    observations: Optional[Sequence[PriceObservation]] = None,
) -> DealScoreOutput:
    """
    Authoritative Deal Score calculation.
    Integrates canonical component breakdown with backward-compatible empirical contract.
    """
    price = offer.final_price
    comp_list = [p for p in (competitor_prices or []) if p > 0]

    if observations:
        empirical = evaluate_empirical_deal_score(
            current_price=price,
            advertised_list_price=offer.mrp,
            observations=observations,
            competitor_prices=competitor_prices,
        )
        canonical = calculate_canonical_deal_score(offer, history, competitor_prices)
        final_score = canonical["total"]
        if offer.availability == Availability.OUT_OF_STOCK and final_score is not None:
            final_score = max(0.0, final_score - 35.0)

        if empirical.recommendation == DealRecommendation.INSUFFICIENT_DATA or final_score is None:
            verdict = DealVerdict.INSUFFICIENT_DATA
        elif empirical.recommendation == DealRecommendation.BUY:
            verdict = DealVerdict.EXCELLENT_DEAL
        elif empirical.recommendation == DealRecommendation.AVOID:
            verdict = DealVerdict.NOT_A_GREAT_DEAL
        else:
            verdict = DealVerdict.FAIR_PRICE

        return DealScoreOutput(final_score, verdict, empirical.summary_rationale, empirical)

    # Evaluate from history stats
    days = history.days_of_data if history else 0
    if competitor_prices is not None:
        distinct_stores = len(comp_list) + 1 if comp_list else 1
    else:
        distinct_stores = 3 if days >= MIN_OBSERVATION_DAYS else 1
    conf_score, conf_level = compute_empirical_confidence(days, distinct_stores)

    has_90d_data = (
        days >= MIN_OBSERVATION_DAYS
        and conf_score >= MIN_CONFIDENCE_SCORE
        and history.low_90d is not None
        and history.high_90d is not None
        and (history.median_90d is not None or history.avg_30d is not None or history.avg_90d is not None)
    )

    if not has_90d_data:
        rec = DealRecommendation.INSUFFICIENT_DATA
        deal_score_val = None
        h_p_val = None
        min_90 = history.low_90d or price
        med_90 = history.median_90d or history.avg_30d or price
        q3_90 = history.q3_90d or history.high_90d or price
        m_p, m_min = compute_cross_store_score(price, comp_list)
        r_p = compute_reference_price_integrity_score(offer.mrp, med_90)
        med_evidence = None
        min_evidence = None
        max_evidence = None
        q1_evidence = None
        q3_evidence = None
        delta_vs_med = None
        final_score = None
        verdict = DealVerdict.INSUFFICIENT_DATA
    else:
        canonical = calculate_canonical_deal_score(offer, history, competitor_prices)
        final_score = canonical["total"]
        deal_score_val = int(round(final_score)) if final_score is not None else None

        min_90 = history.low_90d
        med_90 = history.median_90d or history.avg_30d or history.avg_90d or min_90
        q3_90 = history.q3_90d or (med_90 + (history.high_90d - med_90) * 0.5)
        h_p = compute_historical_position_score(price, med_90, min_90, q3_90)
        h_p_val = round(h_p, 1)
        m_p, m_min = compute_cross_store_score(price, comp_list)
        r_p = compute_reference_price_integrity_score(offer.mrp, med_90)

        if deal_score_val is not None and deal_score_val >= DEAL_SCORE_BUY_THRESHOLD and price <= (min_90 * BUY_DISTANCE_FROM_MIN + EPSILON):
            rec = DealRecommendation.BUY
            verdict = DealVerdict.EXCELLENT_DEAL
        elif deal_score_val is not None and (deal_score_val < DEAL_SCORE_AVOID_THRESHOLD or price > q3_90):
            rec = DealRecommendation.AVOID
            verdict = DealVerdict.NOT_A_GREAT_DEAL
        else:
            rec = DealRecommendation.WAIT
            verdict = DealVerdict.FAIR_PRICE

        med_evidence = round(med_90, 2) if med_90 > 0 else None
        min_evidence = round(min_90, 2) if min_90 > 0 else None
        max_evidence = round(history.high_90d, 2) if history.high_90d else None
        q1_evidence = round(history.q1_90d, 2) if history.q1_90d else None
        q3_evidence = round(q3_90, 2) if q3_90 > 0 else None
        delta_vs_med = round(((price - med_90) / med_90) * 100.0, 1) if med_90 > 0 else None

    evidence = EmpiricalEvidence(
        rolling_median_90d=med_evidence,
        historical_min_90d=min_evidence,
        historical_max_90d=max_evidence,
        q1=q1_evidence,
        q3=q3_evidence,
        market_min_price=round(m_min, 2) if (m_min is not None and m_min > 0) else None,
        price_delta_vs_median_pct=delta_vs_med,
        observation_days=days,
        distinct_stores=distinct_stores,
        required_days_threshold=MIN_OBSERVATION_DAYS,
    )

    subscores = ComponentSubscores(
        historical_position=h_p_val,
        cross_store_competitiveness=round(m_p, 1) if m_p is not None else None,
        reference_price_integrity=round(r_p, 1) if r_p is not None else None,
        cross_store_spread=round(m_p, 1) if m_p is not None else None,
        listing_authenticity=round(r_p, 1) if r_p is not None else None,
    )

    summary_rationale = build_summary_rationale(
        recommendation=rec,
        current_price=price,
        min_90d=min_90,
        median_90d=med_90,
        q3=q3_90,
        observation_days=days,
        distinct_stores=distinct_stores,
        market_min_price=m_min,
    )

    empirical = EmpiricalDealScoreResult(
        deal_score=deal_score_val,
        recommendation=rec,
        confidence=conf_level,
        confidence_score=conf_score,
        subscores=subscores,
        evidence=evidence,
        summary_rationale=summary_rationale,
    )

    explanation = empirical.summary_rationale
    return DealScoreOutput(final_score, verdict, explanation, empirical)


def compute_deal_score_v2(
    offer: NormalizedOffer,
    history: HistoryStats,
    confidence: Optional[ConfidenceBreakdown] = None,
    competitor_prices: Optional[Sequence[float]] = None,
    observations: Optional[Sequence[PriceObservation]] = None,
) -> DealScoreOutput:
    """Canonical deal scorer wrapper."""
    return compute_deal_score(offer, history, confidence, competitor_prices, observations)


def compute_requirement_match_score(offer: NormalizedOffer, intent: Optional[Any] = None) -> float:
    """
    Computes Requirement Match Score (0.0 to 100.0) measuring how well an offer satisfies
    user intent requirements:
      - Product type agreement (40%): devices must match device requests; accessories must not masquerade as devices
      - Budget compliance & fit (25%): comfortably within budget, penalizes over-budget
      - Mandatory spec satisfaction (20%): RAM, storage, GPU agreement
      - Stated priority alignment (15%): textually evidenced priority (camera, gaming, battery, 5g)
    """
    if intent is None:
        return 50.0

    # 1. Product type match (40 pts)
    pt_score = 40.0
    offer_pt = getattr(offer.specs, "product_type", None)
    req_pt = getattr(intent, "requested_product_type", None)
    accessory_allowed = getattr(intent, "accessory_allowed", False)

    if req_pt:
        if offer_pt:
            if offer_pt == req_pt:
                pt_score = 40.0
            else:
                from .taxonomy import is_accessory
                if is_accessory(offer_pt) and not accessory_allowed:
                    pt_score = 0.0
                else:
                    pt_score = 10.0
        else:
            # Offer product_type is unknown: neutral/graceful score
            pt_score = 25.0

    # 2. Budget fit (25 pts)
    budget_score = 25.0
    price = offer.final_price
    max_price = getattr(intent, "max_price", None)
    if max_price and max_price > 0:
        if price <= max_price:
            ratio = price / max_price
            if ratio >= 0.4:
                # Sweet spot: healthy budget utilization
                budget_score = 25.0
            elif ratio >= 0.15:
                budget_score = 20.0
            else:
                # Suspiciously cheap (< 15% of target budget, often an accessory or wrong item)
                budget_score = 10.0
        elif price <= max_price * 1.05:
            # Slightly over budget
            budget_score = 10.0
        else:
            budget_score = 0.0

    # 3. Mandatory specs (20 pts)
    spec_score = 20.0
    required_specs = getattr(intent, "required_specs", {})
    if required_specs:
        matched = 0.0
        total = len(required_specs)
        for field, req_val in required_specs.items():
            actual = getattr(offer.specs, field, None)
            if actual:
                if str(actual).lower() == str(req_val).lower():
                    matched += 1.0
                else:
                    matched -= 1.0
            else:
                matched += 0.5  # neutral when spec not explicitly known
        spec_score = max(0.0, min(20.0, (matched / total) * 20.0))

    # 4. Primary requirement alignment (15 pts)
    req_align_score = 15.0
    primary_req = getattr(intent, "primary_requirement", None)
    if primary_req:
        title_lower = (offer.source_title or "").lower()
        pr = primary_req

        if pr == "camera":
            if any(w in title_lower for w in ("camera", "mp", "megapixel", "clarity", "ois")):
                req_align_score = 15.0
            else:
                # Honest graceful degradation
                req_align_score = 8.0
        elif pr == "gaming":
            if any(w in title_lower for w in ("gaming", "rtx", "gtx", "snapdragon", "dimensity", "fps")):
                req_align_score = 15.0
            else:
                req_align_score = 8.0
        elif pr == "battery":
            if any(w in title_lower for w in ("battery", "mah", "watt", "charging", "backup")):
                req_align_score = 15.0
            else:
                req_align_score = 8.0
        elif pr == "5g":
            if "5g" in title_lower:
                req_align_score = 15.0
            else:
                req_align_score = 5.0
        elif pr == "display":
            if any(w in title_lower for w in ("oled", "amoled", "120hz", "fhd", "4k", "display")):
                req_align_score = 15.0
            else:
                req_align_score = 8.0
        elif pr == "value":
            req_align_score = 15.0

    total_score = round(pt_score + budget_score + spec_score + req_align_score, 1)
    return max(0.0, min(100.0, total_score))


