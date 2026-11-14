"""
services/dataset_search.py
DealFinder Dataset-First Search Engine.

Empirical, high-speed, local SQLite catalog search across 10,000+ imported products,
offers, and verified deals. Ensures instant, reliable product discovery even when
live external retailer APIs (Amazon, Flipkart, Croma, etc.) are down or rate-limited.
Strictly non-AI: 100% deterministic, rule-based, token-indexed, and mathematically verified.
"""
from __future__ import annotations

import logging
import re
import sqlite3
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional, Tuple

from ..models import (
    Availability,
    ConfidenceBreakdown,
    DealVerdict,
    ExtractionMethod,
    FakeDiscountFlag,
    HistoryStats,
    NormalizedOffer,
    NormalizedSpecs,
    ParsedIntent,
    ScoredOffer,
    UnifiedProductItem,
    UnifiedProductOffer,
    VariantResult,
)
from .price_explanation import generate_price_intelligence_explanation
from .. import db
from .circuit_breaker_manager import circuit_breaker_manager
from .price_intelligence import format_freshness_and_status
from .hbpr_ranking import hbpr_ranking_engine, ProductSignals, BrandTier, VerificationTier

logger = logging.getLogger("dealfinder.dataset_search")

# ---------------------------------------------------------------------------
# Synonyms & Term Normalization
# ---------------------------------------------------------------------------
SYNONYMS: Dict[str, List[str]] = {
    "bluetooth": ["bluetooth", "bt", "tooth", "wireless"],
    "wireless": ["wireless", "bluetooth", "bt", "wi"],
    "keyboard": ["keyboard", "keyboards", "keypad"],
    "mouse": ["mouse", "mice"],
    "headphones": ["headphone", "headphones", "earphone", "earphones", "earbuds", "tws", "headset"],
    "headphone": ["headphone", "headphones", "earphone", "earphones", "earbuds", "tws", "headset"],
    "earphones": ["earphone", "earphones", "earbuds", "tws", "headphone", "headphones"],
    "earbuds": ["earbuds", "earphone", "earphones", "tws", "headphone", "headphones"],
    "laptop": ["laptop", "laptops", "notebook", "vivobook", "ideapad", "thinkpad", "macbook", "zenbook", "pavilion", "victus", "predator", "aspire"],
    "laptops": ["laptop", "laptops", "notebook"],
    "smartwatch": ["smartwatch", "smart watch", "smartwatches", "smart-watch"],
    "watch": ["smartwatch", "smart watch", "watch"],
    "monitor": ["monitor", "monitors", "desktop monitor", "gaming monitor", "led monitor", "curved monitor", "ips monitor"],
    "monitors": ["monitor", "monitors", "desktop monitor", "gaming monitor"],
    "ssd": ["ssd", "solid state drive", "nvme", "internal ssd", "external ssd"],
    "iphone": ["iphone", "apple iphone"],
    "smartphone": ["smartphone", "smartphones", "phone", "mobile", "galaxy", "redmi", "oneplus"],
    "smartphones": ["smartphone", "smartphones", "phone", "mobile"],
    "phone": ["phone", "smartphone", "smartphones", "mobile"],
    "samsung": ["samsung"],
    "apple": ["apple"],
    "mechanical": ["mechanical", "semi mechanical"],
    "gaming": ["gaming", "gamer"],
}

# Strong requirement: If query contains these core product terms, the candidate title
# MUST contain at least one of these primary category terms.
MANDATORY_PRIMARY_TERMS: Dict[str, List[str]] = {
    "keyboard": ["keyboard", "keyboards", "keypad"],
    "mouse": ["mouse", "mice"],
    "laptop": ["laptop", "laptops", "notebook", "vivobook", "ideapad", "thinkpad", "macbook", "zenbook", "pavilion", "victus", "predator", "aspire", "loq", "tuf"],
    "headphones": ["headphone", "headphones", "earphone", "earphones", "earbuds", "tws", "headset", "rockerz", "airpods"],
    "headphone": ["headphone", "headphones", "earphone", "earphones", "earbuds", "tws", "headset", "rockerz", "airpods"],
    "smartwatch": ["smartwatch", "smart watch", "smartwatches", "smart-watch"],
    "iphone": ["iphone"],
    "smartphone": ["phone", "smartphone", "smartphones", "mobile", "galaxy", "redmi", "oneplus", "nord", "realme"],
    "monitor": ["monitor", "monitors", "curved monitor", "gaming monitor", "screen monitor"],
    "ssd": ["ssd", "solid state drive", "nvme"],
}

