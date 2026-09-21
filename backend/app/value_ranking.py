"""
Value Ranking Engine: "Better Product For Your Money" (Phase 4.3)
Applies per-category weighted scoring ONLY for category-shaped queries
(e.g., "laptop under 60000", "smartphones", "4k tv"), retaining deal-score/price
ranking for named-product queries ("iPhone 16", "Sony WH-1000XM5").
"""
from __future__ import annotations

import re
from typing import List, Optional

from .models import NormalizedSpecs, ParsedIntent, VariantResult

CATEGORY_WEIGHTS = {
    "laptops": {
        "ram": 0.30,
        "gpu": 0.30,
        "screen": 0.15,
        "price": 0.25,
    },
    "smartphones": {
        "ram": 0.25,
        "storage": 0.25,
        "price": 0.30,
        "score": 0.20,
    },
    "tvs": {
        "screen": 0.40,
        "price": 0.40,
        "score": 0.20,
    },
}


def is_category_shaped_query(intent: ParsedIntent) -> bool:
    """Return True only if query is generic category-shaped rather than named product."""
    if not intent.category:
        return False
    # If brand or model terms are specified, this is a named product query
    if intent.brand:
        return False
    if intent.model_terms and len(intent.model_terms) > 0:
        return False
    return True


def _score_ram(ram_str: Optional[str]) -> float:
    if not ram_str:
        return 40.0
    m = re.search(r"(\d+)\s*gb", ram_str, re.I)
    if not m:
        return 40.0
    gb = int(m.group(1))
    if gb >= 32:
        return 100.0
    if gb >= 16:
        return 85.0
    if gb >= 12:
        return 75.0
    if gb >= 8:
        return 60.0
    if gb >= 6:
        return 50.0
    return 30.0


def _score_storage(storage_str: Optional[str]) -> float:
    if not storage_str:
        return 40.0
    if "tb" in storage_str.lower():
        return 100.0
    m = re.search(r"(\d+)\s*gb", storage_str, re.I)
    if not m:
        return 40.0
    gb = int(m.group(1))
    if gb >= 512:
        return 100.0
    if gb >= 256:
        return 85.0
    if gb >= 128:
        return 70.0
    if gb >= 64:
        return 50.0
    return 30.0


def _score_gpu(gpu_str: Optional[str]) -> float:
    if not gpu_str:
        return 35.0
    g = gpu_str.lower()
    if "4090" in g or "4080" in g:
        return 100.0
    if "4070" in g:
        return 95.0
    if "4060" in g:
        return 90.0
    if "4050" in g:
        return 80.0
    if "3060" in g or "3050" in g:
        return 70.0
    if "rtx" in g or "geforce" in g or "radeon" in g:
        return 65.0
    return 40.0


def _score_screen(screen_str: Optional[str]) -> float:
    if not screen_str:
        return 50.0
    m = re.search(r"(\d+(?:\.\d+)?)", screen_str)
    if not m:
        return 50.0
    val = float(m.group(1))
    if val >= 65:
        return 100.0
    if val >= 55:
        return 90.0
    if val >= 43:
        return 75.0
    if val >= 15:
        return 70.0
    return 50.0


def calculate_value_score(
    specs: NormalizedSpecs,
    price: float,
    category: str,
    deal_score: Optional[float] = None,
    min_category_price: float = 10000.0,
    max_category_price: float = 150000.0,
) -> float:
    """Calculate composite value-for-money score (0-100) based on category weights."""
    cat_clean = category.lower().replace("-", "").replace(" ", "")
    # Map to one of the 3 primary value categories
    target_cat = None
    if "laptop" in cat_clean:
        target_cat = "laptops"
    elif "phone" in cat_clean or "mobile" in cat_clean:
        target_cat = "smartphones"
    elif "tv" in cat_clean or "television" in cat_clean:
        target_cat = "tvs"
    else:
        return deal_score if deal_score is not None else 50.0

    # Price score: cheaper within range scores higher
    norm_price = max(min_category_price, min(price, max_category_price))
    price_score = 100.0 - ((norm_price - min_category_price) / max(1.0, (max_category_price - min_category_price)) * 80.0)

    weights = CATEGORY_WEIGHTS[target_cat]
    total_score = 0.0

    if target_cat == "laptops":
        total_score += _score_ram(specs.ram) * weights["ram"]
        total_score += _score_gpu(specs.gpu) * weights["gpu"]
        total_score += _score_screen(specs.screen_size) * weights["screen"]
        total_score += price_score * weights["price"]
    elif target_cat == "smartphones":
        total_score += _score_ram(specs.ram) * weights["ram"]
        total_score += _score_storage(specs.storage) * weights["storage"]
        total_score += price_score * weights["price"]
        total_score += (deal_score or 50.0) * weights["score"]
    elif target_cat == "tvs":
        total_score += _score_screen(specs.screen_size) * weights["screen"]
        total_score += price_score * weights["price"]
        total_score += (deal_score or 50.0) * weights["score"]

    return round(total_score, 1)


def rank_by_value(results: List[VariantResult], category: str) -> List[VariantResult]:
    """Rank category results by their value-for-money composite score."""
    if not results:
        return results

    def _get_price(r: VariantResult) -> float:
        best = getattr(r, "best_offer", None)
        offer = getattr(best, "offer", None)
        return float(getattr(offer, "final_price", 0.0) or 0.0)

    prices = [_get_price(r) for r in results if _get_price(r) > 0.0]
    min_p = min(prices) if prices else 0.0
    max_p = max(prices) if prices else 0.0

    def sort_key(r: VariantResult):
        best = getattr(r, "best_offer", None)
        offer = getattr(best, "offer", None)
        price = float(getattr(offer, "final_price", 0.0) or 0.0)
        deal_score = getattr(best, "deal_score", None)
        specs = getattr(r, "specs", None)
        return calculate_value_score(
            specs=specs,
            price=price,
            category=category,
            deal_score=deal_score,
            min_category_price=min_p,
            max_category_price=max_p,
        )

    return sorted(results, key=sort_key, reverse=True)
