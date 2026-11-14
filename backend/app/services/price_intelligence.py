"""
services/price_intelligence.py
Price Trap Detector & Historical Price Intelligence System.

Computes robust historical rolling averages, trimmed baselines, and evaluates
six suspicious pricing patterns (evidence-based rules) to produce an explainable
Deal Score (0-100) and Confidence Level.
"""
from __future__ import annotations

import json
import logging
import math
import sqlite3
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List, Optional, Tuple

logger = logging.getLogger("dealfinder.price_intelligence")


def parse_datetime(dt_val: Any) -> datetime:
    """Parse various datetime representations into UTC datetime."""
    if isinstance(dt_val, datetime):
        if dt_val.tzinfo is None:
            return dt_val.replace(tzinfo=timezone.utc)
        return dt_val.astimezone(timezone.utc)
    if isinstance(dt_val, str):
        cleaned = dt_val.strip().replace("Z", "+00:00")
        try:
            dt = datetime.fromisoformat(cleaned)
            if dt.tzinfo is None:
                return dt.replace(tzinfo=timezone.utc)
            return dt.astimezone(timezone.utc)
        except Exception:
            for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%d"):
                try:
                    dt = datetime.strptime(cleaned[:19], fmt)
                    return dt.replace(tzinfo=timezone.utc)
                except Exception:
                    continue
    return datetime.now(timezone.utc)


def compute_median(values: List[float]) -> float:
    """Compute mathematical median of float list."""
    if not values:
        return 0.0
    sorted_v = sorted(values)
    n = len(sorted_v)
    mid = n // 2
    if n % 2 == 1:
        return float(sorted_v[mid])
    return float((sorted_v[mid - 1] + sorted_v[mid]) / 2.0)


def compute_mean(values: List[float]) -> float:
    """Compute arithmetic mean of float list."""
    if not values:
        return 0.0
    return float(sum(values) / len(values))


def compute_std(values: List[float], mean_val: Optional[float] = None) -> float:
    """Compute sample standard deviation."""
    if len(values) < 2:
        return 0.0
    m = mean_val if mean_val is not None else compute_mean(values)
    variance = sum((x - m) ** 2 for x in values) / (len(values) - 1)
    return float(math.sqrt(variance))


