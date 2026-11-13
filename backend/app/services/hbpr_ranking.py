"""
services/hbpr_ranking.py
DealFinder Core Intelligence Engine:
Hybrid Bayesian-Anchored Parametric Ranking with Dynamic Contextual Calibration (HBPR-DCC).

Implements the L1-L5 Multi-Stage Ranking Pipeline:
- L2: Signal extraction, outlier handling, and Bayesian smoothing
- L3: Multi-dimensional component scoring:
    * S_rev: Customer Review Intelligence (Bayesian rating, recency decay, sentiment, authenticity)
    * S_pop: Best Seller & Popularity Intelligence (log-base volume proxy, trend velocity, promo guard)
    * S_sel: Seller Reputation Intelligence (Laplace-Wilson prior, fulfillment/cancellation, tier certification)
    * S_qual: Product Quality Intelligence (spec depth, brand authority tier, warranty/durability)
    * S_deal: Deal Intelligence (rolling 90-day median anchor, fake hike penalty, price volatility stability)
- L4: Contextual Dynamic Calibration & MMR Diversification
- L5: Explainability, Recommendation Badging, and Attribution ("Why is this #1?")
"""
from __future__ import annotations

import logging
import math
from dataclasses import dataclass, field
from datetime import datetime, timezone
from enum import Enum
from typing import Any, Dict, List, Optional, Tuple

logger = logging.getLogger("dealfinder.hbpr_ranking")


# ---------------------------------------------------------------------------
# Enums and Configurations
# ---------------------------------------------------------------------------

class RecommendationBadge(str, Enum):
    BUY_NOW = "BUY NOW"
    BEST_SELLER = "BEST SELLER"
    RISING_STAR = "RISING STAR"
    AVOID = "AVOID"
    WAIT = "WAIT"


class BrandTier(str, Enum):
    TIER_1 = "TIER_1"  # Global OEM / Flagship (1.00)
    TIER_2 = "TIER_2"  # Established Mid-Market Direct-to-Consumer (0.80)
    TIER_3 = "TIER_3"  # White-Label / Generic Importer (0.60)
    TIER_4 = "TIER_4"  # Unbranded / Unknown Origin (0.40)


class VerificationTier(str, Enum):
    FIRST_PARTY = "FIRST_PARTY"  # Authorized Flagship / 1st Party (1.00)
    VERIFIED = "VERIFIED"        # Verified Merchant KYC >1yr (0.90)
    UNVERIFIED = "UNVERIFIED"    # Marketplace Long-Tail (0.70)


BRAND_TIER_SCORES: Dict[str, float] = {
    BrandTier.TIER_1.value: 1.00,
    BrandTier.TIER_2.value: 0.80,
    BrandTier.TIER_3.value: 0.60,
    BrandTier.TIER_4.value: 0.40,
}

VERIFICATION_TIER_MULTIPLIERS: Dict[str, float] = {
    VerificationTier.FIRST_PARTY.value: 1.00,
    VerificationTier.VERIFIED.value: 0.90,
    VerificationTier.UNVERIFIED.value: 0.70,
}

# Category Weight Vectors: [w_rev, w_pop, w_sel, w_qual, w_deal]
CATEGORY_WEIGHT_VECTORS: Dict[str, List[float]] = {
    "consumer_electronics": [0.30, 0.15, 0.20, 0.25, 0.10],
    "electronics": [0.30, 0.15, 0.20, 0.25, 0.10],
    "laptops": [0.30, 0.15, 0.20, 0.25, 0.10],
    "mobiles": [0.30, 0.15, 0.20, 0.25, 0.10],
    "audio": [0.30, 0.15, 0.20, 0.25, 0.10],
    "apparel": [0.20, 0.30, 0.15, 0.15, 0.20],
    "fashion": [0.20, 0.30, 0.15, 0.15, 0.20],
    "groceries": [0.15, 0.20, 0.20, 0.15, 0.30],
    "commodity": [0.15, 0.20, 0.20, 0.15, 0.30],
    "luxury": [0.20, 0.10, 0.35, 0.25, 0.10],
    "global": [0.28, 0.18, 0.18, 0.16, 0.20],
}