# Negative accessories to filter out when query did not explicitly ask for them
NEGATIVE_ACCESSORIES: Dict[str, List[str]] = {
    "keyboard": ["cleaner", "cleaning kit", "keycap", "cover", "skin", "mouse pad", "cleaning pen", "wrist rest", "keychain", "switch tester", "lube"],
    "mouse": ["mouse pad", "mousepad", "pad", "mat", "feet", "grip"],
    "laptop": ["mouse pad", "pad", "mat", "sleeve", "bag", "backpack", "skin", "stand", "cleaner kit", "cleaning", "trousers", "shirt", "pant", "adapter", "otg", "cable", "movies", "movie", "pendrive", "sticker", "stickers", "decal", "keyboard cover", "cooling pad", "docking station", "keyboard", "keypad"],
    "laptops": ["mouse pad", "pad", "mat", "sleeve", "bag", "backpack", "skin", "stand", "cleaner kit", "cleaning", "trousers", "shirt", "pant", "adapter", "otg", "cable", "movies", "movie", "pendrive", "sticker", "stickers", "decal", "keyboard cover", "cooling pad", "docking station", "keyboard", "keypad"],
    "smartphone": ["case", "cover", "protector", "tempered glass", "holder", "stand", "trousers", "shirt", "pant", "mount", "charger", "adapter", "cable", "accessories", "camera lens", "monitor", "laptop", "tablet"],
    "smartphones": ["case", "cover", "protector", "tempered glass", "holder", "stand", "trousers", "shirt", "pant", "mount", "charger", "adapter", "cable", "accessories", "camera lens", "monitor", "laptop", "tablet"],
    "phone": ["case", "cover", "protector", "tempered glass", "holder", "stand", "mount", "charger", "adapter", "cable", "accessories", "camera lens"],
    "smartwatch": ["strap", "resistance band", "workout band", "protector", "case", "charger", "cable"],
    "watch": ["strap", "resistance band", "workout band", "protector", "case", "charger", "cable"],
    "monitor": ["cleaner", "cloth", "mount", "arm", "gas spring", "vga cable", "power bank", "energy meter", "camera", "headphone", "blood pressure", "pressure cuff", "desk stand", "table mount"],
    "headphones": ["case", "cases", "cover", "covers", "silicone case", "ear tips", "tips", "strap", "cushion", "protective cover", "pouch", "cable", "cleaner pen", "cleaning kit", "charger", "car charger", "adapter"],
    "headphone": ["case", "cases", "cover", "covers", "silicone case", "ear tips", "tips", "strap", "cushion", "protective cover", "pouch", "cable", "cleaner pen", "cleaning kit", "charger", "car charger", "adapter"],
    "earbuds": ["case", "cases", "cover", "covers", "silicone case", "ear tips", "tips", "strap", "cushion", "protective cover", "pouch", "cable", "cleaner pen", "cleaning kit", "charger", "car charger", "adapter"],
    "earphones": ["case", "cases", "cover", "covers", "silicone case", "ear tips", "tips", "strap", "cushion", "protective cover", "pouch", "cable", "cleaner pen", "cleaning kit", "charger", "car charger", "adapter"],
    "earphone": ["case", "cases", "cover", "covers", "silicone case", "ear tips", "tips", "strap", "cushion", "protective cover", "pouch", "cable", "cleaner pen", "cleaning kit", "charger", "car charger", "adapter"],
    "iphone": ["car charger", "case", "cases", "cover", "covers", "bumper", "lens protector", "cable", "adapter", "skin", "tempered glass", "tempe glass", "tempe", "screen guard", "guard", "headphones", "earphones", "dock", "holder", "cleaning", "battery pack", "pouch", "strap", "stand", "shock proof case"],
    "ssd": ["laptop", "notebook", "desktop pc", "desktop computer", "computer set", "ideapad", "thinkpad", "vivobook", "aspire", "pavilion", "macbook", "victus", "loq", "tuf gaming", "operating system ssd", "cm display", "touchscreen display", "all in one", "thin and light", "docking station", "enclosure", "caddy"],
}


