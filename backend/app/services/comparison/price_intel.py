"""
Comparison Price Intelligence:
Analyzes price authenticity, verified discount vs rolling median, Deal Score,
fake discount anomalies, and honest date-window historical series.
Strict Zero Hallucination: Never extrapolates or invents historical spans.
"""

from __future__ import annotations

import logging
from typing import Any, Dict, List, Optional, Tuple

from app.pricing import compute_history_stats
from app.scoring import compute_deal_score, compute_verified_discount, detect_fake_discount
from app.services.comparison.models import (
    AlignedPricePoint,
    PriceComparisonBlock,
    PriceWindowStats,
    ProductPriceIntel,
)

logger = logging.getLogger("dealfinder.comparison.price_intel")


def evaluate_single_product_pricing(product_item: Dict[str, Any]) -> Tuple[ProductPriceIntel, float]:
    """
    Computes complete price intelligence metrics for a single product item in comparison.
    Returns (ProductPriceIntel, sub_score_0_to_100).
    """
    best_offer = product_item.get("best_offer")
    if isinstance(best_offer, dict):
        current_price = float(best_offer.get("current_price") or best_offer.get("price") or 0.0)
        mrp = float(best_offer.get("mrp") or current_price) if current_price > 0 else 0.0
        store_id = str(best_offer.get("store_id") or "store")
    elif best_offer:
        current_price = float(getattr(best_offer, "price", 0.0) or getattr(best_offer, "current_price", 0.0))
        m_val = getattr(best_offer, "mrp", None)
        mrp = float(m_val) if m_val else current_price
        store_id = str(getattr(best_offer, "store_id", "store"))
    else:
        current_price = 0.0
        mrp = 0.0
        store_id = "store"

    # 1. Displayed discount
    displayed_discount_pct = None
    if mrp > current_price and mrp > 0 and current_price > 0:
        displayed_discount_pct = round(((mrp - current_price) / mrp) * 100, 1)

    # 2. Historical Daily Series Inspection
    series = product_item.get("price_history_series") or []
    days_set = {s["day"] for s in series if "day" in s}
    history_days = len(days_set)
    span_start = min(days_set, default=None)
    span_end = max(days_set, default=None)

    prices = [float(s["min_price"]) for s in series if s.get("min_price") is not None]
    lowest_rec = min(prices) if prices else (current_price if current_price > 0 else None)
    highest_rec = max(prices) if prices else (current_price if current_price > 0 else None)
    avg_rec = round(sum(prices) / len(prices), 1) if prices else (current_price if current_price > 0 else None)

    # 3. Verified Discount & Fake Discount
    rolling_median_90d = None
    try:
        from app.models import PricePoint
        from datetime import datetime
        history_points = []
        for s in series:
            if s.get("min_price") and s.get("day"):
                try:
                    dt = datetime.fromisoformat(s.get("last_observed_at") or s["day"])
                    history_points.append(
                        PricePoint(
                            price=float(s["min_price"]),
                            mrp=float(s["max_mrp"]) if s.get("max_mrp") else None,
                            observed_at=dt,
                            store_id=s.get("store_id"),
                        )
                    )
                except Exception:
                    pass
        if history_points:
            h_stats = compute_history_stats(history_points)
            rolling_median_90d = h_stats.median_90d
    except Exception as exc:
        logger.debug("[PRICE_INTEL] History stats error: %s", exc)

    verified_discount_pct = None
    if rolling_median_90d and rolling_median_90d > current_price and current_price > 0:
        verified_discount_pct = round(((rolling_median_90d - current_price) / rolling_median_90d) * 100, 1)
    else:
        verified_discount_pct = displayed_discount_pct

    # Fake discount check: detect if MRP was artificially raised
    is_fake = False
    fake_msg = None
    if mrp and current_price and mrp > current_price and series:
        mrps = [float(s["max_mrp"]) for s in series if s.get("max_mrp")]
        if mrps:
            base_mrp = min(mrps)
            if mrp > base_mrp * 1.15 and ((mrp - current_price) / mrp) > 0.30:
                is_fake = True
                fake_msg = f"MRP was inflated from ₹{int(base_mrp):,} to ₹{int(mrp):,}."

    # 4. Strict Honest Windows (30d, 90d, 180d)
    windows = {}
    for win_days in (30, 90, 180):
        win_key = f"{win_days}d"
        if history_days >= win_days:
            win_prices = prices[-win_days:] if len(prices) >= win_days else prices
            windows[win_key] = PriceWindowStats(
                available=True,
                avg=round(sum(win_prices) / len(win_prices), 1) if win_prices else None,
                low=min(win_prices) if win_prices else None,
                high=max(win_prices) if win_prices else None,
                median=sorted(win_prices)[len(win_prices) // 2] if win_prices else None,
            )
        else:
            windows[win_key] = PriceWindowStats(
                available=False,
                reason=f"Requires >={win_days} days of data ({history_days} days tracked)",
            )

    intel_model = ProductPriceIntel(
        current_price=current_price,
        displayed_mrp=mrp if mrp > current_price else None,
        displayed_discount_pct=displayed_discount_pct,
        verified_discount_pct=verified_discount_pct,
        is_fake_discount=is_fake,
        fake_discount_reason=fake_msg,
        history_days_available=history_days,
        span_start=span_start,
        span_end=span_end,
        lowest_recorded=lowest_rec,
        highest_recorded=highest_rec,
        average_recorded=avg_rec,
        windows=windows,
    )

    # Base price score: deal score adjusted for fake discount
    deal_score = product_item.get("deal_score")
    if deal_score is None:
        try:
            deal_score = compute_deal_score(
                price=current_price,
                mrp=mrp,
                verified_discount=verified_discount_pct or 0.0,
                displayed_discount=displayed_discount_pct or 0.0,
                store_id=store_id,
            )
        except Exception:
            deal_score = 65.0

    sub_score = float(deal_score) if deal_score is not None else 60.0
    if is_fake:
        sub_score = max(15.0, sub_score - 30.0)

    return intel_model, round(min(100.0, max(0.0, sub_score)), 1)


def evaluate_product_pricing(product_item: Dict[str, Any]) -> Dict[str, Any]:
    """
    Backwards-compatible helper returning dictionary of price intelligence evaluation.
    """
    intel_model, sub_score = evaluate_single_product_pricing(product_item)
    return {
        "current_price": intel_model.current_price,
        "displayed_mrp": intel_model.displayed_mrp,
        "displayed_discount_pct": intel_model.displayed_discount_pct,
        "verified_discount_pct": intel_model.verified_discount_pct,
        "fake_discount_detected": intel_model.is_fake_discount,
        "fake_discount_reason": intel_model.fake_discount_reason,
        "history_depth": {
            "observed_days": intel_model.history_days_available,
            "sufficient": intel_model.history_days_available >= 7,
        },
        "price_sub_score": sub_score,
        "intel": intel_model,
    }


def compute_relative_price_scores(price_evals: List[Dict[str, Any]]) -> List[float]:
    """
    Computes peer-adjusted relative price scores across 2 to 4 products.
    """
    raw_scores = [p.get("price_sub_score", 60.0) for p in price_evals]
    prices = [p.get("current_price", 0.0) for p in price_evals]
    valid_p = [pr for pr in prices if pr > 0]

    if valid_p and min(valid_p) < max(valid_p):
        min_p = min(valid_p)
        max_p = max(valid_p)
        final_scores = []
        for idx, base in enumerate(raw_scores):
            cur = prices[idx]
            if cur > 0:
                affordability = 1.0 - ((cur - min_p) / (max_p - min_p))
                blended = (base * 0.70) + ((50.0 + (affordability * 50.0)) * 0.30)
                final_scores.append(round(min(100.0, max(0.0, blended)), 1))
            else:
                final_scores.append(base)
        return final_scores
    return raw_scores


def build_price_comparison_block(
    products: List[Dict[str, Any]],
) -> Tuple[PriceComparisonBlock, List[float]]:
    """
    Builds aligned historical date series across 2 to 4 products and price sub-scores.
    """
    stats_map: Dict[str, ProductPriceIntel] = {}
    raw_sub_scores: List[float] = []
    prices_list: List[float] = []

    all_dates = set()
    product_series_maps = {}

    for p in products:
        vk = p["variant_key"]
        intel, sc = evaluate_single_product_pricing(p)
        stats_map[vk] = intel
        raw_sub_scores.append(sc)
        prices_list.append(intel.current_price)

        day_to_price = {}
        for s in (p.get("price_history_series") or []):
            d = s.get("day")
            if d and s.get("min_price") is not None:
                day_to_price[d] = float(s["min_price"])
                all_dates.add(d)
        product_series_maps[vk] = day_to_price

    aligned_series: List[AlignedPricePoint] = []
    for d in sorted(all_dates):
        pt_prices = {}
        for p in products:
            vk = p["variant_key"]
            pt_prices[vk] = product_series_maps[vk].get(d)
        aligned_series.append(AlignedPricePoint(date=d, prices=pt_prices))

    valid_p = [pr for pr in prices_list if pr > 0]
    final_scores = []
    if valid_p and min(valid_p) < max(valid_p):
        min_p = min(valid_p)
        max_p = max(valid_p)
        for idx, base in enumerate(raw_sub_scores):
            cur = prices_list[idx]
            if cur > 0:
                affordability = 1.0 - ((cur - min_p) / (max_p - min_p))
                blended = (base * 0.70) + ((50.0 + (affordability * 50.0)) * 0.30)
                final_scores.append(round(min(100.0, max(0.0, blended)), 1))
            else:
                final_scores.append(base)
    else:
        final_scores = raw_sub_scores

    h_days = [intel.history_days_available for intel in stats_map.values()]

    block = PriceComparisonBlock(
        date_aligned_series=aligned_series,
        stats_per_product=stats_map,
        history_days_available_min=min(h_days) if h_days else 0,
        history_days_available_max=max(h_days) if h_days else 0,
    )
    return block, final_scores
