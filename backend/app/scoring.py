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
    if history.low_90d is not None and current_price < history.low_90d:
        pct = compute_discount_pct(history.low_90d, current_price)
        return pct, f"{pct:.0f}% below 90-day low (\u20b9{history.low_90d:,.0f})"

    if history.avg_30d is not None:
        if current_price < history.avg_30d:
            pct = compute_discount_pct(history.avg_30d, current_price)
            basis = f"vs. 30-day average (\u20b9{history.avg_30d:,.0f})"
            if history.low_90d is not None and current_price <= history.low_90d:
                basis += " (matches 90-day low)"
            return pct, basis
        else:
            return 0.0, f"price is above 30-day average (\u20b9{history.avg_30d:,.0f})"

    if history.low_90d is not None:
        if current_price == history.low_90d:
            return 0.0, f"matches 90-day low (\u20b9{history.low_90d:,.0f})"
        else:
            return None, f"above 90-day low (\u20b9{history.low_90d:,.0f})"

    return None, "insufficient price history"


def detect_fake_discount(
    current_price: float, mrp: Optional[float], history: HistoryStats
) -> FakeDiscountFlag:
    if not mrp or mrp <= current_price:
        return FakeDiscountFlag(
            is_fake_discount=False, advertised_discount_pct=0.0, real_discount_vs_30d_pct=None
        )

    advertised_pct = round((mrp - current_price) / mrp * 100, 1)

    if history.avg_30d is None:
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


def compute_deal_score(
    offer: NormalizedOffer, history: HistoryStats, confidence: ConfidenceBreakdown
) -> tuple[float, DealVerdict, str]:
    price = offer.final_price
    C = price_competitiveness(price, history.avg_30d)
    H = historical_position(price, history.low_90d, history.high_90d)
    M = offer.match_confidence * 100
    A = _AVAILABILITY_SCORE[offer.availability]
    T = confidence.freshness_weight * 100

    has_history = C is not None and H is not None

    if has_history:
        score = 0.40 * C + 0.20 * H + 0.15 * M + 0.15 * A + 0.10 * T
    else:
        # No reliable history: score conservatively off match/availability/
        # freshness only, and cap so it can never read as an "excellent deal"
        # without evidence to back that claim.
        score = 0.45 * M + 0.35 * A + 0.20 * T
        score = min(score, 65.0)

    score = round(max(0.0, min(100.0, score)), 1)

    if not has_history:
        verdict = DealVerdict.INSUFFICIENT_DATA if score >= 40 else DealVerdict.NOT_A_GREAT_DEAL
    elif score >= 85:
        verdict = DealVerdict.EXCELLENT_DEAL
    elif score >= 70:
        verdict = DealVerdict.GOOD_DEAL
    elif score >= 50:
        verdict = DealVerdict.FAIR_PRICE
    else:
        verdict = DealVerdict.NOT_A_GREAT_DEAL

    explanation = _build_explanation(offer, history, verdict, has_history)
    return score, verdict, explanation


def _build_explanation(
    offer: NormalizedOffer, history: HistoryStats, verdict: DealVerdict, has_history: bool
) -> str:
    price_str = f"\u20b9{offer.final_price:,.0f}"
    store = offer.store_name

    if not has_history:
        return (
            f"Current price is {price_str} on {store}. Not enough verified price history yet "
            f"to judge this against the typical price \u2014 treat this as informational, not a "
            f"confirmed deal rating."
        )

    parts = [f"Current price is {price_str} on {store}."]
    if history.avg_30d:
        diff_pct = (history.avg_30d - offer.final_price) / history.avg_30d * 100
        if diff_pct > 0.5:
            parts.append(f"This is {diff_pct:.1f}% below the 30-day average of \u20b9{history.avg_30d:,.0f}.")
        elif diff_pct < -0.5:
            parts.append(f"This is {abs(diff_pct):.1f}% above the 30-day average of \u20b9{history.avg_30d:,.0f}.")
        else:
            parts.append(f"This matches the 30-day average of \u20b9{history.avg_30d:,.0f}.")

    if history.low_90d is not None:
        gap = offer.final_price - history.low_90d
        if gap <= 0:
            parts.append("This is the lowest verified price in the last 90 days.")
        else:
            parts.append(f"It's \u20b9{gap:,.0f} above the 90-day low of \u20b9{history.low_90d:,.0f}.")

    if verdict == DealVerdict.NOT_A_GREAT_DEAL:
        parts.append("Overall, this isn't a strong deal right now.")

    return " ".join(parts)


def velocity_score(history: HistoryStats) -> float:
    """
    How fast did the price drop?
    A sudden drop from high to low is a strong signal.
    Returns 0-100.
    """
    if history.avg_30d is None or history.low_90d is None:
        return 50.0  # neutral
    if history.avg_30d <= 0:
        return 50.0
    drop_pct = (history.avg_30d - history.low_90d) / history.avg_30d * 100
    # Scale 0-20% drop -> 0-100 velocity score
    return round(min(100.0, max(0.0, drop_pct * 5)), 1)


def seller_reliability_score(offer: NormalizedOffer) -> float:
    """
    Score based on seller rating and availability.
    Returns 0-100.
    """
    if offer.seller_rating is not None:
        return min(100.0, max(0.0, offer.seller_rating * 20.0))
    return 60.0  # neutral if no rating


def compute_deal_score_v2(
    offer: NormalizedOffer, history: HistoryStats, confidence: ConfidenceBreakdown
) -> tuple[float, DealVerdict, str]:
    """
    Enhanced deal scoring with velocity and seller reliability.
    Weights:
      C (price competitiveness vs 30d avg): 30%
      H (historical position in 90d range): 20%
      A (availability):                    15%
      M (match confidence):                10%
      T (freshness):                       10%
      V (price drop velocity):             10%
      S (seller reliability):               5%
    """
    price = offer.final_price
    C = price_competitiveness(price, history.avg_30d)
    H = historical_position(price, history.low_90d, history.high_90d)
    M = offer.match_confidence * 100
    A = _AVAILABILITY_SCORE.get(offer.availability, 20.0)
    T = confidence.freshness_weight * 100
    V = velocity_score(history)
    S = seller_reliability_score(offer)

    has_history = C is not None and H is not None
    if has_history:
        score = 0.30 * C + 0.20 * H + 0.15 * A + 0.10 * M + 0.10 * T + 0.10 * V + 0.05 * S
    else:
        score = 0.45 * M + 0.35 * A + 0.20 * T
        score = min(score, 65.0)

    score = round(max(0.0, min(100.0, score)), 1)

    if not has_history:
        verdict = DealVerdict.INSUFFICIENT_DATA if score >= 40 else DealVerdict.NOT_A_GREAT_DEAL
    elif score >= 85:
        verdict = DealVerdict.EXCELLENT_DEAL
    elif score >= 70:
        verdict = DealVerdict.GOOD_DEAL
    elif score >= 50:
        verdict = DealVerdict.FAIR_PRICE
    else:
        verdict = DealVerdict.NOT_A_GREAT_DEAL

    explanation = _build_explanation(offer, history, verdict, has_history)
    return score, verdict, explanation