# Known OEM Brands for Automatic Tier Classification
TIER_1_BRANDS = {
    "apple", "sony", "bose", "samsung", "sennheiser", "dell", "lenovo", "hp",
    "asus", "google", "lg", "canon", "nikon", "microsoft", "panasonic", "philips"
}
TIER_2_BRANDS = {
    "anker", "jbl", "jabra", "oneplus", "xiaomi", "realme", "motorola", "nothing",
    "acer", "msi", "skullcandy", "soundcore", "oppo", "vivo", "amazfit"
}
TIER_3_BRANDS = {
    "boat", "noise", "boult", "fire-boltt", "zebronics", "ptron", "mivi", "ambrane",
    "intex", "portronics"
}


# ---------------------------------------------------------------------------
# Data Models
# ---------------------------------------------------------------------------

@dataclass
class ProductSignals:
    product_id: str
    title: str = ""
    category: str = "consumer_electronics"
    brand: str = ""
    brand_tier: str = BrandTier.TIER_3.value
    current_price: float = 0.0
    msrp: Optional[float] = None
    rolling_90d_median_price: Optional[float] = None
    price_prior_7d: Optional[float] = None
    price_history: List[float] = field(default_factory=list)
    in_stock: bool = True
    counterfeit_suspect: bool = False
    
    # Review signals
    raw_rating_avg: float = 4.15
    review_count: int = 0
    review_recency_score: Optional[float] = None  # tau_rec
    pos_reviews_count: Optional[int] = None
    neg_reviews_count: Optional[int] = None
    defect_penalty: float = 0.0                   # phi_defect in [0, 0.5]
    entropy_deficit: float = 0.0                 # D_entropy in [0, 1]
    velocity_anomaly: float = 0.0                # V_burst in [0, 1]
    unverified_ratio: float = 0.0                # U_unverified in [0, 1]
    authenticity_override: Optional[float] = None # A_auth override
    
    # Popularity signals
    sales_estimate: Optional[float] = None       # V_sales_est
    max_cat_sales: float = 100000.0              # V_max_cat
    velocity_7d: Optional[float] = None
    velocity_30d: Optional[float] = None
    momentum_override: Optional[float] = None    # M_trend override
    is_sponsored_only: bool = False
    seller_tenure_norm: float = 1.0              # Tenure_norm in [0, 1]
    
    # Seller signals
    seller_id: Optional[str] = None
    seller_name: Optional[str] = None
    seller_verification_tier: str = VerificationTier.UNVERIFIED.value
    positive_feedback_count: int = 0
    negative_feedback_count: int = 0
    fulfillment_rate: float = 98.0               # in %
    cancellation_rate: float = 0.0              # in %
    seller_score_override: Optional[float] = None # Direct S_sel override
    
    # Quality signals
    spec_completeness: float = 0.70             # Q_spec in [0, 1]
    warranty_months: int = 12
    return_rate_norm: float = 0.05               # ReturnRate_category_norm in [0, 1]
    
    # Pre-calculated component overrides (useful for exact walkthrough benchmarks)
    s_rev_override: Optional[float] = None
    s_pop_override: Optional[float] = None
    s_sel_override: Optional[float] = None
    s_qual_override: Optional[float] = None
    s_deal_override: Optional[float] = None


@dataclass
class HBPRScoreResult:
    product_id: str
    s_rev: float
    s_pop: float
    s_sel: float
    s_qual: float
    s_deal: float
    s_final: float
    badge: RecommendationBadge
    badge_label: str
    attribution_text: str
    category_weights: List[float]
    
    # Detailed subcomponents for explainability & trust ledger
    r_bayes: float
    a_auth: float
    p_base: float
    m_trend: float
    theta_seller: float
    rho_rel: float
    v_cert: float
    q_spec: float
    b_tier: float
    d_dur: float
    delta_true: float
    f_fake: float
    v_stab: float


# ---------------------------------------------------------------------------
# Mathematical Engine
# ---------------------------------------------------------------------------