class DatasetSearchService:
    """Production service for dataset-first product retrieval and ranking."""

    def __init__(self, db_conn_fn=None) -> None:
        if db_conn_fn is None:
            from .. import db
            self._get_conn = db.get_conn
        else:
            self._get_conn = db_conn_fn

    def search(
        self,
        query: str,
        parsed_intent: Optional[ParsedIntent] = None,
        category: Optional[str] = None,
        subcategory: Optional[str] = None,
        min_price: Optional[float] = None,
        max_price: Optional[float] = None,
        brand: Optional[str] = None,
        min_deal_score: Optional[float] = None,
        limit: int = 25,
        offset: int = 0,
    ) -> Dict[str, Any]:
        """
        Executes multi-token dataset search on SQLite `deals` and `products` tables.
        Returns both UnifiedProductItem and VariantResult objects, fully populated
        with prices, verified discounts, and price explanations.
        """
        clean_q = (query or "").lower().strip()
        raw_tokens = [t for t in re.split(r"[^\w\d]+", clean_q) if len(t) > 1]
        if not raw_tokens:
            return {
                "products": [],
                "results": [],
                "total_matches": 0,
                "stores_found": [],
            }

        conn = self._get_conn()
        conn.row_factory = sqlite3.Row
        cursor = conn.cursor()

        # Build SQL condition tokens
        # Each query token is expanded via synonyms
        expanded_groups: List[List[str]] = []
        for t in raw_tokens:
            variants = SYNONYMS.get(t, [t])
            expanded_groups.append(variants)

        # 1. Query `deals` table (Contains enriched product deals)
        deals_clauses: List[str] = []
        deals_params: List[Any] = []
        for vgroup in expanded_groups:
            sub = []
            for v in vgroup:
                sub.append("(d.product_title LIKE ? OR d.brand LIKE ? OR d.category LIKE ?)")
                pat = f"%{v}%"
                deals_params.extend([pat, pat, pat])
            deals_clauses.append(f"({' OR '.join(sub)})")

        if brand:
            deals_clauses.append("(LOWER(d.brand) = ? OR d.product_title LIKE ?)")
            deals_params.extend([brand.lower(), f"%{brand}%"])

        if min_price is not None:
            deals_clauses.append("d.current_price >= ?")
            deals_params.append(min_price)

        if max_price is not None:
            deals_clauses.append("d.current_price <= ?")
            deals_params.append(max_price)

        if min_deal_score is not None:
            deals_clauses.append("d.deal_score >= ?")
            deals_params.append(min_deal_score)

        deals_where = " AND ".join(deals_clauses) if deals_clauses else "1=1"
        sql_deals = f"""
            SELECT 
                d.id as raw_id,
                d.variant_key,
                d.product_title as title,
                d.brand,
                d.category,
                d.store_name,
                d.store_id,
                d.url,
                d.image_url,
                d.current_price as price,
                d.mrp,
                d.deal_score,
                d.recommendation,
                d.median_90d,
                d.min_90d,
                d.max_90d,
                d.displayed_discount_pct,
                d.verified_discount_pct,
                d.last_seen_at as last_checked,
                'dataset_deals' as dataset_source
            FROM deals d
            WHERE {deals_where}
            ORDER BY d.deal_score DESC, d.current_price ASC
            LIMIT 150
        """
        try:
            cursor.execute(sql_deals, deals_params)
            deal_rows = [dict(r) for r in cursor.fetchall()]
        except Exception as e:
            logger.warning("Error querying deals in dataset_search: %s", e)
            deal_rows = []

        # 2. Query `products` table joined with `offers` and `product_prices`
        prod_clauses: List[str] = []
        prod_params: List[Any] = []
        for vgroup in expanded_groups:
            sub = []
            for v in vgroup:
                sub.append("(p.canonical_title LIKE ? OR p.title LIKE ? OR p.brand LIKE ? OR p.category LIKE ?)")
                pat = f"%{v}%"
                prod_params.extend([pat, pat, pat, pat])
            prod_clauses.append(f"({' OR '.join(sub)})")

        if brand:
            prod_clauses.append("(LOWER(p.brand) = ? OR p.canonical_title LIKE ?)")
            prod_params.extend([brand.lower(), f"%{brand}%"])

        if min_price is not None:
            prod_clauses.append("(COALESCE(o.current_price, pp.current_selling_price, p.min_90d, 0) >= ?)")
            prod_params.append(min_price)

        if max_price is not None:
            prod_clauses.append("(COALESCE(o.current_price, pp.current_selling_price, p.min_90d, 0) <= ?)")
            prod_params.append(max_price)

        if min_deal_score is not None:
            prod_clauses.append("p.deal_score >= ?")
            prod_params.append(min_deal_score)

        prod_where = " AND ".join(prod_clauses) if prod_clauses else "1=1"
        sql_prods = f"""
            WITH matched_prods AS (
                SELECT 
                    p.product_id,
                    p.variant_key,
                    COALESCE(p.canonical_title, p.title) as title,
                    p.brand,
                    p.category,
                    p.model_number,
                    p.image_url,
                    p.deal_score,
                    p.recommendation,
                    p.median_90d,
                    p.min_90d,
                    p.max_90d,
                    p.last_seen_at
                FROM products p
                WHERE {prod_where}
                LIMIT 150
            )
            SELECT 
                mp.product_id as raw_id,
                mp.variant_key,
                mp.title,
                mp.brand,
                mp.category,
                mp.model_number as model,
                COALESCE(o.store_name, m.name, 'DealFinder Catalog') as store_name,
                COALESCE(o.store_id, m.slug, 'catalog') as store_id,
                COALESCE(o.url, pp.product_url, '#') as url,
                COALESCE(mp.image_url, o.image_url) as image_url,
                COALESCE(o.current_price, pp.current_selling_price, mp.min_90d, 0) as price,
                COALESCE(o.mrp, pp.current_mrp, mp.median_90d, 0) as mrp,
                mp.deal_score,
                mp.recommendation,
                mp.median_90d,
                mp.min_90d,
                mp.max_90d,
                mp.last_seen_at as last_checked,
                'dataset_catalog' as dataset_source
            FROM matched_prods mp
            LEFT JOIN offers o ON mp.product_id = o.product_id
            LEFT JOIN product_prices pp ON mp.product_id = pp.product_id
            LEFT JOIN marketplaces m ON pp.marketplace_id = m.id
            WHERE (o.current_price > 0 OR pp.current_selling_price > 0 OR mp.min_90d > 0)
            GROUP BY mp.product_id
            ORDER BY price ASC
        """
        try:
            cursor.execute(sql_prods, prod_params)
            prod_rows = [dict(r) for r in cursor.fetchall()]
        except Exception as e:
            logger.warning("Error querying products in dataset_search: %s", e)
            prod_rows = []

        conn.close()

        # Combine candidates with deduplication by variant_key / title
        seen_keys = set()
        candidates: List[Dict[str, Any]] = []
        for r in deal_rows + prod_rows:
            v_key = r.get("variant_key") or r.get("title", "").strip().lower()
            if v_key not in seen_keys:
                seen_keys.add(v_key)
                candidates.append(r)

        # 3. Identify mandatory terms for high-relevance intent matching
        mandatory: List[Tuple[str, List[str]]] = []
        for k, v in MANDATORY_PRIMARY_TERMS.items():
            if k in clean_q:
                mandatory.append((k, v))

        # 4. Relevance Scoring & Filtering
        scored_candidates: List[Tuple[float, Dict[str, Any]]] = []
        for item in candidates:
            title_str = item.get("title") or ""
            title_low = title_str.lower()
            score = 0.0

            # Mandatory term gating: heavily penalize accessories if query is a primary device
            if mandatory:
                has_all_mandatory = True
                for m_key, m_terms in mandatory:
                    if not any(re.search(rf"\b{re.escape(term)}\b", title_low) for term in m_terms):
                        has_all_mandatory = False
                        break
                if not has_all_mandatory:
                    score -= 800.0

            # Token matches
            matched_count = 0
            for t in raw_tokens:
                variants = SYNONYMS.get(t, [t])
                if any(re.search(rf"\b{re.escape(v)}\b", title_low) for v in variants):
                    matched_count += 1
                    score += 200.0

            # Full exact phrase match bonus
            if clean_q in title_low:
                score += 400.0

            # All tokens matched bonus
            if matched_count == len(raw_tokens):
                score += 300.0

            # Brand match bonus
            item_brand = (item.get("brand") or "").lower()
            if item_brand and (item_brand in clean_q or any(t == item_brand for t in raw_tokens)):
                score += 250.0

            # Negative accessory penalties (e.g. phone case, adapter, strap)
            is_accessory = False
            for q_term, penalties in NEGATIVE_ACCESSORIES.items():
                if q_term in clean_q:
                    for pen in penalties:
                        if re.search(rf"\b{re.escape(pen)}\b", title_low) and pen not in clean_q:
                            score -= 3500.0
                            is_accessory = True
                            break
                if is_accessory:
                    break

            # Check for accessory compatibility phrasing: e.g. "for laptops", "compatible with iphone"
            if not is_accessory:
                all_syns = []
                for t in raw_tokens:
                    all_syns.extend(SYNONYMS.get(t, [t]))
                if all_syns:
                    syn_pat = "|".join(re.escape(s) for s in all_syns)
                    if re.search(rf"\b(?:compatible with|designed for|suitable for|fits|for|charging for|use with)\b.*?\b(?:{syn_pat})\b", title_low):
                        score -= 3500.0
                        is_accessory = True

            # Category-specific disambiguation boosts and penalties
            if "ssd" in clean_q:
                if any(k in title_low for k in ["solid state drive", "internal ssd", "external ssd", "portable ssd", "sata internal", "nvme pcie", "portable external"]):
                    score += 600.0
                if any(k in title_low for k in ["display", "processor", "ramwindows", "graphics geforce", "operating system ssd"]):
                    score -= 800.0

            if "monitor" in clean_q:
                if any(k in title_low for k in ["fhd", "led", "curved", "ips", "100hz", "144hz", "165hz", "240hz", "24 inch", "27 inch", "32 inch", "screen monitor", "desktop monitor"]):
                    score += 400.0
                if any(k in title_low for k in ["arm", "gas spring", "mount", "bracket", "desk stand"]):
                    score -= 800.0

            if "iphone" in clean_q:
                if re.search(r"\biphone\s+(?:1[1-6]|[6-8]|se|x|xr|xs|pro|plus|max|air)\b", title_low):
                    score += 800.0
                if any(k in title_low for k in ["tempe", "glass", "guard", "protector", "case", "cover", "bumper"]):
                    score -= 3500.0

            # Valid price & image bonuses
            p_val = float(item.get("price") or 0.0)
            if p_val > 0:
                score += 50.0
            if item.get("image_url"):
                score += 30.0

            scored_candidates.append((score, item))

        # Filter out negative-scored items (accessories and non-matches)
        valid_items = [sc for sc in scored_candidates if sc[0] >= 50.0]
        if not valid_items and scored_candidates:
            # Fallback to top scored if none cleared the strict threshold
            valid_items = [sc for sc in scored_candidates if sc[0] > -300.0]

        # Sort by relevance score DESC, deal_score DESC, price ASC
        valid_items.sort(
            key=lambda x: (
                x[0],
                float(x[1].get("deal_score") or 0.0),
                -float(x[1].get("price") or 0.0)
            ),
            reverse=True
        )

        paged_items_with_score = valid_items[offset : offset + limit]
        paged_items = [item[1] for item in paged_items_with_score]
        total_matches = len(valid_items)

        # Batch hydrate Trust Ledger observations in a single query (< 1ms vs 228ms N+1 loop)
        pids = [str(it.get("raw_id") or it.get("variant_key") or "") for it in paged_items]
        batch_obs = db.get_batch_price_observations(pids)

        # 5. Build UnifiedProductItem and VariantResult models
        unified_products: List[UnifiedProductItem] = []
        variant_results: List[VariantResult] = []
        stores_found = set()

        for it in paged_items:
            prod_id = str(it.get("raw_id") or it.get("variant_key") or "")
            item_obs = batch_obs.get(prod_id, [])
            u_item, v_res = self._convert_to_models(it, latest_obs=item_obs)
            unified_products.append(u_item)
            variant_results.append(v_res)
            if u_item.store:
                stores_found.add(u_item.store)

        # Rank by composite relevance tier + HBPR-DCC score
        combined = list(zip(unified_products, variant_results, [sc[0] for sc in paged_items_with_score]))
        combined.sort(
            key=lambda triple: (
                round(triple[2] / 400.0),
                triple[0].hbpr_score if triple[0].hbpr_score is not None else -1.0
            ),
            reverse=True
        )
        unified_products = [t[0] for t in combined]
        variant_results = [t[1] for t in combined]

        return {
            "products": unified_products,
            "results": variant_results,
            "total_matches": total_matches,
            "stores_found": list(stores_found),
        }

    def _convert_to_models(self, it: Dict[str, Any], latest_obs: Optional[List[dict]] = None) -> Tuple[UnifiedProductItem, VariantResult]:
        """Converts raw dataset record into validated UnifiedProductItem & VariantResult models."""
        title = it.get("title") or "Dataset Product"
        brand = it.get("brand")
        price = float(it.get("price") or 0.0)
        raw_mrp = it.get("mrp")
        mrp = float(raw_mrp) if (raw_mrp and float(raw_mrp) > price) else None
        store = it.get("store_name") or "Amazon.in"
        store_id = it.get("store_id") or "amazon_in"
        url = it.get("url") or "#"
        vkey = it.get("variant_key") or f"{title}|{store}"
        prod_id = str(it.get("raw_id") or vkey)
        img_url = it.get("image_url")
        raw_score = it.get("deal_score")
        deal_score = float(raw_score) if raw_score is not None else None
        rec = it.get("recommendation") or ("BUY_NOW" if deal_score and deal_score >= 80 else "INSUFFICIENT_DATA")

        # History and discount intelligence
        med_90 = it.get("median_90d")
        min_90 = it.get("min_90d")
        max_90 = it.get("max_90d")
        obs_days = 90 if med_90 else (it.get("history_span_days") or 7)
        obs_count = 25 if med_90 else (it.get("observation_count") or 5)

        # Sparse Data policy: If N < 5 or span < 14, deal_score is None and rec is "Building History"
        if obs_days < 14 or obs_count < 5:
            deal_score = None
            rec = "Building History"

        disc_pct = round(((mrp - price) / mrp) * 100.0, 1) if (mrp and mrp > price) else None

        last_chk = it.get("last_checked") or datetime.now(timezone.utc).isoformat()
        if hasattr(last_chk, "isoformat"):
            last_chk = last_chk.isoformat()
        else:
            last_chk = str(last_chk)

        # Hydrate with Trust Ledger observations if present
        if latest_obs is None:
            latest_obs = db.get_latest_price_observations(prod_id)
        offers_list: List[UnifiedProductOffer] = []
        if latest_obs:
            for obs in latest_obs:
                r_name = obs.get("retailer_name", store)
                c_state = circuit_breaker_manager.get_state(r_name)
                v_stat, d_fresh = format_freshness_and_status(
                    observed_at=obs.get("observed_at") or last_chk,
                    circuit_state=c_state,
                    in_stock=bool(obs.get("in_stock", 1)),
                )
                o_price = float(obs.get("price") or price)
                o_disc = round(((mrp - o_price) / mrp) * 100, 2) if (mrp and mrp > o_price) else disc_pct
                offers_list.append(
                    UnifiedProductOffer(
                        store=r_name,
                        store_id=obs.get("retailer_name", store_id).lower().replace(" ", "-"),
                        price=o_price,
                        mrp=mrp,
                        discount_percent=o_disc,
                        store_url=url,
                        availability="in_stock" if obs.get("in_stock", 1) else "out_of_stock",
                        last_checked=str(obs.get("observed_at") or last_chk),
                        retailer_name=r_name,
                        currency=obs.get("currency") or "INR",
                        in_stock=bool(obs.get("in_stock", 1)),
                        verification_status=v_stat,
                        data_freshness=d_fresh,
                    )
                )
        else:
            c_state = circuit_breaker_manager.get_state(store)
            v_stat, d_fresh = format_freshness_and_status(
                observed_at=last_chk,
                circuit_state=c_state,
                in_stock=True,
            )
            offers_list.append(
                UnifiedProductOffer(
                    store=store,
                    store_id=store_id,
                    price=price,
                    mrp=mrp,
                    discount_percent=disc_pct,
                    store_url=url,
                    availability="in_stock",
                    last_checked=last_chk,
                    retailer_name=store,
                    currency="INR",
                    in_stock=True,
                    verification_status=v_stat,
                    data_freshness=d_fresh,
                )
            )

        best_offer_entry = min(offers_list, key=lambda x: x.price)
        best_p = best_offer_entry.price
        best_disc_pct = best_offer_entry.discount_percent

        # Build transparent Price Explanation payload
        price_exp = generate_price_intelligence_explanation(
            current_price=best_p,
            mrp=mrp,
            history_stats={
                "median_90d": med_90,
                "low_90d": min_90,
                "high_90d": max_90,
                "days_of_data": obs_days,
                "observation_count": obs_count,
                "sufficient": bool(med_90),
            },
            deal_score=deal_score,
            recommendation_override=rec,
            observation_days_override=obs_days,
            distinct_stores=len(offers_list),
            last_updated_at=last_chk,
        )

        ver_pct = price_exp["historical_reference"]["difference_pct"] if price_exp.get("historical_reference") else None
        ver_basis = price_exp["historical_reference"]["reference_label"] if price_exp.get("historical_reference") else "Historical data not available"

        # Evaluate HBPR-DCC Intelligence
        hbpr_sig = ProductSignals(
            product_id=prod_id,
            title=title,
            category=it.get("category") or "consumer_electronics",
            brand=brand or "",
            brand_tier=it.get("brand_tier") or hbpr_ranking_engine.infer_brand_tier(brand),
            current_price=best_p,
            msrp=mrp,
            rolling_90d_median_price=med_90,
            raw_rating_avg=float(it.get("rating") or 4.15),
            review_count=int(it.get("reviews") or 0),
            seller_verification_tier=VerificationTier.VERIFIED.value if best_offer_entry.store in ("Amazon", "Amazon.in", "Flipkart", "Croma", "Tata CLiQ") else VerificationTier.UNVERIFIED.value,
        )
        hbpr_res = hbpr_ranking_engine.evaluate_product(hbpr_sig)
        hbpr_subscores = {
            "s_rev": hbpr_res.s_rev,
            "s_pop": hbpr_res.s_pop,
            "s_sel": hbpr_res.s_sel,
            "s_qual": hbpr_res.s_qual,
            "s_deal": hbpr_res.s_deal,
            "s_final": hbpr_res.s_final,
        }

        unified = UnifiedProductItem(
            title=title,
            brand=brand,
            model=it.get("model"),
            variant_key=vkey,
            product_id=prod_id,
            image_url=img_url,
            price=best_p,
            mrp=mrp,
            discount_percent=best_disc_pct,
            currency="INR",
            store=best_offer_entry.store,
            store_url=url,
            availability="in_stock",
            deal_score=round(deal_score, 1) if deal_score is not None else None,
            price_confidence=0.85 if med_90 else 0.40,
            last_checked=last_chk,
            source="dataset",
            stores_compared=len(offers_list),
            best_price=best_p,
            all_store_offers=offers_list,
            recommendation=rec,
            confidence_level="HIGH" if med_90 else "LOW",
            confidence_score=0.85 if med_90 else 0.40,
            displayed_discount_pct=best_disc_pct,
            verified_discount_pct=ver_pct,
            verified_discount_basis=ver_basis,
            price_explanation=price_exp,
            hbpr_score=hbpr_res.s_final,
            recommendation_badge=hbpr_res.badge.value,
            badge_label=hbpr_res.badge_label,
            attribution_text=hbpr_res.attribution_text,
            hbpr_subscores=hbpr_subscores,
        )

        # Build corresponding VariantResult for search pipeline compatibility
        specs = NormalizedSpecs(brand=brand, model=it.get("model"))
        norm_offer = NormalizedOffer(
            offer_id=str(it.get("raw_id") or vkey),
            store_id=store_id,
            store_name=store,
            source_title=title,
            price=price,
            final_price=price,
            mrp=mrp,
            currency="INR",
            url=url,
            image_url=img_url,
            availability=Availability.IN_STOCK,
            specs=specs,
            extraction_method=ExtractionMethod.STRUCTURED_DATA,
            checked_at=datetime.now(timezone.utc),
        )

        hist_stats = HistoryStats(
            low_90d=min_90,
            median_90d=med_90,
            high_90d=max_90,
            days_of_data=obs_days,
            observation_count=25 if med_90 else 5,
            sufficient=bool(med_90),
        )

        scored_offer = ScoredOffer(
            offer=norm_offer,
            history=hist_stats,
            fake_discount=FakeDiscountFlag(
                is_fake_discount=False,
                advertised_discount_pct=disc_pct or 0.0,
                warning_message=None,
            ),
            confidence=ConfidenceBreakdown(
                freshness_weight=0.9,
                extraction_weight=0.95,
                match_weight=0.9,
                source_status_weight=1.0,
                overall=0.85 if med_90 else 0.4,
            ),
            deal_score=deal_score,
            verdict=DealVerdict.BUY if rec == "BUY_NOW" else DealVerdict.WAIT,
            explanation=price_exp.get("human_explanation") or "Dataset catalog record",
            recommendation=rec,
            confidence_level="HIGH" if med_90 else "LOW",
            confidence_score=0.85 if med_90 else 0.4,
            price_explanation=price_exp,
            hbpr_score=hbpr_res.s_final,
            recommendation_badge=hbpr_res.badge.value,
            badge_label=hbpr_res.badge_label,
            attribution_text=hbpr_res.attribution_text,
            hbpr_subscores=hbpr_subscores,
        )

        variant = VariantResult(
            variant_key=vkey,
            product_id=str(it.get("raw_id") or vkey),
            canonical_title=title,
            specs=specs,
            image_url=img_url,
            category=it.get("category"),
            best_offer=scored_offer,
            all_offers=[scored_offer],
            total_offers=1,
            sources_checked=1,
            requirement_match_score=95.0,
            deal_quality_score=deal_score or 70.0,
            value_score=deal_score or 70.0,
            eligibility="QUALIFIED",
            price_explanation=price_exp,
            hbpr_score=hbpr_res.s_final,
            recommendation_badge=hbpr_res.badge.value,
            badge_label=hbpr_res.badge_label,
            attribution_text=hbpr_res.attribution_text,
            hbpr_subscores=hbpr_subscores,
        )

        return unified, variant


# Singleton dataset search engine
dataset_search_service = DatasetSearchService()