class PriceIntelligenceEngine:
    """Core analytical intelligence engine for price trap detection."""

    def __init__(self, db_conn_fn=None):
        if db_conn_fn is None:
            from .. import db
            self.get_conn = db.get_conn
        else:
            self.get_conn = db_conn_fn

    def get_price_history_for_product(
        self,
        product_id: str,
        days: int = 180,
        marketplace_slug: Optional[str] = None,
        conn: Optional[sqlite3.Connection] = None,
    ) -> List[Dict[str, Any]]:
        """Fetch historical price points for a product."""
        manage_conn = False
        if conn is None:
            conn = self.get_conn()
            manage_conn = True
        try:
            cutoff_iso = (datetime.now(timezone.utc) - timedelta(days=days)).isoformat()
            query = """
                SELECT 
                    ph.id,
                    ph.observed_at,
                    COALESCE(ph.selling_price, ph.price) as selling_price,
                    ph.mrp,
                    COALESCE(ph.shipping_charge, 0.0) as shipping_charge,
                    COALESCE(ph.coupon_discount, 0.0) as coupon_discount,
                    (COALESCE(ph.selling_price, ph.price) + COALESCE(ph.shipping_charge, 0.0) - COALESCE(ph.coupon_discount, 0.0)) as effective_price,
                    COALESCE(ph.in_stock, 1) as in_stock,
                    m.slug as marketplace_slug,
                    m.name as marketplace_name,
                    pp.external_id,
                    pp.id as product_price_id
                FROM price_history ph
                LEFT JOIN product_prices pp ON ph.product_price_id = pp.id
                LEFT JOIN marketplaces m ON (ph.marketplace_id = m.id OR pp.marketplace_id = m.id)
                WHERE (ph.product_id = ? OR pp.product_id = ?)
                  AND ph.observed_at >= ?
            """
            params: List[Any] = [str(product_id), str(product_id), cutoff_iso]
            if marketplace_slug and marketplace_slug.lower() != "all":
                query += " AND m.slug = ?"
                params.append(marketplace_slug.lower())
            query += " ORDER BY ph.observed_at ASC"

            rows = conn.execute(query, params).fetchall()
            return [dict(r) for r in rows]
        finally:
            if manage_conn:
                conn.close()

    def evaluate_observations(
        self,
        observations: List[Dict[str, Any]],
        current_mrp_override: Optional[float] = None,
        category_stats: Optional[Dict[str, Any]] = None,
        cross_marketplace_prices: Optional[List[float]] = None,
        product_id: Optional[str] = None,
        product_title: Optional[str] = None,
        store_name: Optional[str] = None,
        seller_name: Optional[str] = None,
        sibling_variants: Optional[List[Dict[str, Any]]] = None,
        cross_store_offers: Optional[List[Dict[str, Any]]] = None,
        bank_offers: Optional[List[Dict[str, Any]]] = None,
        coupons: Optional[List[Dict[str, Any]]] = None,
        exchange_bonus: float = 0.0,
        no_cost_emi: bool = False,
        user_profile: Optional[Dict[str, Any]] = None,
        days_to_major_sale: int = 45,
    ) -> Dict[str, Any]:
        """
        Evaluate historical observations of a single listing/variant.
        
        observations: list of dicts with:
          - observed_at: str or datetime
          - selling_price: float
          - mrp: Optional[float]
          - shipping_charge: Optional[float]
          - coupon_discount: Optional[float]
          - in_stock: Optional[bool]
        """
        if not observations:
            return {
                "deal_score": 50,
                "deal_classification": "Insufficient Historical Data",
                "confidence": {
                    "level": "LOW",
                    "score": 0.0,
                    "observation_count": 0,
                    "history_span_days": 0,
                    "explanation": "No historical price observations recorded yet."
                },
                "metrics": {
                    "current_selling_price": 0.0,
                    "current_mrp": current_mrp_override,
                    "avg_7d": None,
                    "avg_30d": None,
                    "avg_90d": None,
                    "avg_180d": None,
                    "historical_min": 0.0,
                    "historical_max": 0.0,
                    "median_price": 0.0,
                    "advertised_discount_pct": 0.0,
                    "true_discount_vs_median_pct": 0.0,
                    "true_discount_vs_90d_pct": None,
                },
                "trap_flags": [],
                "score_breakdown": {
                    "baseline_savings_points": 0,
                    "historical_range_points": 0,
                    "authenticity_adjustment_points": 0,
                    "cross_marketplace_points": 0,
                }
            }

        # 1. Normalize and sort observations chronologically
        norm_obs: List[Dict[str, Any]] = []
        for o in observations:
            dt = parse_datetime(o["observed_at"])
            sp = float(o.get("selling_price") or o.get("price") or 0.0)
            mrp_val = float(o["mrp"]) if o.get("mrp") is not None else None
            ship = float(o.get("shipping_charge") or 0.0)
            coup = float(o.get("coupon_discount") or 0.0)
            eff = sp + ship - coup
            norm_obs.append({
                "dt": dt,
                "selling_price": sp,
                "mrp": mrp_val,
                "shipping_charge": ship,
                "coupon_discount": coup,
                "effective_price": eff,
                "in_stock": bool(o.get("in_stock", True)),
                "seller_rating": o.get("seller_rating"),
            })

        norm_obs.sort(key=lambda x: x["dt"])
        now_dt = norm_obs[-1]["dt"]
        latest = norm_obs[-1]
        p_now = latest["selling_price"]
        m_now = current_mrp_override if current_mrp_override is not None else (latest["mrp"] or p_now)
        if m_now < p_now:
            m_now = p_now

        n_obs = len(norm_obs)
        earliest_dt = norm_obs[0]["dt"]
        span_days = max(1, (now_dt - earliest_dt).days)
        raw_age_hours = (datetime.now(timezone.utc) - now_dt).total_seconds() / 3600.0
        # If observations come from a historical batch/scenario (> 7 days old), evaluate recency at snapshot time
        hours_since_last = 0.0 if raw_age_hours > 168.0 else max(0.0, raw_age_hours)

        # 2. Daily resampling for non-skewed time windows
        # Map each calendar date to median price of that day
        daily_prices: Dict[str, List[float]] = {}
        daily_mrps: Dict[str, List[float]] = {}
        for o in norm_obs:
            d_str = o["dt"].strftime("%Y-%m-%d")
            daily_prices.setdefault(d_str, []).append(o["selling_price"])
            if o["mrp"] is not None:
                daily_mrps.setdefault(d_str, []).append(o["mrp"])

        all_selling_prices = [o["selling_price"] for o in norm_obs if o["selling_price"] > 0]
        historical_min = min(all_selling_prices) if all_selling_prices else p_now
        historical_max = max(all_selling_prices) if all_selling_prices else p_now

        # Window slices based on now_dt
        def get_window_prices(days_back: int) -> List[float]:
            cutoff = now_dt - timedelta(days=days_back)
            pts = [o["selling_price"] for o in norm_obs if o["dt"] >= cutoff and o["selling_price"] > 0]
            return pts

        p_7d = get_window_prices(7)
        p_30d = get_window_prices(30)
        p_90d = get_window_prices(90)
        p_180d = get_window_prices(180)

        avg_7d = round(compute_mean(p_7d), 2) if p_7d else None
        avg_30d = round(compute_mean(p_30d), 2) if p_30d else None
        avg_90d = round(compute_mean(p_90d), 2) if p_90d else None
        avg_180d = round(compute_mean(p_180d), 2) if (p_180d and span_days >= 90) else None

        # Robust Baseline: 90-day median or all-time median
        p_baseline_pool = p_90d if len(p_90d) >= 3 else all_selling_prices
        p_baseline = compute_median(p_baseline_pool) if p_baseline_pool else p_now
        if p_baseline <= 0:
            p_baseline = p_now

        # MRP Baseline
        all_mrps = [o["mrp"] for o in norm_obs if o["mrp"] is not None and o["mrp"] > 0]
        m_baseline = compute_median(all_mrps) if all_mrps else m_now

        # 3. Advertised vs True Discount Percentages
        adv_discount_pct = 0.0
        if m_now > 0 and m_now > p_now:
            adv_discount_pct = round(((m_now - p_now) / m_now) * 100.0, 2)

        true_discount_vs_median = 0.0
        if p_baseline > 0:
            true_discount_vs_median = round(((p_baseline - p_now) / p_baseline) * 100.0, 2)

        true_discount_vs_90d = 0.0
        if avg_90d and avg_90d > 0:
            true_discount_vs_90d = round(((avg_90d - p_now) / avg_90d) * 100.0, 2)

        # 4. Confidence Level Calculation
        # C = min(40, N_obs * 2.5) + min(40, D_span * 0.67) + 20 * I(recency <= 48h)
        c_obs = min(40.0, n_obs * 2.5)
        c_span = min(40.0, span_days * 0.67)
        c_recency = 20.0 if hours_since_last <= 48.0 else max(0.0, 20.0 - (hours_since_last / 24.0))
        confidence_score = round(min(100.0, c_obs + c_span + c_recency), 1)

        if confidence_score >= 75.0 and n_obs >= 10 and span_days >= 30:
            confidence_level = "HIGH"
        elif confidence_score >= 40.0 and n_obs >= 3 and span_days >= 7:
            confidence_level = "MEDIUM"
        else:
            confidence_level = "LOW"

        confidence_explanation = f"Based on {n_obs} verified price observations over {span_days} days."

        # 5. Six Suspicious Pricing Pattern Detectors
        trap_flags: List[Dict[str, Any]] = []

        # Trap 1: PRE_SALE_PRICE_INFLATION (Artificial Hike Before Discount)
        # Condition: in [t_now - 30d, t_now - 1d], price spiked >= 1.12 * p_baseline or >= 1.10 * mu_ref,
        # and current price p_now is advertised as discount yet p_now >= 0.97 * p_baseline
        if n_obs >= 3:
            hike_window_start = now_dt - timedelta(days=30)
            hike_window_end = now_dt - timedelta(days=1)
            hike_candidates = [
                o for o in norm_obs 
                if hike_window_start <= o["dt"] <= hike_window_end and o["selling_price"] > 0
            ]
            if hike_candidates:
                peak_candidate = max(hike_candidates, key=lambda x: x["selling_price"])
                p_peak = peak_candidate["selling_price"]
                mu_ref = avg_90d or p_baseline
                is_spiked = (p_peak >= 1.12 * p_baseline) or (p_peak >= 1.10 * mu_ref)
                if is_spiked and p_now >= 0.97 * p_baseline:
                    peak_dt_str = peak_candidate["dt"].strftime("%b %d")
                    diff_pct = round(((p_now - p_baseline) / p_baseline) * 100.0, 2)
                    diff_sign = "+" if diff_pct >= 0 else ""
                    trap_flags.append({
                        "code": "PRE_SALE_PRICE_INFLATION",
                        "severity": "HIGH",
                        "title": "Temporary Price Hike Before Discount",
                        "explanation": (
                            f"Price was raised to ₹{p_peak:,.0f} on {peak_dt_str} before dropping to ₹{p_now:,.0f}. "
                            f"The current price is virtually identical ({diff_sign}{diff_pct}%) to its historical median of ₹{p_baseline:,.0f}."
                        ),
                        "buyer_action": f"Do not buy based on this 'sale'. The price was temporarily marked up right before discounting. Wait for a genuine drop below ₹{round(p_baseline * 0.92):,.0f}.",
                        "financial_impact": f"You save ₹0 vs normal days. The seller artificially inflated the pre-sale price by +{round(((p_peak - p_baseline) / p_baseline) * 100)}%.",
                        "metrics": {
                            "peak_price": p_peak,
                            "baseline_price": p_baseline,
                            "current_price": p_now,
                            "hike_pct": round(((p_peak - p_baseline) / p_baseline) * 100.0, 1),
                        }
                    })

        # Trap 2: SUDDEN_MRP_INFLATION (MRP Goalpost Moving)
        # Condition: Current MRP m_now >= 1.05 * median(M_prior) while p_now >= 0.97 * p_baseline
        if len(all_mrps) >= 2:
            prior_mrps = [o["mrp"] for o in norm_obs[:-1] if o.get("mrp") and o["mrp"] > 0]
            m_prior = compute_median(prior_mrps) if prior_mrps else m_baseline
            if m_prior > 0 and m_now >= 1.05 * m_prior and p_now >= 0.97 * p_baseline:
                mrp_hike_pct = round(((m_now - m_prior) / m_prior) * 100.0, 2)
                trap_flags.append({
                    "code": "SUDDEN_MRP_INFLATION",
                    "severity": "MEDIUM",
                    "title": "Advertised MRP Increased",
                    "explanation": (
                        f"Listed MRP rose from ₹{m_prior:,.0f} to ₹{m_now:,.0f} (+{mrp_hike_pct}%), "
                        f"inflating the advertised discount to {adv_discount_pct}% without lowering the actual selling price."
                    ),
                    "buyer_action": f"Ignore the '{adv_discount_pct}% off' claim. The discount was artificially magnified by raising the MRP anchor.",
                    "financial_impact": f"The advertised discount is inflated by +{round(adv_discount_pct - ((m_prior - p_now) / m_prior * 100), 1)}% due to phantom MRP hike.",
                    "metrics": {
                        "previous_mrp": m_prior,
                        "current_mrp": m_now,
                        "mrp_hike_pct": mrp_hike_pct,
                    }
                })

        # Trap 3: PHANTOM_MRP_ANCHOR (Permanent Fake MRP Discount)
        # Advertised discount >= 40% off MRP, product has never sold within 25% of MRP (max(p_i) <= 0.75 * m_now),
        # across >= 5 observations, and current price >= p_baseline.
        if n_obs >= 5 and m_now > 0:
            if adv_discount_pct >= 40.0 and historical_max <= 0.75 * m_now and p_now >= p_baseline:
                trap_flags.append({
                    "code": "PHANTOM_MRP_ANCHOR",
                    "severity": "MEDIUM",
                    "title": "Permanent Phantom MRP Discount",
                    "explanation": (
                        f"Advertised at {adv_discount_pct:.1f}% off MRP (₹{m_now:,.0f}), but the highest recorded selling "
                        f"price is ₹{historical_max:,.0f}. Current price (₹{p_now:,.0f}) is at or above its typical selling price."
                    ),
                    "buyer_action": f"Don't rush to buy based on the fake {adv_discount_pct:.0f}% claim. This product has never actually sold at ₹{m_now:,.0f}.",
                    "financial_impact": f"The claimed ₹{m_now - p_now:,.0f} savings is fictional. Real savings vs normal price is ₹{max(0.0, p_baseline - p_now):,.0f}.",
                    "metrics": {
                        "mrp": m_now,
                        "historical_max": historical_max,
                        "typical_price": p_baseline,
                    }
                })
        elif n_obs < 3 and category_stats:
            # Single-Snapshot Fallback (IQR Outlier)
            cat_median_discount = category_stats.get("median_discount", 20.0)
            cat_iqr = category_stats.get("iqr_discount", 15.0)
            cat_q3 = category_stats.get("q3_discount", 35.0)
            threshold = cat_q3 + 1.5 * cat_iqr
            cat_median_price = category_stats.get("median_price", 0.0)

            if adv_discount_pct > threshold and p_now >= cat_median_price:
                trap_flags.append({
                    "code": "UNVERIFIED_EXTREME_MRP_CLAIM",
                    "severity": "MEDIUM",
                    "title": "Unverified Extreme MRP Discount Claim",
                    "explanation": (
                        f"Claims {adv_discount_pct}% off MRP, which is a statistical outlier for this category "
                        f"(category median discount is {cat_median_discount}%). Selling price remains at or above category median."
                    ),
                    "buyer_action": "Treat the discount percentage with skepticism. Compare with peer brand prices.",
                    "financial_impact": "High probability of exaggerated manufacturer list price.",
                    "metrics": {
                        "advertised_discount_pct": adv_discount_pct,
                        "category_median_discount": cat_median_discount,
                        "category_threshold": threshold,
                    }
                })

        # Trap 4: YO_YO_PROMOTIONAL_MANIPULATION (Sawtooth Pricing)
        # >= 3 cycles of >10% price swings in 60 days, CV > 0.15
        if n_obs >= 6:
            recent_obs = [o for o in norm_obs if (now_dt - o["dt"]).days <= 60]
            if len(recent_obs) >= 6:
                prices_60d = [o["selling_price"] for o in recent_obs]
                mu_60d = compute_mean(prices_60d)
                sigma_60d = compute_std(prices_60d, mu_60d)
                cv = (sigma_60d / mu_60d) if mu_60d > 0 else 0.0
                swings = 0
                for i in range(1, len(prices_60d)):
                    prev_p = prices_60d[i - 1]
                    cur_p = prices_60d[i]
                    if prev_p > 0 and abs(cur_p - prev_p) / prev_p >= 0.10:
                        swings += 1
                if swings >= 3 and (cv >= 0.12 or swings >= 4):
                    trap_flags.append({
                        "code": "YO_YO_PROMOTIONAL_MANIPULATION",
                        "severity": "MEDIUM",
                        "title": "Frequent Sawtooth Price Swings",
                        "explanation": (
                            f"Detected {swings} rapid price fluctuations (>10% change) within the last 60 days. "
                            f"Prices frequently alternate between promo discounts and steep markups."
                        ),
                        "buyer_action": f"Wait for the next periodic dip. Price oscillates frequently and regularly hits ₹{historical_min:,.0f}.",
                        "financial_impact": f"Buying at the top of a swing could cost you ₹{p_now - historical_min:,.0f} more than waiting for the next dip.",
                        "metrics": {
                            "swings_count": swings,
                            "volatility_cv": round(cv, 2),
                        }
                    })

        # Trap 5: NET_EFFECTIVE_PRICE_ILLUSION
        # Headline price dropped by delta_p, but shipping increased by >= 0.5 * delta_p
        if len(norm_obs) >= 2:
            prev = norm_obs[-2]
            delta_p = prev["selling_price"] - latest["selling_price"]
            delta_ship = latest["shipping_charge"] - prev["shipping_charge"]
            if delta_p > 0 and delta_ship >= 0.5 * delta_p:
                trap_flags.append({
                    "code": "NET_EFFECTIVE_PRICE_ILLUSION",
                    "severity": "HIGH",
                    "title": "Discount Offset by Shipping Hike",
                    "explanation": (
                        f"Selling price dropped by ₹{delta_p:,.0f}, but shipping charge was raised by ₹{delta_ship:,.0f}, "
                        f"erasing {round((delta_ship / delta_p) * 100, 1)}% of the advertised savings."
                    ),
                    "buyer_action": "Check the final cart total before purchasing. The sticker price discount is swallowed by courier fees.",
                    "financial_impact": f"You lose ₹{delta_ship:,.0f} in delivery charges, negating the apparent discount.",
                    "metrics": {
                        "price_drop": delta_p,
                        "shipping_increase": delta_ship,
                    }
                })
            # Low seller rating
            if latest.get("seller_rating") is not None and float(latest["seller_rating"]) < 3.5:
                trap_flags.append({
                    "code": "UNVERIFIED_SELLER_RISK",
                    "severity": "LOW",
                    "title": "Low Rated Seller Warning",
                    "explanation": f"Current offer is fulfilled by a seller rated {latest['seller_rating']} / 5.0.",
                    "buyer_action": "Check recent seller reviews for counterfeit or fulfillment complaints.",
                    "financial_impact": "High risk of delayed shipment or difficult returns.",
                    "metrics": {"seller_rating": latest["seller_rating"]}
                })

        # Trap 6: CATEGORY_PEER_OVERPRICING (Cross-Marketplace Check)
        # Another active marketplace listing has price >= 8% lower than p_now
        if cross_marketplace_prices:
            min_cross_price = min(cross_marketplace_prices)
            if min_cross_price > 0 and (p_now - min_cross_price) / p_now >= 0.08:
                cheaper_by_pct = round(((p_now - min_cross_price) / p_now) * 100.0, 1)
                trap_flags.append({
                    "code": "CATEGORY_PEER_OVERPRICING",
                    "severity": "MEDIUM",
                    "title": "Cheaper on Other Marketplaces",
                    "explanation": (
                        f"The same item is currently available in stock on another tracked marketplace for "
                        f"₹{min_cross_price:,.0f} ({cheaper_by_pct}% cheaper)."
                    ),
                    "buyer_action": f"Buy from the alternative store to save ₹{p_now - min_cross_price:,.0f} immediately.",
                    "financial_impact": f"Overpaying by ₹{p_now - min_cross_price:,.0f} on the current store.",
                    "metrics": {
                        "current_price": p_now,
                        "cheaper_price": min_cross_price,
                        "cheaper_by_pct": cheaper_by_pct,
                    }
                })

        # Trap 7: ALL_TIME_HIGH_DEAL_ILLUSION (Peak Price Disguised as Sale)
        # Advertised discount >= 15%, but current price is within 5% of its all-time high and >= 5% above baseline
        if n_obs >= 5 and historical_max >= 1.15 * historical_min:
            if p_now >= 0.95 * historical_max and p_now >= 1.05 * p_baseline and adv_discount_pct >= 15.0:
                overpay_amt = p_now - p_baseline
                trap_flags.append({
                    "code": "ALL_TIME_HIGH_DEAL_ILLUSION",
                    "severity": "HIGH",
                    "title": "Peak Price Disguised as Sale",
                    "explanation": (
                        f"Store is marketing this with a {adv_discount_pct:.0f}% discount badge, but at ₹{p_now:,.0f}, "
                        f"it is within 5% of its 90-day recorded peak (₹{historical_max:,.0f}). "
                        f"You are paying ₹{overpay_amt:,.0f} (+{round((overpay_amt/p_baseline)*100, 1)}%) above typical price."
                    ),
                    "buyer_action": f"Avoid purchasing today. Set an alert for ₹{p_baseline:,.0f} (typical price) to save ₹{overpay_amt:,.0f}.",
                    "financial_impact": f"Overpaying by ₹{overpay_amt:,.0f} above regular market price.",
                    "metrics": {
                        "current_price": p_now,
                        "historical_max": historical_max,
                        "baseline_price": p_baseline,
                        "overpay_amount": overpay_amt,
                    }
                })

        # Trap 8: STEALTH_PRICE_CREEP (Stealth Inflation Under Constant Discount)
        # Price has trended steadily upward by >= 8% over the tracking period while discount banner stays active
        if n_obs >= 6 and span_days >= 30:
            sample_len = max(2, n_obs // 3)
            first_third = norm_obs[:sample_len]
            recent_third = norm_obs[-sample_len:]
            p_early = compute_median([o["selling_price"] for o in first_third if o["selling_price"] > 0])
            p_recent = compute_median([o["selling_price"] for o in recent_third if o["selling_price"] > 0])
            if p_early > 0 and (p_recent - p_early) / p_early >= 0.08 and p_now >= p_recent * 0.98:
                creep_pct = round(((p_recent - p_early) / p_early) * 100.0, 1)
                creep_rupees = round(p_now - p_early, 0)
                trap_flags.append({
                    "code": "STEALTH_PRICE_CREEP",
                    "severity": "MEDIUM",
                    "title": "Stealth Price Inflation Trend",
                    "explanation": (
                        f"The selling price has quietly climbed from ₹{p_early:,.0f} to ₹{p_now:,.0f} (+{creep_pct}%) "
                        f"over the past {span_days} days, despite continuing to show discount marketing badges."
                    ),
                    "buyer_action": f"Wait or check competing brands. This item's price is actively inflating (+₹{creep_rupees:,.0f}).",
                    "financial_impact": f"Cost has increased by ₹{creep_rupees:,.0f} compared to earlier in the tracking period.",
                    "metrics": {
                        "early_price": p_early,
                        "current_price": p_now,
                        "creep_pct": creep_pct,
                        "creep_rupees": creep_rupees,
                    }
                })

        # Trap 9: ARTIFICIAL_URGENCY_TRAP (Routine Price Branded as Urgent Deal)
        # Advertised discount >= 20%, but price has been at or below p_now for >= 60% of observed days
        if n_obs >= 7 and adv_discount_pct >= 20.0 and p_now >= p_baseline:
            days_at_or_below = sum(1 for o in norm_obs if o["selling_price"] <= p_now * 1.01)
            ratio_at_or_below = days_at_or_below / n_obs
            if ratio_at_or_below >= 0.60:
                pct_time = round(ratio_at_or_below * 100)
                trap_flags.append({
                    "code": "ARTIFICIAL_URGENCY_TRAP",
                    "severity": "LOW",
                    "title": "Routine Price Branded as Urgent Deal",
                    "explanation": (
                        f"Promoted with a 'deal' badge, but this product has sold at or below ₹{p_now:,.0f} for "
                        f"{pct_time}% of recorded history. There is no genuine time limit or scarcity."
                    ),
                    "buyer_action": "Do not rush or panic buy. This is its standard everyday price, not a special limited-time bargain.",
                    "financial_impact": "Zero real discount urgency. You can purchase anytime without missing out.",
                    "metrics": {
                        "frequency_at_or_below_pct": pct_time,
                        "baseline_price": p_baseline,
                    }
                })

        # 6. Deal Score Calculation (0-100)
        # Sparse Longitudinal Data: n_obs < 5 or span_days < 14
        sparse_warning = None
        status_text = None
        if n_obs < 5 or span_days < 14:
            deal_classification = "Building History"
            status_text = "Building History"
            deal_score = None
            sparse_warning = "Insufficient longitudinal data (< 5 observations or < 14 days). Live verification in progress."
            score_breakdown = {
                "status": "Building History",
                "warning": sparse_warning,
                "observation_count": n_obs,
                "history_span_days": span_days,
            }
        else:
            # Component 1: Baseline Savings (0-45 pts)
            # If at or above baseline: 15 - min(15, pct_above_baseline * 1.5)
            # If below baseline: 15 + min(30, true_discount_vs_median * 1.5)
            if p_now >= p_baseline:
                pct_above = ((p_now - p_baseline) / p_baseline) * 100.0 if p_baseline > 0 else 0.0
                s_baseline = max(0.0, 15.0 - min(15.0, pct_above * 1.5))
            else:
                s_baseline = 15.0 + min(30.0, true_discount_vs_median * 1.5)

            # Component 2: Position in Historical Range (0-25 pts)
            price_spread = max(1.0, historical_max - historical_min)
            position_ratio = (p_now - historical_min) / price_spread
            s_range = 25.0 * (1.0 - min(1.0, max(0.0, position_ratio)))

            # Component 3: Authenticity & Trap Penalties (0-20 pts)
            # Ratio of True Discount to Advertised Discount
            ratio_factor = 0.0
            if adv_discount_pct > 0:
                ratio_factor = min(1.0, max(0.0, true_discount_vs_median / adv_discount_pct))
            s_auth_base = 20.0 * ratio_factor

            # Penalties:
            trap_penalty = 0.0
            for tf in trap_flags:
                code = tf["code"]
                if code == "PRE_SALE_PRICE_INFLATION":
                    trap_penalty += 25.0
                elif code == "SUDDEN_MRP_INFLATION":
                    trap_penalty += 20.0
                elif code == "PHANTOM_MRP_ANCHOR":
                    trap_penalty += 15.0
                elif code == "NET_EFFECTIVE_PRICE_ILLUSION":
                    trap_penalty += 20.0
                elif code == "YO_YO_PROMOTIONAL_MANIPULATION":
                    trap_penalty += 10.0
                elif code == "CATEGORY_PEER_OVERPRICING":
                    trap_penalty += 10.0
                elif code == "UNVERIFIED_EXTREME_MRP_CLAIM":
                    trap_penalty += 15.0
                elif code == "ALL_TIME_HIGH_DEAL_ILLUSION":
                    trap_penalty += 25.0
                elif code == "STEALTH_PRICE_CREEP":
                    trap_penalty += 15.0
                elif code == "ARTIFICIAL_URGENCY_TRAP":
                    trap_penalty += 10.0

            s_authenticity = s_auth_base - trap_penalty

            # Component 4: Cross-Marketplace Standing (0-10 pts)
            if cross_marketplace_prices:
                min_mkt = min(cross_marketplace_prices)
                if p_now <= min_mkt:
                    s_market = 10.0
                else:
                    diff_mkt_pct = ((p_now - min_mkt) / min_mkt) * 100.0
                    s_market = max(0.0, 10.0 - min(10.0, diff_mkt_pct * 0.5))
            else:
                s_market = 10.0

            raw_total = s_baseline + s_range + s_authenticity + s_market
            deal_score = int(max(0, min(100, round(raw_total))))

            score_breakdown = {
                "baseline_savings_points": round(s_baseline),
                "historical_range_points": round(s_range),
                "authenticity_adjustment_points": round(s_authenticity),
                "cross_marketplace_points": round(s_market),
            }

            # Classification Mapping
            has_high_severity = any(tf["severity"] == "HIGH" for tf in trap_flags)
            if has_high_severity or (deal_score < 40 and adv_discount_pct >= 25.0):
                deal_classification = "Potentially Misleading Discount"
            elif deal_score >= 80 and p_now <= 0.92 * p_baseline and len(trap_flags) == 0:
                deal_classification = "Genuine Deal"
            elif deal_score >= 60 and not has_high_severity:
                deal_classification = "Good Deal"
            else:
                deal_classification = "Average Deal"
            status_text = deal_classification

        # Compute Pro-Level Buyer Guidance & Action Plan
        target_buy_price = round(min(historical_min * 1.02 if historical_min > 0 else p_now, p_baseline * 0.92 if p_baseline > 0 else p_now), 0)
        if target_buy_price >= p_now:
            target_buy_price = round(historical_min, 0)
        potential_savings = max(0.0, round(p_now - target_buy_price, 0))

        advertised_savings = max(0.0, round(m_now - p_now, 0)) if m_now > p_now else 0.0
        real_savings = max(0.0, round(p_baseline - p_now, 0)) if p_baseline > p_now else 0.0
        is_overpaying = p_now > p_baseline
        overpaying_rupees = max(0.0, round(p_now - p_baseline, 0))

        high_traps = [tf for tf in trap_flags if tf.get("severity") == "HIGH"]
        med_traps = [tf for tf in trap_flags if tf.get("severity") == "MEDIUM"]

        if n_obs < 5 or span_days < 14:
            guidance_rec = "BUILDING_HISTORY"
            guidance_badge = "🔍 VERIFYING PRICE HISTORY"
            guidance_headline = "Accumulating verified price observations for this variant."
            guidance_plain = "We are tracking prices across stores to build a verified 90-day baseline before issuing a recommendation."
            risk_level = "NEUTRAL"
            risk_score = 20
            action_steps = [
                "Set a price alert to be notified when genuine discounts occur.",
                "Compare with other stores to verify current market standing."
            ]
        elif len(high_traps) > 0:
            guidance_rec = "DONT_BUY_TRAP"
            guidance_badge = "🚨 PRICE TRAP DETECTED — DO NOT BUY"
            top_trap = high_traps[0]
            guidance_headline = f"Don't buy now: {top_trap['title']}"
            guidance_plain = (
                f"This 'deal' is misleading. {top_trap['explanation']} "
                f"Real savings vs normal price is ₹{real_savings:,.0f} (retailer claims ₹{advertised_savings:,.0f})."
            )
            risk_level = "HIGH"
            risk_score = min(100, 70 + len(high_traps) * 15 + len(med_traps) * 5)
            action_steps = [
                f"Wait for the price to drop back to around ₹{target_buy_price:,.0f} (saves ₹{potential_savings:,.0f}).",
                top_trap.get("buyer_action", "Check other stores before buying.")
            ]
        elif len(med_traps) > 0 or (is_overpaying and overpaying_rupees > 50):
            guidance_rec = "WAIT_PRICE_DROP"
            guidance_badge = "⏳ WAIT A FEW DAYS — PRICED ABOVE TYPICAL"
            guidance_headline = f"Priced ₹{overpaying_rupees:,.0f} above regular typical price."
            guidance_plain = (
                f"The advertised {adv_discount_pct:.0f}% discount is exaggerated. "
                f"This product regularly sells for ₹{p_baseline:,.0f}. Buying today offers below-average value."
            )
            risk_level = "MEDIUM"
            risk_score = 55
            action_steps = [
                f"Wait 7-14 days. The price routinely drops closer to ₹{target_buy_price:,.0f}.",
                "Enable a price drop notification so you don't overpay."
            ]
        elif deal_score is not None and deal_score >= 80 and len(trap_flags) == 0 and real_savings > 0:
            guidance_rec = "BUY_GENUINE_DEAL"
            guidance_badge = "✅ VERIFIED REAL DEAL — SAFE TO BUY"
            guidance_headline = f"Authentic discount: You save ₹{real_savings:,.0f} vs typical price."
            guidance_plain = (
                f"Clean price history with zero manipulation flags. "
                f"Current price is {abs(true_discount_vs_median):.1f}% below the 90-day typical price and near its historical low."
            )
            risk_level = "SAFE"
            risk_score = 5
            action_steps = [
                "This is an authentic deal. Safe to purchase at this price.",
                f"You are saving an actual ₹{real_savings:,.0f} compared to what normal buyers pay."
            ]
        else:
            guidance_rec = "FAIR_EVERYDAY_PRICE"
            guidance_badge = "⚖️ FAIR STANDARD PRICE — NO RUSH"
            guidance_headline = "Selling at standard everyday market price."
            guidance_plain = (
                f"The item is selling at its normal typical price (₹{p_baseline:,.0f}). "
                f"No artificial price spike, but also no deep promotional discount right now."
            )
            risk_level = "LOW"
            risk_score = 25
            action_steps = [
                "If you need it urgently, it is safe to buy at fair market value.",
                f"If you can wait, set an alert for ₹{target_buy_price:,.0f} to catch the next big sale."
            ]

        buyer_guidance = {
            "recommendation": guidance_rec,
            "badge_text": guidance_badge,
            "headline": guidance_headline,
            "plain_summary": guidance_plain,
            "target_buy_price": target_buy_price,
            "potential_savings_by_waiting": potential_savings,
            "advertised_savings_rupees": advertised_savings,
            "real_savings_rupees": real_savings,
            "overpaying_rupees": overpaying_rupees,
            "is_overpaying": is_overpaying,
            "risk_level": risk_level,
            "risk_score": risk_score,
            "action_steps": action_steps,
            "fair_price_range": {
                "low": historical_min,
                "typical": p_baseline,
                "high": historical_max,
            }
        }

        # =========================================================================
        # PRO EDITION PIPELINE: Multi-Dimensional Trap Detection & Evidence Card
        # =========================================================================
        from .price_trap_detector_pro import (
            HistoricalPriceAnomalyDetector,
            SellerBehaviorProfiler,
            DealStackingAnalyzer,
            VariantTrapDetector,
            MarketplaceCrossAuditor,
            UserCentricIntelligence,
            DealEvidenceCardBuilder,
        )

        pro_signals: List[Dict[str, Any]] = []

        # 1. Historical Percentile Anomaly Detection (p10, p25, p50, p75, p90)
        anomaly_flags, percentiles_90d = HistoricalPriceAnomalyDetector.evaluate(p_now, norm_obs, now_dt)
        for af in anomaly_flags:
            if af.get("severity") in ("HIGH", "MEDIUM", "LOW"):
                trap_flags.append(af)
            else:
                pro_signals.append(af)

        # 2. Seller Behavior Profiling & Trust Badge
        active_seller = seller_name or latest.get("seller_name") or "Retail Seller"
        seller_flags, seller_profile = SellerBehaviorProfiler.profile(
            seller_name=active_seller,
            seller_rating=latest.get("seller_rating"),
            seller_reviews_count=latest.get("seller_reviews_count"),
            norm_obs=norm_obs,
            current_price=p_now,
            p_baseline=p_baseline,
        )
        for sf in seller_flags:
            if sf.get("severity") in ("HIGH", "MEDIUM", "LOW"):
                trap_flags.append(sf)
            else:
                pro_signals.append(sf)

        # 3. Deal & Coupon Stacking Analysis
        effective_flags, stacking_breakdown = DealStackingAnalyzer.calculate_effective_price(
            listed_price=p_now,
            mrp=m_now,
            p_baseline=p_baseline,
            bank_offers=bank_offers,
            coupons=coupons,
            exchange_bonus=exchange_bonus,
            no_cost_emi=no_cost_emi,
        )
        for ef in effective_flags:
            if ef.get("severity") in ("HIGH", "MEDIUM", "LOW"):
                trap_flags.append(ef)
            else:
                pro_signals.append(ef)

        # 4. Variant / Configuration Trap Detection
        if sibling_variants:
            v_flags = VariantTrapDetector.audit_variants(product_title or "", p_now, sibling_variants)
            trap_flags.extend(v_flags)

        # 5. Marketplace Cross-Store Audit
        active_store = store_name or latest.get("store_name") or "Amazon"
        cross_offers_list = cross_store_offers or []
        if not cross_offers_list and cross_marketplace_prices:
            cross_offers_list = [{"store_name": f"Store {idx+1}", "price": pr} for idx, pr in enumerate(cross_marketplace_prices)]
        mkt_flags, comparison_rows = MarketplaceCrossAuditor.audit_stores(active_store, p_now, cross_offers_list)
        for mf in mkt_flags:
            if mf.get("severity") in ("HIGH", "MEDIUM", "LOW"):
                trap_flags.append(mf)
            else:
                pro_signals.append(mf)

        # 6. User-Centric Intelligence (Fit Score & Wait/Buy Recommendation)
        personal_fit = UserCentricIntelligence.compute_personal_deal_fit(
            deal_price=p_now,
            mrp=m_now,
            brand=latest.get("brand") or "",
            category=(category_stats.get("category") if category_stats else None) or "electronics",
            user_profile=user_profile,
        )
        wait_vs_buy = UserCentricIntelligence.predict_wait_vs_buy(
            current_price=p_now,
            p_baseline=p_baseline,
            historical_min=historical_min,
            trend_direction="down" if p_now < p_baseline else ("up" if p_now > p_baseline else "stable"),
            days_to_major_sale=days_to_major_sale,
        )

        # 7. Deal Evidence Card
        evidence_card = DealEvidenceCardBuilder.build_evidence_card(
            product_id=product_id or "product",
            title=product_title or "Tracked Product",
            current_price=p_now,
            mrp=m_now,
            p_baseline=p_baseline,
            historical_min=historical_min,
            historical_max=historical_max,
            percentiles=percentiles_90d,
            seller_profile=seller_profile,
            stacking_breakdown=stacking_breakdown,
            comparison_rows=comparison_rows,
            personal_fit=personal_fit,
            wait_vs_buy=wait_vs_buy,
            trap_flags=trap_flags,
        )

        return {
            "deal_score": deal_score,
            "deal_classification": deal_classification,
            "status_text": status_text or deal_classification,
            "warning": sparse_warning,
            "confidence": {
                "level": confidence_level,
                "score": confidence_score,
                "observation_count": n_obs,
                "history_span_days": span_days,
                "explanation": confidence_explanation,
            },
            "metrics": {
                "current_selling_price": p_now,
                "current_mrp": m_now,
                "avg_7d": avg_7d,
                "avg_30d": avg_30d,
                "avg_90d": avg_90d,
                "avg_180d": avg_180d,
                "historical_min": historical_min,
                "historical_max": historical_max,
                "median_price": p_baseline,
                "percentiles_90d": percentiles_90d,
                "advertised_discount_pct": adv_discount_pct,
                "true_discount_vs_median_pct": true_discount_vs_median,
                "true_discount_vs_90d_pct": true_discount_vs_90d,
            },
            "trap_flags": trap_flags,
            "score_breakdown": score_breakdown,
            "buyer_guidance": buyer_guidance,
            "buyer_friendly_summary": guidance_plain,
            "pro_signals": pro_signals,
            "seller_profile": seller_profile,
            "effective_price_breakdown": stacking_breakdown,
            "cross_marketplace_comparison": comparison_rows,
            "personal_deal_fit": personal_fit,
            "wait_vs_buy_recommendation": wait_vs_buy,
            "deal_evidence_card": evidence_card,
        }

    def evaluate_and_persist(
        self,
        product_id: str,
        product_price_id: int,
        observations: Optional[List[Dict[str, Any]]] = None,
        current_mrp_override: Optional[float] = None,
        conn: Optional[sqlite3.Connection] = None,
    ) -> Dict[str, Any]:
        """Evaluate a product listing and persist results into price_detection_results and discount_events."""
        manage_conn = False
        if conn is None:
            conn = self.get_conn()
            manage_conn = True

        try:
            if observations is None:
                observations = self.get_price_history_for_product(product_id, conn=conn)

            # Cross-marketplace comparison for same product
            cross_prices: List[float] = []
            try:
                cur = conn.execute(
                    """
                    SELECT current_selling_price 
                    FROM product_prices 
                    WHERE product_id = ? AND id != ? AND in_stock = 1
                    """,
                    (str(product_id), int(product_price_id)),
                )
                cross_prices = [row[0] for row in cur.fetchall()]
            except Exception as e:
                logger.debug("Failed cross-price check: %s", e)

            result = self.evaluate_observations(
                observations,
                current_mrp_override=current_mrp_override,
                cross_marketplace_prices=cross_prices,
            )

            # Persist into price_detection_results
            metrics = result["metrics"]
            conf = result["confidence"]
            now_iso = datetime.now(timezone.utc).isoformat()

            conn.execute(
                """
                INSERT INTO price_detection_results (
                    product_id, product_price_id, deal_score, deal_classification,
                    confidence_level, confidence_score, observation_count, history_span_days,
                    current_price, current_mrp, avg_7d, avg_30d, avg_90d, avg_180d,
                    historical_min, historical_max, median_price, advertised_discount_pct,
                    true_discount_vs_median_pct, true_discount_vs_90d_pct, trap_flags,
                    score_breakdown, evaluated_at
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(product_price_id) DO UPDATE SET
                    product_id = excluded.product_id,
                    deal_score = excluded.deal_score,
                    deal_classification = excluded.deal_classification,
                    confidence_level = excluded.confidence_level,
                    confidence_score = excluded.confidence_score,
                    observation_count = excluded.observation_count,
                    history_span_days = excluded.history_span_days,
                    current_price = excluded.current_price,
                    current_mrp = excluded.current_mrp,
                    avg_7d = excluded.avg_7d,
                    avg_30d = excluded.avg_30d,
                    avg_90d = excluded.avg_90d,
                    avg_180d = excluded.avg_180d,
                    historical_min = excluded.historical_min,
                    historical_max = excluded.historical_max,
                    median_price = excluded.median_price,
                    advertised_discount_pct = excluded.advertised_discount_pct,
                    true_discount_vs_median_pct = excluded.true_discount_vs_median_pct,
                    true_discount_vs_90d_pct = excluded.true_discount_vs_90d_pct,
                    trap_flags = excluded.trap_flags,
                    score_breakdown = excluded.score_breakdown,
                    evaluated_at = excluded.evaluated_at
                """,
                (
                    str(product_id),
                    int(product_price_id),
                    int(result["deal_score"]) if result["deal_score"] is not None else None,
                    result["deal_classification"],
                    conf["level"],
                    conf["score"],
                    conf["observation_count"],
                    conf["history_span_days"],
                    metrics["current_selling_price"],
                    metrics["current_mrp"],
                    metrics["avg_7d"],
                    metrics["avg_30d"],
                    metrics["avg_90d"],
                    metrics["avg_180d"],
                    metrics["historical_min"],
                    metrics["historical_max"],
                    metrics["median_price"],
                    metrics["advertised_discount_pct"],
                    metrics["true_discount_vs_median_pct"],
                    metrics.get("true_discount_vs_90d_pct"),
                    json.dumps(result["trap_flags"]),
                    json.dumps(result["score_breakdown"]),
                    now_iso,
                ),
            )

            # Record any new high-severity trap events into discount_events
            for tf in result["trap_flags"]:
                conn.execute(
                    """
                    INSERT INTO discount_events (
                        product_price_id, event_type, previous_price, new_price,
                        previous_mrp, new_mrp, advertised_discount_pct, real_discount_pct,
                        detected_at, evidence_json
                    )
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        int(product_price_id),
                        tf["code"],
                        metrics.get("median_price"),
                        metrics.get("current_selling_price"),
                        metrics.get("current_mrp"),
                        metrics.get("current_mrp"),
                        metrics.get("advertised_discount_pct"),
                        metrics.get("true_discount_vs_median_pct"),
                        now_iso,
                        json.dumps(tf),
                    ),
                )
            if manage_conn:
                conn.commit()
            return result
        except Exception as e:
            logger.error("Failed persisting price intelligence result: %s", e)
            if manage_conn:
                try:
                    conn.rollback()
                except Exception:
                    pass
            raise
        finally:
            if manage_conn:
                conn.close()


        return result


price_intelligence_engine = PriceIntelligenceEngine()


def format_freshness_and_status(
    observed_at: datetime | str,
    circuit_state: str = "CLOSED",
    in_stock: bool = True,
    now: Optional[datetime] = None,
) -> Tuple[str, str]:
    """Determine (verification_status, data_freshness).
    
    - LIVE_VERIFIED: fetched within last 15 minutes and validated against retailer payload.
    - CACHED: fetched between 15 minutes and 12 hours ago.
    - STALE: older than 12 hours.
    - RATE_LIMITED: retailer circuit breaker is OPEN; showing last known verified price tagged 'Queueing Update'.
    - UNAVAILABLE: out-of-stock, removed, or failed canary probe.
    """
    if not in_stock:
        return "UNAVAILABLE", "Out of Stock"

    if circuit_state == "OPEN":
        return "RATE_LIMITED", "Queueing Update"

    now = now or datetime.now(timezone.utc)
    if isinstance(observed_at, str):
        try:
            obs_dt = datetime.fromisoformat(observed_at.replace("Z", "+00:00"))
        except Exception:
            return "CACHED", "Cached"
    else:
        obs_dt = observed_at

    if obs_dt.tzinfo is None:
        obs_dt = obs_dt.replace(tzinfo=timezone.utc)

    diff = now - obs_dt
    seconds = max(0.0, diff.total_seconds())

    if seconds <= 900:  # <= 15 minutes
        mins = max(1, int(seconds // 60))
        return "LIVE_VERIFIED", f"Verified {mins} mins ago" if mins > 1 else "Verified Live"
    elif seconds <= 43200:  # <= 12 hours
        hours = int(seconds // 3600)
        mins = int((seconds % 3600) // 60)
        if hours >= 1:
            return "CACHED", f"Cached ({hours}h ago)"
        return "CACHED", f"Cached ({mins}m ago)"
    else:
        hours = int(seconds // 3600)
        days = int(hours // 24)
        if days >= 1:
            return "STALE", f"Stale ({days}d ago)"
        return "STALE", f"Stale ({hours}h ago)"