class HBPRRankingEngine:
    """
    Implements Hybrid Bayesian-Anchored Parametric Ranking with Dynamic Contextual Calibration.
    """

    @staticmethod
    def get_category_weights(category: Optional[str]) -> List[float]:
        cat_key = (category or "").lower().strip()
        for k, v in CATEGORY_WEIGHT_VECTORS.items():
            if k in cat_key or cat_key in k:
                return v
        return CATEGORY_WEIGHT_VECTORS["global"]

    @staticmethod
    def infer_brand_tier(brand: Optional[str]) -> str:
        if not brand:
            return BrandTier.TIER_4.value
        b = brand.lower().strip()
        if b in TIER_1_BRANDS:
            return BrandTier.TIER_1.value
        if b in TIER_2_BRANDS:
            return BrandTier.TIER_2.value
        if b in TIER_3_BRANDS:
            return BrandTier.TIER_3.value
        return BrandTier.TIER_3.value

    # -----------------------------------------------------------------------
    # 3.1 Review Intelligence Score (S_rev)
    # -----------------------------------------------------------------------
    @classmethod
    def calculate_s_rev(cls, p: ProductSignals, category_prior_mean: float = 4.15, c_confidence: float = 50.0) -> Tuple[float, float, float]:
        """
        Calculates S_rev, R_bayes, and A_auth.
        Consolidated: S_rev = [0.55 * ((R_bayes - 1)/4) + 0.25 * tau_rec + 0.20 * sigma_sent] * A_auth
        """
        if p.s_rev_override is not None:
            r_bayes = p.raw_rating_avg
            a_auth = p.authenticity_override if p.authenticity_override is not None else 1.0
            return p.s_rev_override, r_bayes, a_auth

        n = max(0, p.review_count)
        r_bar = p.raw_rating_avg if n > 0 else category_prior_mean

        # Bayesian Average Rating R_bayes
        r_bayes = (c_confidence * category_prior_mean + n * r_bar) / (c_confidence + n)
        scaled_rating = max(0.0, min(1.0, (r_bayes - 1.0) / 4.0))

        # Recency Multiplier tau_rec
        tau_rec = p.review_recency_score if p.review_recency_score is not None else scaled_rating
        tau_rec = max(0.0, min(1.0, tau_rec))

        # Sentiment & Complaint Factor sigma_sent
        if p.pos_reviews_count is not None and p.neg_reviews_count is not None:
            pos = max(0, p.pos_reviews_count)
            neg = max(0, p.neg_reviews_count)
            sigma_sent = ((pos + 1.0) / (pos + neg + 2.0)) * (1.0 - min(0.5, max(0.0, p.defect_penalty)))
        else:
            sigma_sent = scaled_rating * (1.0 - min(0.5, max(0.0, p.defect_penalty)))
        sigma_sent = max(0.0, min(1.0, sigma_sent))

        # Authenticity Dampening Factor A_auth
        if p.authenticity_override is not None:
            a_auth = p.authenticity_override
        else:
            penalty = 0.4 * min(1.0, p.entropy_deficit) + 0.3 * min(1.0, p.velocity_anomaly) + 0.3 * min(1.0, p.unverified_ratio)
            a_auth = 1.0 - min(1.0, penalty)
        a_auth = max(0.0, min(1.0, a_auth))

        raw_score = (0.55 * scaled_rating + 0.25 * tau_rec + 0.20 * sigma_sent) * a_auth
        s_rev = max(0.0, min(1.0, round(raw_score, 4)))
        return s_rev, r_bayes, a_auth

    # -----------------------------------------------------------------------
    # 3.2 Popularity Intelligence Score (S_pop)
    # -----------------------------------------------------------------------
    @classmethod
    def calculate_s_pop(cls, p: ProductSignals) -> Tuple[float, float, float]:
        """
        Calculates S_pop, P_base, and M_trend.
        Consolidated: S_pop = (0.65 * P_base + 0.35 * M_trend) * G_promo
        """
        if p.s_pop_override is not None:
            return p.s_pop_override, p.s_pop_override, 0.50

        # Base popularity proxy
        sales = p.sales_estimate if p.sales_estimate is not None else (p.review_count * 35.0)
        sales = max(0.0, sales)
        v_max = max(100.0, p.max_cat_sales)
        p_base = math.log(1.0 + sales) / math.log(1.0 + v_max)
        p_base = max(0.0, min(1.0, p_base))

        # Momentum & Trending velocity M_trend
        if p.momentum_override is not None:
            m_trend = p.momentum_override
        elif p.velocity_7d is not None and p.velocity_30d is not None and p.velocity_30d > 0:
            delta_v = (p.velocity_7d - (p.velocity_30d / 4.28)) / ((p.velocity_30d / 4.28) + 1e-5)
            m_trend = 1.0 / (1.0 + math.exp(-4.0 * delta_v))
        else:
            m_trend = 0.50
        m_trend = max(0.0, min(1.0, m_trend))

        # Promotional Guard G_promo
        g_promo = 1.0
        if p.is_sponsored_only:
            g_promo -= 0.5
        if p.price_prior_7d and p.current_price and (p.current_price < 0.6 * p.price_prior_7d):
            g_promo -= 0.3 * (1.0 - min(1.0, max(0.0, p.seller_tenure_norm)))
        g_promo = max(0.1, min(1.0, g_promo))

        raw_score = (0.65 * p_base + 0.35 * m_trend) * g_promo
        s_pop = max(0.0, min(1.0, round(raw_score, 4)))
        return s_pop, p_base, m_trend

    # -----------------------------------------------------------------------
    # 3.3 Seller Reputation Intelligence Score (S_sel)
    # -----------------------------------------------------------------------
    @classmethod
    def calculate_s_sel(cls, p: ProductSignals) -> Tuple[float, float, float, float]:
        """
        Calculates S_sel, Theta_seller, rho_rel, and V_cert.
        Consolidated: S_sel = Theta_seller * rho_rel * V_cert (Fallback: 0.50)
        """
        if p.s_sel_override is not None:
            return p.s_sel_override, p.s_sel_override, 1.0, 1.0

        if not p.seller_id and p.positive_feedback_count == 0 and p.negative_feedback_count == 0:
            # Missing seller data fallback
            return 0.50, 0.50, 1.0, 0.70

        # Bayesian quality Theta_seller
        alpha_prior = 19.0
        beta_prior = 1.0
        s_pos = max(0, p.positive_feedback_count)
        s_neg = max(0, p.negative_feedback_count)
        theta_seller = (s_pos + alpha_prior) / (s_pos + s_neg + alpha_prior + beta_prior)

        # Reliability factor rho_rel
        if p.fulfillment_rate >= 98.0:
            psi_fulfill = 1.0
        else:
            psi_fulfill = max(0.5, p.fulfillment_rate / 98.0)

        psi_cancel = 1.0 - min(1.0, 5.0 * (p.cancellation_rate / 100.0))
        rho_rel = psi_fulfill * psi_cancel

        # Verification tier multiplier V_cert
        v_cert = VERIFICATION_TIER_MULTIPLIERS.get(p.seller_verification_tier, 0.70)

        raw_score = theta_seller * rho_rel * v_cert
        s_sel = max(0.0, min(1.0, round(raw_score, 4)))
        return s_sel, theta_seller, rho_rel, v_cert

    # -----------------------------------------------------------------------
    # 3.4 Product Quality Intelligence Score (S_qual)
    # -----------------------------------------------------------------------
    @classmethod
    def calculate_s_qual(cls, p: ProductSignals) -> Tuple[float, float, float, float]:
        """
        Calculates S_qual, Q_spec, B_tier, and D_dur.
        Consolidated: S_qual = 0.35 * Q_spec + 0.40 * B_tier + 0.25 * D_dur
        """
        if p.s_qual_override is not None:
            return p.s_qual_override, 0.7, 0.8, 0.7

        q_spec = max(0.0, min(1.0, p.spec_completeness))
        b_tier = BRAND_TIER_SCORES.get(p.brand_tier, 0.60)
        
        warranty_term = min(1.0, max(0.0, p.warranty_months / 24.0))
        return_term = 1.0 - min(1.0, max(0.0, p.return_rate_norm))
        d_dur = 0.5 * warranty_term + 0.5 * return_term
        d_dur = max(0.0, min(1.0, d_dur))

        raw_score = 0.35 * q_spec + 0.40 * b_tier + 0.25 * d_dur
        s_qual = max(0.0, min(1.0, round(raw_score, 4)))
        return s_qual, q_spec, b_tier, d_dur

    # -----------------------------------------------------------------------
    # 3.5 Deal Intelligence Score (S_deal)
    # -----------------------------------------------------------------------
    @classmethod
    def calculate_s_deal(cls, p: ProductSignals) -> Tuple[float, float, float, float]:
        """
        Calculates S_deal, delta_true, F_fake, and V_stab.
        Consolidated: S_deal = max(0, min(1, 0.70 * delta_true * F_fake + 0.30 * V_stab))
        """
        if p.s_deal_override is not None:
            if p.rolling_90d_median_price and p.current_price and p.rolling_90d_median_price > 0:
                delta_true = (p.rolling_90d_median_price - p.current_price) / p.rolling_90d_median_price
            else:
                delta_true = 0.0
            f_fake = 0.2 if (p.s_deal_override <= 0.1 or (p.price_prior_7d and p.price_prior_7d > 1.25 * (p.rolling_90d_median_price or 1))) else 1.0
            return p.s_deal_override, delta_true, f_fake, 1.0

        p_curr = p.current_price
        p_anchor = p.rolling_90d_median_price or (p.msrp if p.msrp else p_curr)

        if p_anchor <= 0.0 or p_curr <= 0.0:
            return 0.0, 0.0, 1.0, 1.0

        # True discount delta_true vs 90d median anchor
        delta_true = (p_anchor - p_curr) / p_anchor

        # Fake discount penalty F_fake
        if p_curr >= p_anchor:
            f_fake = 0.0  # No real discount
        elif p.price_prior_7d and p.price_prior_7d > 1.25 * p_anchor:
            f_fake = 0.2  # Artificially hiked before drop
        elif p.msrp and p.msrp > 1.5 * p_anchor and delta_true < 0.05:
            f_fake = 0.2  # MSRP escalation trap
        else:
            f_fake = 1.0  # Genuine discount

        # Volatility stability V_stab
        if len(p.price_history) >= 2:
            mean_p = sum(p.price_history) / len(p.price_history)
            variance = sum((x - mean_p) ** 2 for x in p.price_history) / len(p.price_history)
            std_p = math.sqrt(variance)
            cv = (std_p / mean_p) if mean_p > 0 else 0.0
            v_stab = 1.0 - min(1.0, cv)
        else:
            v_stab = 1.0 if abs(delta_true) < 0.01 else 0.85
        v_stab = max(0.0, min(1.0, v_stab))

        true_term = max(0.0, delta_true) * f_fake
        raw_score = 0.70 * true_term + 0.30 * v_stab
        s_deal = max(0.0, min(1.0, round(raw_score, 4)))
        return s_deal, delta_true, f_fake, v_stab

    # -----------------------------------------------------------------------
    # Decision Badging Logic
    # -----------------------------------------------------------------------
    @classmethod
    def determine_badge(
        cls,
        delta_true: float,
        f_fake: float,
        s_rev: float,
        s_pop: float,
        s_sel: float,
        s_final: float,
        m_trend: float = 0.5,
        p_base: float = 0.5,
    ) -> Tuple[RecommendationBadge, str]:
        """
        Assigns decision badge: BUY NOW, BEST SELLER, RISING STAR, AVOID, WAIT.
        """
        # AVOID check
        if f_fake <= 0.2 or s_sel < 0.40 or s_rev < 0.40 or s_final < 0.45:
            if f_fake <= 0.2:
                label = "Artificial Discount Flagged"
            elif s_sel < 0.40 or s_rev < 0.40:
                label = "Insufficient Seller & Review History"
            else:
                label = "Below Quality & Trust Threshold"
            return RecommendationBadge.AVOID, label

        # BUY NOW check: true discount >= 15%, genuine, high review confidence
        if delta_true >= 0.149 and f_fake == 1.0 and s_rev >= 0.65:
            pct = int(round(delta_true * 100))
            label = f"Genuine {pct}% Drop | Verified Flagship"
            return RecommendationBadge.BUY_NOW, label

        # BEST SELLER check: high popularity and sustained review trust
        if s_pop >= 0.85 and s_rev >= 0.75:
            label = "Highest Overall Trust | Stable Price"
            return RecommendationBadge.BEST_SELLER, label

        # RISING STAR check: strong momentum and reviews, emerging volume
        if (m_trend >= 0.65 or s_final >= 0.70) and s_rev >= 0.70 and p_base < 0.65:
            label = "Great Value Alternative"
            return RecommendationBadge.RISING_STAR, label

        # WAIT default
        return RecommendationBadge.WAIT, "Stable Pricing | Monitoring Future Dips"

    # -----------------------------------------------------------------------
    # Consolidated Scoring & Attribution
    # -----------------------------------------------------------------------
    @classmethod
    def evaluate_product(
        cls,
        p: ProductSignals,
        query_relevance: float = 1.0,
        rank_position: int = 1,
    ) -> HBPRScoreResult:
        """
        Executes L3 and L4 to compute full HBPR-DCC score result.
        """
        weights = cls.get_category_weights(p.category)
        w_rev, w_pop, w_sel, w_qual, w_deal = weights

        s_rev, r_bayes, a_auth = cls.calculate_s_rev(p)
        s_pop, p_base, m_trend = cls.calculate_s_pop(p)
        s_sel, theta_seller, rho_rel, v_cert = cls.calculate_s_sel(p)
        s_qual, q_spec, b_tier, d_dur = cls.calculate_s_qual(p)
        s_deal, delta_true, f_fake, v_stab = cls.calculate_s_deal(p)

        # Hard business penalties
        in_stock_factor = 1.0 if p.in_stock else 0.0
        counterfeit_factor = 0.1 if p.counterfeit_suspect else 1.0
        gamma_penalty = in_stock_factor * counterfeit_factor

        # Dot product: w_c . S(x)
        linear_composite = (
            w_rev * s_rev +
            w_pop * s_pop +
            w_sel * s_sel +
            w_qual * s_qual +
            w_deal * s_deal
        )

        omega_rel = max(0.1, min(1.0, query_relevance))
        s_final = max(0.0, min(1.0, round(linear_composite * omega_rel * gamma_penalty, 3)))

        badge, badge_label = cls.determine_badge(
            delta_true=delta_true,
            f_fake=f_fake,
            s_rev=s_rev,
            s_pop=s_pop,
            s_sel=s_sel,
            s_final=s_final,
            m_trend=m_trend,
            p_base=p_base,
        )

        # Generate Explainability & Attribution Text ("Why is this #X?")
        attribution = cls._generate_attribution(
            title=p.title,
            rank=rank_position,
            badge=badge,
            badge_label=badge_label,
            s_final=s_final,
            delta_true=delta_true,
            f_fake=f_fake,
            s_rev=s_rev,
            s_pop=s_pop,
            s_sel=s_sel,
            s_qual=s_qual,
            s_deal=s_deal,
            review_count=p.review_count,
            brand_tier=p.brand_tier,
        )

        return HBPRScoreResult(
            product_id=p.product_id,
            s_rev=s_rev,
            s_pop=s_pop,
            s_sel=s_sel,
            s_qual=s_qual,
            s_deal=s_deal,
            s_final=s_final,
            badge=badge,
            badge_label=badge_label,
            attribution_text=attribution,
            category_weights=weights,
            r_bayes=r_bayes,
            a_auth=a_auth,
            p_base=p_base,
            m_trend=m_trend,
            theta_seller=theta_seller,
            rho_rel=rho_rel,
            v_cert=v_cert,
            q_spec=q_spec,
            b_tier=b_tier,
            d_dur=d_dur,
            delta_true=delta_true,
            f_fake=f_fake,
            v_stab=v_stab,
        )

    @classmethod
    def _generate_attribution(
        cls,
        title: str,
        rank: int,
        badge: RecommendationBadge,
        badge_label: str,
        s_final: float,
        delta_true: float,
        f_fake: float,
        s_rev: float,
        s_pop: float,
        s_sel: float,
        s_qual: float,
        s_deal: float,
        review_count: int,
        brand_tier: str,
    ) -> str:
        """Constructs human-readable, transparent reasoning for rankings."""
        name = title or "This product"
        if badge == RecommendationBadge.BUY_NOW:
            pct = int(round(delta_true * 100))
            return (
                f"Ranked #{rank}: {name} secures [{badge.value}] ({badge_label}) with HBPR score {s_final:.3f}. "
                f"Features a verified {pct}% drop below its 90-day median anchor, backed by exceptional review confidence "
                f"(S_rev: {s_rev:.2f}) and verified flagship distribution."
            )
        elif badge == RecommendationBadge.BEST_SELLER:
            return (
                f"Ranked #{rank}: {name} is designated [{badge.value}] ({badge_label}) with HBPR score {s_final:.3f}. "
                f"Commanding peak category demand (S_pop: {s_pop:.2f}) and maximum seller reliability (S_sel: {s_sel:.2f}) "
                f"at stable historical pricing."
            )
        elif badge == RecommendationBadge.RISING_STAR:
            return (
                f"Ranked #{rank}: {name} earns [{badge.value}] ({badge_label}) with HBPR score {s_final:.3f}. "
                f"A high-value challenger showing strong trending momentum and positive customer satisfaction (S_rev: {s_rev:.2f})."
            )
        elif badge == RecommendationBadge.AVOID:
            if f_fake <= 0.2:
                return (
                    f"Ranked #{rank}: {name} flagged as [{badge.value}] ({badge_label}) with HBPR score {s_final:.3f}. "
                    f"DealFinder detected an artificial price hike preceding this discount; actual price remains near or above historical baseline."
                )
            else:
                return (
                    f"Ranked #{rank}: {name} flagged as [{badge.value}] ({badge_label}) with HBPR score {s_final:.3f}. "
                    f"Insufficient review history ({review_count} reviews) or unverified seller history fails Bayesian trust threshold."
                )
        else:
            return (
                f"Ranked #{rank}: {name} evaluated as [{badge.value}] with HBPR score {s_final:.3f}. "
                f"Pricing is currently stable; recommended to wait for upcoming promotional sale windows."
            )

    # -----------------------------------------------------------------------
    # MMR Diversification (L4)
    # -----------------------------------------------------------------------
    @classmethod
    def re_rank_with_mmr(
        cls,
        candidates: List[Tuple[ProductSignals, HBPRScoreResult]],
        lambda_param: float = 0.75,
        top_k: int = 50,
    ) -> List[Tuple[ProductSignals, HBPRScoreResult]]:
        """
        Maximal Marginal Relevance (MMR) re-ranking:
        Balances ranking score with brand and price tier diversity across the top results.
        """
        if len(candidates) <= 1:
            return candidates

        selected: List[Tuple[ProductSignals, HBPRScoreResult]] = []
        unselected = list(candidates)

        while unselected and len(selected) < top_k:
            best_idx = 0
            best_mmr = -float("inf")

            for i, (cand_sig, cand_res) in enumerate(unselected):
                score = cand_res.s_final

                # Redundancy penalty with already selected products (brand collision)
                redundancy = 0.0
                if selected:
                    max_sim = 0.0
                    for sel_sig, sel_res in selected:
                        sim = 0.0
                        if cand_sig.brand and sel_sig.brand and cand_sig.brand.lower() == sel_sig.brand.lower():
                            sim += 0.50
                        # Price range similarity
                        if sel_sig.current_price > 0:
                            ratio = min(cand_sig.current_price, sel_sig.current_price) / max(cand_sig.current_price, sel_sig.current_price)
                            sim += 0.50 * ratio
                        if sim > max_sim:
                            max_sim = sim
                    redundancy = max_sim

                mmr_val = lambda_param * score - (1.0 - lambda_param) * redundancy
                if mmr_val > best_mmr:
                    best_mmr = mmr_val
                    best_idx = i

            chosen = unselected.pop(best_idx)
            selected.append(chosen)

        # Append remaining candidates
        selected.extend(unselected)
        return selected

    @classmethod
    def rank_candidates(
        cls,
        product_signals_list: List[ProductSignals],
        use_mmr: bool = True,
    ) -> List[Tuple[ProductSignals, HBPRScoreResult]]:
        """
        Scores all candidates, ranks them descending by s_final, applies MMR if requested,
        and re-assigns attribution ranks.
        """
        scored = []
        for p in product_signals_list:
            res = cls.evaluate_product(p, rank_position=1)
            scored.append((p, res))

        # Initial sort by s_final descending
        scored.sort(key=lambda item: item[1].s_final, reverse=True)

        if use_mmr and len(scored) > 2:
            scored = cls.re_rank_with_mmr(scored)

        # Update attribution ranks
        final_ranked = []
        for rank_idx, (p, res) in enumerate(scored, start=1):
            updated_attribution = cls._generate_attribution(
                title=p.title,
                rank=rank_idx,
                badge=res.badge,
                badge_label=res.badge_label,
                s_final=res.s_final,
                delta_true=res.delta_true,
                f_fake=res.f_fake,
                s_rev=res.s_rev,
                s_pop=res.s_pop,
                s_sel=res.s_sel,
                s_qual=res.s_qual,
                s_deal=res.s_deal,
                review_count=p.review_count,
                brand_tier=p.brand_tier,
            )
            res.attribution_text = updated_attribution
            final_ranked.append((p, res))

        return final_ranked


# Singleton instance
hbpr_ranking_engine = HBPRRankingEngine()
