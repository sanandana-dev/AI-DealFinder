"""
Statistically Grounded 90-Day Empirical Deal Score Engine.

Replaces simplistic MSRP-based discount metrics with an empirical price distribution
model over trailing 90-day observations.

Produces:
1. Deal Score: 0–100 (or None when data is insufficient)
2. Confidence Score: 0–1
3. Confidence Level: HIGH / MEDIUM / LOW / NONE
4. Recommendation: BUY / WAIT / AVOID / INSUFFICIENT_DATA
5. Explainable evidence
6. Component subscores:
   - Historical Position Score H(p) (50% weight)
   - Cross-Store Competitiveness Score M(p) (30% weight)
   - Reference Price Integrity Score R(p) (20% weight)
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from enum import Enum
import math
from typing import Any, Dict, List, Optional, Sequence, Tuple
from pydantic import BaseModel, Field

# ==============================================================================
# SINGLE SOURCE OF TRUTH CONSTANTS
# ==============================================================================
DEAL_SCORE_BUY_THRESHOLD: int = 80
DEAL_SCORE_AVOID_THRESHOLD: int = 50
BUY_DISTANCE_FROM_MIN: float = 1.03  # currentPrice <= historicalMin90d * 1.03
MIN_OBSERVATION_DAYS: int = 14
MIN_CONFIDENCE_SCORE: float = 0.40

CONFIDENCE_HIGH_THRESHOLD: float = 0.75
CONFIDENCE_MEDIUM_THRESHOLD: float = 0.50
CONFIDENCE_LOW_THRESHOLD: float = 0.25

EPSILON: float = 1e-6


# ==============================================================================
# ENUMS & DATA CONTRACTS
# ==============================================================================
class ConfidenceLevel(str, Enum):
    HIGH = "HIGH"
    MEDIUM = "MEDIUM"
    LOW = "LOW"
    NONE = "NONE"


class DealRecommendation(str, Enum):
    BUY = "BUY"
    WAIT = "WAIT"
    AVOID = "AVOID"
    INSUFFICIENT_DATA = "INSUFFICIENT_DATA"


class ComponentSubscores(BaseModel):
    historical_position: Optional[float] = None
    cross_store_competitiveness: Optional[float] = None
    reference_price_integrity: Optional[float] = None
    cross_store_spread: Optional[float] = None
    listing_authenticity: Optional[float] = None


class EmpiricalEvidence(BaseModel):
    rolling_median_90d: Optional[float] = None
    historical_min_90d: Optional[float] = None
    historical_max_90d: Optional[float] = None
    q1: Optional[float] = None
    q3: Optional[float] = None
    market_min_price: Optional[float] = None
    price_delta_vs_median_pct: Optional[float] = None
    observation_days: int = 0
    distinct_stores: int = 0
    required_days_threshold: int = MIN_OBSERVATION_DAYS
    is_msrp_verified: bool = True


class EmpiricalDealScoreResult(BaseModel):
    deal_score: Optional[int] = None
    recommendation: DealRecommendation
    confidence: ConfidenceLevel
    confidence_score: float
    subscores: ComponentSubscores
    evidence: EmpiricalEvidence
    summary_rationale: str
    status_text: Optional[str] = None
    score_updated_at: str = Field(default_factory=lambda: datetime.now(timezone.utc).isoformat())

    @property
    def confidence_level(self) -> ConfidenceLevel:
        return self.confidence


class PriceObservation(BaseModel):
    price: float
    mrp: Optional[float] = None
    store_id: str
    observed_at: datetime


# ==============================================================================
# MATHEMATICAL HELPER FUNCTIONS
# ==============================================================================
def compute_percentile(values: Sequence[float], percentile: float) -> float:
    """Compute percentile between 0 and 100 with linear interpolation."""
    if not values:
        return 0.0
    s = sorted(values)
    if len(s) == 1:
        return float(s[0])
    k = (len(s) - 1) * (percentile / 100.0)
    f = int(k)
    c = min(f + 1, len(s) - 1)
    d = k - f
    return round(s[f] + d * (s[c] - s[f]), 4)


def compute_distribution_stats(prices: Sequence[float]) -> Tuple[float, float, float, float, float]:
    """Calculate (min, q1, median, q3, max) for positive prices.
    Applies an outlier lower fence (Q1 - 1.5 * IQR) to safeguard the historical
    baseline floor against scraping anomalies or glitch prices.
    """
    valid_prices = sorted([p for p in prices if p > 0])
    if not valid_prices:
        return 0.0, 0.0, 0.0, 0.0, 0.0
    max_p = float(valid_prices[-1])
    q1 = compute_percentile(valid_prices, 25.0)
    med = compute_percentile(valid_prices, 50.0)
    q3 = compute_percentile(valid_prices, 75.0)
    iqr = q3 - q1
    lower_fence = q1 - 1.5 * iqr
    filtered_for_floor = [p for p in valid_prices if p >= lower_fence] if iqr > 0 else valid_prices
    min_p = float(filtered_for_floor[0]) if filtered_for_floor else float(valid_prices[0])
    return min_p, q1, med, q3, max_p


# ==============================================================================
# COMPONENT 1: HISTORICAL POSITION SCORE H(p) [50% WEIGHT]
# ==============================================================================
def compute_historical_position_score(
    current_price: float,
    median_90d: float,
    min_90d: float,
    q3: float,
    epsilon: float = EPSILON,
) -> float:
    """
    If currentPrice <= median90d:
      H(p) = 50 + 50 * ((median90d - currentPrice) / (median90d - min90d + epsilon)) ^ 0.85
    If currentPrice > median90d:
      H(p) = max(0, 50 - 50 * ((currentPrice - median90d) / (q3 - median90d + epsilon)))
    Clamped to [0, 100].
    """
    if median_90d <= 0:
        return 50.0

    if abs(current_price - median_90d) < epsilon:
        return 50.0

    if current_price < median_90d:
        if min_90d < median_90d and current_price <= min_90d:
            return 100.0
        denom = (median_90d - min_90d) + epsilon
        ratio = max(0.0, (median_90d - current_price) / denom)
        h = 50.0 + 50.0 * (ratio ** 0.85)
    else:
        if q3 > median_90d and current_price >= q3:
            return 0.0
        denom = (q3 - median_90d) + epsilon
        ratio = (current_price - median_90d) / denom
        h = max(0.0, 50.0 - 50.0 * ratio)

    return max(0.0, min(100.0, h))


# ==============================================================================
# COMPONENT 2: CROSS-STORE COMPETITIVENESS SCORE M(p) [30% WEIGHT]
# ==============================================================================
def compute_cross_store_score(
    current_price: float,
    competitor_prices: Sequence[float],
) -> Tuple[float, Optional[float]]:
    """
    Compare against verified competitor prices for the exact same variant.
    marketMinPrice = lowest verified in-stock competitor price.
    If currentPrice <= marketMinPrice: M(p) = 100
    Otherwise:
      premium = (currentPrice - marketMinPrice) / marketMinPrice
      M(p) = max(0, 100 - (premium * 100 * 5))
    Returns (M(p), marketMinPrice). If no competitor prices, marketMinPrice is None.
    """
    valid_prices = [p for p in competitor_prices if p > 0]
    if not valid_prices:
        return 100.0, None

    market_min = min(valid_prices)
    if current_price <= market_min:
        m = 100.0
    else:
        premium = (current_price - market_min) / market_min
        m = max(0.0, 100.0 - (premium * 100.0 * 5.0))

    return max(0.0, min(100.0, m)), market_min


# ==============================================================================
# COMPONENT 3: REFERENCE PRICE INTEGRITY R(p) [20% WEIGHT]
# ==============================================================================
def compute_reference_price_integrity_score(
    advertised_list_price: Optional[float],
    median_90d: float,
) -> float:
    """
    Reference price integrity:
    msrpInflation = (advertisedListPrice - median90d) / median90d
    If list price is <= 10% above median: R(p) = 100
    If 10% < inflation <= 60%: R(p) = 100 - 100 * ((inflation - 0.10) / 0.50)
    If inflation > 60%: R(p) = 10
    Clamp to [10, 100].
    If no list price / MRP provided or <= 0: return neutral 50.0 (unverified MSRP).
    """
    if not advertised_list_price or advertised_list_price <= 0 or median_90d <= 0:
        return 50.0

    msrp_inflation = (advertised_list_price - median_90d) / median_90d
    if msrp_inflation <= 0.10:
        r = 100.0
    elif msrp_inflation <= 0.60:
        r = 100.0 - 100.0 * ((msrp_inflation - 0.10) / 0.50)
    else:
        r = 10.0

    return max(10.0, min(100.0, r))


# ==============================================================================
# COMPONENT 5: CONFIDENCE CALCULATION
# ==============================================================================
def compute_empirical_confidence(
    observation_days: int,
    distinct_stores: int,
) -> Tuple[float, ConfidenceLevel]:
    """
    d = number of unique active observation days
    k = number of distinct verified stores
    C = min(1.0, sqrt(d / 90)) * min(1.0, k / 3)
    """
    d = max(0, observation_days)
    k = max(0, distinct_stores)
    c = min(1.0, math.sqrt(d / 90.0)) * min(1.0, k / 3.0)
    score = round(max(0.0, min(1.0, c)), 3)

    if score >= CONFIDENCE_HIGH_THRESHOLD:
        level = ConfidenceLevel.HIGH
    elif score >= CONFIDENCE_MEDIUM_THRESHOLD:
        level = ConfidenceLevel.MEDIUM
    elif score >= CONFIDENCE_LOW_THRESHOLD:
        level = ConfidenceLevel.LOW
    else:
        level = ConfidenceLevel.NONE

    return score, level


# ==============================================================================
# SUMMARY RATIONALE BUILDER
# ==============================================================================
def build_summary_rationale(
    recommendation: DealRecommendation,
    current_price: float,
    min_90d: float,
    median_90d: float,
    q3: float,
    observation_days: int,
    distinct_stores: int,
    market_min_price: Optional[float] = None,
) -> str:
    """Build factual, non-marketing explainable rationale (Phase 11)."""
    if recommendation == DealRecommendation.INSUFFICIENT_DATA:
        return (
            f"DealFinder is still accumulating price history for this product "
            f"({observation_days} of {MIN_OBSERVATION_DAYS} required observation days across {distinct_stores} store(s)). "
            f"Not enough reliable historical observations are available to make a recommendation. "
            f"No empirical BUY/WAIT/AVOID recommendation is issued."
        )

    delta_low_pct = round(((current_price - min_90d) / min_90d) * 100, 1) if min_90d > 0 else 0.0
    delta_med_pct = round(((median_90d - current_price) / median_90d) * 100, 1) if median_90d > 0 else 0.0

    market_cmp = ""
    if market_min_price and market_min_price > 0:
        if current_price <= market_min_price:
            market_cmp = f" It is currently the lowest verified price among the {distinct_stores} checked store(s)."
        else:
            diff = round(current_price - market_min_price, 0)
            market_cmp = f" Another store offers this product for ₹{market_min_price:,.0f} (₹{diff:,.0f} less)."

    if recommendation == DealRecommendation.BUY:
        if current_price <= min_90d:
            return (
                f"Current price is ₹{current_price:,.0f}. The verified 90-day median is ₹{median_90d:,.0f} and the historical low is ₹{min_90d:,.0f}. "
                f"Current price matches or beats the historical low ({abs(delta_low_pct)}% below baseline).{market_cmp}"
            )
        return (
            f"Current price is ₹{current_price:,.0f}. The verified 90-day median is ₹{median_90d:,.0f} and the historical low is ₹{min_90d:,.0f}. "
            f"Current price is within {delta_low_pct}% of the 90-day historical low and {delta_med_pct}% below the 90-day median.{market_cmp}"
        )

    if recommendation == DealRecommendation.AVOID:
        if current_price > q3:
            return (
                f"Current price is ₹{current_price:,.0f}. The verified 90-day median is ₹{median_90d:,.0f} and 75th percentile is ₹{q3:,.0f}. "
                f"Current price is historically elevated above 75% of past observations.{market_cmp}"
            )
        return (
            f"Current price is ₹{current_price:,.0f}. The verified 90-day median is ₹{median_90d:,.0f} and historical low is ₹{min_90d:,.0f}. "
            f"Current price is uncompetitive against historical benchmarks.{market_cmp}"
        )

    # WAIT
    return (
        f"Current price is ₹{current_price:,.0f}. The verified 90-day median is ₹{median_90d:,.0f} and historical low is ₹{min_90d:,.0f}. "
        f"Current price is {delta_low_pct}% above the historical low, remaining within the typical middle pricing tier.{market_cmp}"
    )


# ==============================================================================
# MAIN EMPIRICAL ENGINE EVALUATOR
# ==============================================================================
def evaluate_empirical_deal_score(
    current_price: float,
    advertised_list_price: Optional[float] = None,
    observations: Optional[Sequence[PriceObservation]] = None,
    competitor_prices: Optional[Sequence[float]] = None,
    now: Optional[datetime] = None,
) -> EmpiricalDealScoreResult:
    """
    Statistically evaluate deal score across trailing 90 days.
    Deterministic for identical input data.
    """
    now = now or datetime.now(timezone.utc)
    cutoff_90d = now - timedelta(days=90)

    # 1. Clean & validate trailing 90-day observations
    valid_obs: List[PriceObservation] = []
    if observations:
        for obs in observations:
            if obs.price > 0 and obs.observed_at >= cutoff_90d:
                valid_obs.append(obs)

    # 2. Time-series normalized daily floor representation:
    # product + store + date -> daily observed floor price
    daily_store_floors: Dict[Tuple[str, Any], float] = {}
    unique_dates = set()
    distinct_store_ids = set()

    for obs in valid_obs:
        obs_date = obs.observed_at.date()
        unique_dates.add(obs_date)
        distinct_store_ids.add(obs.store_id)
        key = (obs.store_id, obs_date)
        if key not in daily_store_floors or obs.price < daily_store_floors[key]:
            daily_store_floors[key] = obs.price

    # Aggregate daily floor prices across all stores for distribution
    daily_floors_by_date: Dict[Any, float] = {}
    for (store_id, obs_date), floor_p in daily_store_floors.items():
        if obs_date not in daily_floors_by_date or floor_p < daily_floors_by_date[obs_date]:
            daily_floors_by_date[obs_date] = floor_p

    sample_prices = list(daily_floors_by_date.values())

    # If competitor prices are supplied, incorporate their store counts
    comp_list = [p for p in (competitor_prices or []) if p > 0]
    total_stores_count = max(len(distinct_store_ids), len(comp_list) + 1 if comp_list else 1)
    observation_days = len(unique_dates)

    # 3. Compute Confidence
    conf_score, conf_level = compute_empirical_confidence(observation_days, total_stores_count)

    # 4. Check Insufficient Data policy:
    # d < 14 OR len(sample_prices) < 5 OR confidenceScore < 0.40 => INSUFFICIENT_DATA (Building History)
    is_insufficient = (observation_days < MIN_OBSERVATION_DAYS) or (len(sample_prices) < 5) or (conf_score < MIN_CONFIDENCE_SCORE)

    # 5. Compute Distribution Stats
    min_90d, q1, median_90d, q3, max_90d = compute_distribution_stats(sample_prices)

    # 6. Component Scores
    h_score = compute_historical_position_score(current_price, median_90d, min_90d, q3)
    m_score, market_min = compute_cross_store_score(current_price, comp_list)
    r_score = compute_reference_price_integrity_score(advertised_list_price, median_90d)

    # 7. Composite Deal Score S = 0.50*H + 0.30*M + 0.20*R
    composite_raw = 0.50 * h_score + 0.30 * m_score + 0.20 * r_score
    raw_deal_score = int(round(max(0.0, min(100.0, composite_raw))))

    # 8. Verdict & Recommendation
    if is_insufficient:
        recommendation = DealRecommendation.INSUFFICIENT_DATA
        final_deal_score: Optional[int] = None
        h_pos_val: Optional[float] = None
        median_ev = None
        min_ev = None
        max_ev = None
        q1_ev = None
        q3_ev = None
        delta_vs_median = None
    else:
        final_deal_score = raw_deal_score
        h_pos_val = round(h_score, 1)
        median_ev = round(median_90d, 2) if median_90d > 0 else None
        min_ev = round(min_90d, 2) if min_90d > 0 else None
        max_ev = round(max_90d, 2) if max_90d > 0 else None
        q1_ev = round(q1, 2) if q1 > 0 else None
        q3_ev = round(q3, 2) if q3 > 0 else None
        delta_vs_median = round(((current_price - median_90d) / median_90d) * 100.0, 1) if median_90d > 0 else None

        # BUY: dealScore >= 80 AND currentPrice <= historicalMin90d * 1.03
        if final_deal_score >= DEAL_SCORE_BUY_THRESHOLD and current_price <= (min_90d * BUY_DISTANCE_FROM_MIN + EPSILON):
            recommendation = DealRecommendation.BUY
        # AVOID: dealScore < 50 OR currentPrice > Q3
        elif final_deal_score < DEAL_SCORE_AVOID_THRESHOLD or current_price > q3:
            recommendation = DealRecommendation.AVOID
        else:
            recommendation = DealRecommendation.WAIT

    evidence = EmpiricalEvidence(
        rolling_median_90d=median_ev,
        historical_min_90d=min_ev,
        historical_max_90d=max_ev,
        q1=q1_ev,
        q3=q3_ev,
        market_min_price=round(market_min, 2) if (market_min is not None and market_min > 0) else None,
        price_delta_vs_median_pct=delta_vs_median,
        observation_days=observation_days,
        distinct_stores=total_stores_count,
        required_days_threshold=MIN_OBSERVATION_DAYS,
        is_msrp_verified=bool(advertised_list_price and advertised_list_price > 0),
    )

    subscores = ComponentSubscores(
        historical_position=h_pos_val,
        cross_store_competitiveness=round(m_score, 1) if m_score is not None else None,
        reference_price_integrity=round(r_score, 1) if r_score is not None else None,
        cross_store_spread=round(m_score, 1) if m_score is not None else None,
        listing_authenticity=round(r_score, 1) if r_score is not None else None,
    )

    status_text = "Building History" if is_insufficient else "Verified"
    if is_insufficient:
        summary_rationale = (
            f"Building History: Insufficient longitudinal data (< 5 observations or < 14 days). "
            f"Not enough reliable historical observations are available to make a recommendation. "
            f"Live verification in progress. ({observation_days} of {MIN_OBSERVATION_DAYS} required observation days across {total_stores_count} store(s))."
        )
    else:
        summary_rationale = build_summary_rationale(
            recommendation=recommendation,
            current_price=current_price,
            min_90d=min_90d,
            median_90d=median_90d,
            q3=q3,
            observation_days=observation_days,
            distinct_stores=total_stores_count,
            market_min_price=market_min,
        )

    return EmpiricalDealScoreResult(
        deal_score=final_deal_score,
        recommendation=recommendation,
        confidence=conf_level,
        confidence_score=conf_score,
        subscores=subscores,
        evidence=evidence,
        summary_rationale=summary_rationale,
        status_text=status_text,
    )


# Convenience Aliases
Recommendation = DealRecommendation
compute_reference_price_integrity = compute_reference_price_integrity_score
compute_confidence_score = compute_empirical_confidence
calculate_empirical_deal_score = evaluate_empirical_deal_score
EmpiricalDealScoreEngine = evaluate_empirical_deal_score


def is_same_product_variant(a: Any, b: Any) -> bool:
    """
    Validate that two offers or spec sets represent the exact same product variant/SKU.
    Disallows comparing different storage, RAM, size, generation, condition, or bundle.
    """
    if not a or not b:
        return False

    specs_a = getattr(a, "specs", a)
    specs_b = getattr(b, "specs", b)

    brand_a = (getattr(specs_a, "brand", None) or "").lower().strip()
    brand_b = (getattr(specs_b, "brand", None) or "").lower().strip()
    if brand_a and brand_b and brand_a != brand_b:
        return False

    model_a = (getattr(specs_a, "model", None) or "").lower().strip()
    model_b = (getattr(specs_b, "model", None) or "").lower().strip()
    if model_a and model_b and model_a != model_b:
        return False

    for attr in ("storage", "ram", "color", "gpu", "screen_size"):
        val_a = getattr(specs_a, attr, None)
        val_b = getattr(specs_b, attr, None)
        if val_a and val_b:
            if str(val_a).lower().strip() != str(val_b).lower().strip():
                return False

    # Condition: compare with default "new"
    cond_a = (getattr(specs_a, "condition", None) or "new").lower().strip()
    cond_b = (getattr(specs_b, "condition", None) or "new").lower().strip()
    if cond_a != cond_b:
        return False

    return True




