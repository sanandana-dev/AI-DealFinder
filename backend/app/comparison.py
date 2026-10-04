"""
Product Comparison & Face-Off Service
Factual, side-by-side trade-off analysis between 2 to 4 product variants.
"""
from __future__ import annotations

import re
from typing import Any, Dict, List, Optional, Tuple


def _parse_number(val: Any) -> Optional[float]:
    """Parse numeric portion from values like '16GB', '5000mAh', '120Hz', 45000, '4.5'."""
    if val is None:
        return None
    if isinstance(val, (int, float)):
        return float(val)
    val_str = str(val).lower().replace(",", "").strip()
    # Check for TB
    if "tb" in val_str:
        m = re.search(r"(\d+(?:\.\d+)?)", val_str)
        if m:
            try:
                return float(m.group(1)) * 1024
            except ValueError:
                pass
    m = re.search(r"(\d+(?:\.\d+)?)", val_str)
    if m:
        try:
            return float(m.group(1))
        except ValueError:
            return None
    return None


def _extract_spec_from_title(title: str, spec_key: str) -> Optional[str]:
    """Deterministically extract missing specifications from canonical product title if explicitly mentioned."""
    if not title:
        return None
    t = title

    if spec_key == "ram":
        m = re.search(r"\b(\d{1,2})\s*(?:gb|g\s*ram)\b", t, re.I)
        if m:
            return f"{m.group(1)}GB"
        m_pair = re.search(r"\b(\d{1,2})\s*gb\b[ /+,]+\b(\d{2,4})\s*gb\b", t, re.I)
        if m_pair and int(m_pair.group(1)) in [2, 3, 4, 6, 8, 12, 16, 18, 24, 32, 64]:
            return f"{m_pair.group(1)}GB"
        m_alone = re.search(r"\b(\d{1,2})\s*gb\b", t, re.I)
        if m_alone and int(m_alone.group(1)) in [2, 3, 4, 6, 8, 12, 16, 18, 24, 32]:
            return f"{m_alone.group(1)}GB"
    elif spec_key == "storage":
        m_pair = re.search(r"\b(\d{1,2})\s*gb\b[ /+,]+\b(\d{2,4})\s*gb\b", t, re.I)
        if m_pair and int(m_pair.group(2)) in [32, 64, 128, 256, 512, 1024]:
            return f"{m_pair.group(2)}GB"
        m = re.search(r"\b(\d{2,4})\s*gb\s*(?:rom|storage)?\b", t, re.I)
        if m and int(m.group(1)) in [32, 64, 128, 256, 512, 1024]:
            return f"{m.group(1)}GB"
        m_tb = re.search(r"\b([12])\s*tb\b", t, re.I)
        if m_tb:
            return f"{m_tb.group(1)}TB"
    elif spec_key == "battery":
        m = re.search(r"\b(\d{4,5})\s*mah\b", t, re.I)
        if m:
            return f"{m.group(1)}mAh"
    elif spec_key == "camera":
        m = re.search(r"\b(\d{2,3})\s*mp\b", t, re.I)
        if m:
            return f"{m.group(1)}MP"
    elif spec_key in ("screen_size", "display"):
        m = re.search(r"\b(\d{1,2}(?:\.\d{1,2})?)\s*(?:inch|[\"″]|cm)\b", t, re.I)
        if m:
            return f'{m.group(1)}"'
        m_disp = re.search(r"\b(AMOLED|Super AMOLED|OLED|IPS LCD|Liquid Retina|Retina)\b", t, re.I)
        if m_disp:
            return m_disp.group(1)
    elif spec_key == "refresh_rate":
        m = re.search(r"\b(\d{2,3})\s*hz\b", t, re.I)
        if m:
            return f"{m.group(1)}Hz"
    elif spec_key == "network":
        if re.search(r"\b5g\b", t, re.I):
            return "5G"
        elif re.search(r"\b4g\b", t, re.I):
            return "4G LTE"
    elif spec_key in ("charging", "fast_charge"):
        m = re.search(r"\b(\d{2,3}\s*w)\b", t, re.I)
        if m:
            return m.group(1).upper().replace(" ", "")
    elif spec_key == "weight":
        m = re.search(r"\b(\d(?:\.\d+)?\s*(?:kg|g))\b", t, re.I)
        if m:
            return m.group(1).strip()
    elif spec_key == "os":
        if re.search(r"\b(iphone|ios|ipad)\b", t, re.I):
            return "iOS"
        elif re.search(r"\b(android)\b", t, re.I):
            return "Android"
        elif re.search(r"\b(windows 11|win 11)\b", t, re.I):
            return "Windows 11"
        elif re.search(r"\b(macbook|macos)\b", t, re.I):
            return "macOS"
    return None


CATEGORY_SPEC_FIELDS: Dict[str, List[Tuple[str, str]]] = {
    "mobiles": [
        ("brand", "Brand"),
        ("model", "Model"),
        ("display", "Display"),
        ("cpu", "Processor"),
        ("ram", "RAM"),
        ("storage", "Storage"),
        ("camera", "Camera"),
        ("battery", "Battery"),
        ("charging", "Fast Charging"),
        ("network", "5G / Network"),
        ("os", "Operating System"),
        ("color", "Color"),
    ],
    "laptops": [
        ("brand", "Brand"),
        ("cpu", "Processor"),
        ("gpu", "Graphics (GPU)"),
        ("ram", "RAM"),
        ("storage", "Storage"),
        ("screen_size", "Display Size"),
        ("refresh_rate", "Refresh Rate"),
        ("battery", "Battery"),
        ("weight", "Weight"),
        ("os", "Operating System"),
        ("color", "Color"),
    ],
    "fashion": [
        ("brand", "Brand"),
        ("fashion_size", "Size"),
        ("color", "Color"),
        ("material", "Material"),
        ("fashion_fit", "Fit"),
        ("gender", "Gender / Category"),
        ("fashion_style", "Style"),
        ("seller_name", "Seller / Merchant"),
    ],
    "electronics": [
        ("brand", "Brand"),
        ("model", "Model"),
        ("screen_size", "Screen Size"),
        ("ram", "RAM"),
        ("storage", "Storage"),
        ("cpu", "Processor"),
        ("gpu", "GPU"),
        ("color", "Color"),
    ],
    "general": [
        ("brand", "Brand"),
        ("model", "Model"),
        ("ram", "RAM"),
        ("storage", "Storage"),
        ("color", "Color"),
        ("screen_size", "Screen Size"),
    ],
}


def detect_comparison_category(products: List[Dict[str, Any]]) -> str:
    """Detect the predominant category among compared products."""
    cat_counts: Dict[str, int] = {}
    for p in products:
        c = (p.get("category") or "").lower().strip()
        t = (p.get("title") or "").lower().strip()
        if any(w in c or w in t for w in ["phone", "mobile", "smartphone", "iphone", "galaxy", "redmi", "oneplus", "realme", "pixel"]):
            cat = "mobiles"
        elif any(w in c or w in t for w in ["laptop", "notebook", "macbook", "thinkpad", "ideapad", "zenbook", "vivobook"]):
            cat = "laptops"
        elif any(w in c or w in t for w in ["fashion", "clothing", "shirt", "t-shirt", "kurta", "dress", "jeans", "trouser", "shoes", "sneakers"]):
            cat = "fashion"
        elif any(w in c or w in t for w in ["electronic", "headphone", "audio", "earbuds", "earphone", "tv", "television", "tablet", "ipad", "smartwatch"]):
            cat = "electronics"
        elif c in CATEGORY_SPEC_FIELDS:
            cat = c
        else:
            cat = "general"
        cat_counts[cat] = cat_counts.get(cat, 0) + 1

    if not cat_counts:
        return "general"
    return max(cat_counts.items(), key=lambda x: x[1])[0]


def resolve_product_spec(p: Dict[str, Any], key: str) -> Optional[str]:
    """Retrieve spec value cleanly without fabricating. Falls back to deterministic title extraction."""
    specs = p.get("specs") or {}
    val = specs.get(key)
    # Check alternate keys if missing
    if val is None or str(val).lower() in ["none", "null", ""]:
        if key == "display" and specs.get("screen_size"):
            val = specs.get("screen_size")
        elif key == "cpu" and specs.get("processor"):
            val = specs.get("processor")
        elif key == "processor" and specs.get("cpu"):
            val = specs.get("cpu")
        elif key == "fashion_size" and specs.get("size"):
            val = specs.get("size")
        elif key == "fashion_fit" and specs.get("fit"):
            val = specs.get("fit")
        elif key == "brand" and p.get("brand"):
            val = p.get("brand")

    # If still missing, check title regex
    if val is None or str(val).lower() in ["none", "null", ""]:
        val = _extract_spec_from_title(p.get("title", ""), key)

    if val is None or str(val).lower() in ["none", "null", ""]:
        return None
    return str(val).strip()


def build_comparison_explanation(a: Dict[str, Any], b: Dict[str, Any]) -> str:
    """Generate a factual, template-styled trade-off sentence between two products.
    
    Never fabricates certainty and emphasizes objective differences: price,
    historical deal score, verified discounts, and key specifications.
    """
    title_a = a.get("title") or a.get("canonical_title") or "Option A"
    title_b = b.get("title") or b.get("canonical_title") or "Option B"
    price_a = float(a.get("price") or a.get("current_price") or 0.0)
    price_b = float(b.get("price") or b.get("current_price") or 0.0)

    score_a = a.get("deal_score")
    score_b = b.get("deal_score")

    price_diff = abs(price_a - price_b)

    if price_a < price_b and price_a > 0:
        cheaper = title_a
        expensive = title_b
        savings = price_diff
        savings_pct = round((savings / price_b) * 100) if price_b > 0 else 0
        if score_a is not None and score_b is not None and score_a >= score_b:
            return (
                f"{cheaper} is ₹{savings:,.0f} ({savings_pct}%) cheaper than {expensive} "
                f"while securing a higher Deal Score ({score_a} vs {score_b})."
            )
        elif score_b is not None and score_a is not None and score_b > score_a:
            return (
                f"{cheaper} saves ₹{savings:,.0f}, but {expensive} has higher historical deal confidence "
                f"({score_b} vs {score_a})."
            )
        return f"{cheaper} is ₹{savings:,.0f} ({savings_pct}%) cheaper than {expensive}."
    elif price_b < price_a and price_b > 0:
        cheaper = title_b
        expensive = title_a
        savings = price_diff
        savings_pct = round((savings / price_a) * 100) if price_a > 0 else 0
        if score_b is not None and score_a is not None and score_b >= score_a:
            return (
                f"{cheaper} is ₹{savings:,.0f} ({savings_pct}%) cheaper than {expensive} "
                f"with a superior Deal Score ({score_b} vs {score_a})."
            )
        return f"{cheaper} is ₹{savings:,.0f} ({savings_pct}%) cheaper than {expensive}."
    else:
        # Equal price
        if score_a is not None and score_b is not None and score_a != score_b:
            higher = title_a if score_a > score_b else title_b
            h_score = max(score_a, score_b)
            l_score = min(score_a, score_b)
            return (
                f"Both models share identical pricing (₹{price_a:,.0f}), but {higher} "
                f"offers stronger historical integrity ({h_score} vs {l_score})."
            )
        if price_a > 0:
            return f"Both options are priced identically at ₹{price_a:,.0f}."
        return f"{title_a} and {title_b} are both compared."


def build_whats_different_bullets(products: List[Dict[str, Any]]) -> List[str]:
    """Generate 2-6 concise, factual bullet points highlighting meaningful differences."""
    bullets: List[str] = []
    if len(products) < 2:
        return bullets

    # 1. Price comparison
    priced_prods = [(p, float(p.get("price") or 0.0)) for p in products if float(p.get("price") or 0.0) > 0]
    if len(priced_prods) >= 2:
        sorted_by_price = sorted(priced_prods, key=lambda x: x[1])
        cheapest_prod, lowest_p = sorted_by_price[0]
        priciest_prod, highest_p = sorted_by_price[-1]
        c_title = cheapest_prod.get("title") or "Cheapest option"
        p_title = priciest_prod.get("title") or "Priciest option"
        diff = highest_p - lowest_p
        if diff > 0:
            pct = round((diff / highest_p) * 100) if highest_p > 0 else 0
            if len(products) == 2:
                bullets.append(f"{c_title} is ₹{diff:,.0f} ({pct}%) cheaper than {p_title}.")
            else:
                bullets.append(f"{c_title} has the lowest price at ₹{lowest_p:,.0f} (saves up to ₹{diff:,.0f} vs {p_title}).")
        else:
            bullets.append(f"All compared products are identically priced at ₹{lowest_p:,.0f}.")

    # 2. Deal Score
    scored = [(p, float(p.get("deal_score") or 0)) for p in products if p.get("deal_score") is not None]
    if len(scored) >= 2:
        sorted_by_score = sorted(scored, key=lambda x: x[1], reverse=True)
        if sorted_by_score[0][1] > sorted_by_score[-1][1]:
            best_p, b_score = sorted_by_score[0]
            b_title = best_p.get("title") or "Top option"
            rec = best_p.get("recommendation") or ""
            rec_str = f" ({rec})" if rec and rec != "INSUFFICIENT_DATA" else ""
            bullets.append(f"{b_title} leads with a Deal Score of {int(b_score)}/100{rec_str}.")

    # 3. Rating & Reviews
    rated = [(p, float(p.get("rating") or 0), int(p.get("review_count") or 0)) for p in products if p.get("rating")]
    if len(rated) >= 2:
        sorted_by_rating = sorted(rated, key=lambda x: (x[1], x[2]), reverse=True)
        if sorted_by_rating[0][1] > sorted_by_rating[-1][1]:
            top_p, r_val, rev_count = sorted_by_rating[0]
            t_title = top_p.get("title") or "Product"
            rev_str = f" across {rev_count:,} reviews" if rev_count > 0 else ""
            bullets.append(f"{t_title} has the highest rating at {r_val:.1f} ★{rev_str}.")

    # 4. Key specs diffs: RAM, Storage, Battery
    for spec_name, label in [("ram", "RAM"), ("storage", "Storage"), ("battery", "Battery capacity")]:
        spec_pairs = []
        for p in products:
            val_str = resolve_product_spec(p, spec_name)
            num = _parse_number(val_str)
            if val_str and num:
                spec_pairs.append((p, val_str, num))

        if len(spec_pairs) >= 2:
            sorted_specs = sorted(spec_pairs, key=lambda x: x[2], reverse=True)
            if sorted_specs[0][2] > sorted_specs[-1][2]:
                top_p, top_val, _ = sorted_specs[0]
                bot_p, bot_val, _ = sorted_specs[-1]
                t_title = top_p.get("title") or "Option"
                b_title = bot_p.get("title") or "Option"
                bullets.append(f"{t_title} offers more {label} ({top_val} vs {bot_val} on {b_title}).")

    # 5. Store offerings / Availability
    multi_stores = [(p, len(p.get("all_offers") or p.get("stores") or [])) for p in products]
    if len(multi_stores) >= 2:
        sorted_stores = sorted(multi_stores, key=lambda x: x[1], reverse=True)
        if sorted_stores[0][1] > 1 and sorted_stores[0][1] > sorted_stores[-1][1]:
            best_s_p, count = sorted_stores[0]
            s_title = best_s_p.get("title") or "Product"
            bullets.append(f"{s_title} is available across {count} stores for verified price comparison.")

    return bullets[:6]


def build_at_a_glance_summary(products: List[Dict[str, Any]]) -> Dict[str, Any]:
    """Build factual summary metrics (Lowest Price, Highest Rating, Best Deal Score, Spec Leaders)."""
    priced = [(p, float(p.get("price") or 0.0)) for p in products if float(p.get("price") or 0.0) > 0]
    lowest_price_item = None
    if priced:
        sorted_p = sorted(priced, key=lambda x: x[1])
        cheapest, low_p = sorted_p[0]
        max_p = sorted_p[-1][1]
        lowest_price_item = {
            "variant_key": cheapest.get("variant_key"),
            "title": cheapest.get("title"),
            "price": low_p,
            "savings_vs_max": round(max_p - low_p, 2) if max_p > low_p else 0.0,
        }

    rated = [(p, float(p.get("rating") or 0), int(p.get("review_count") or 0)) for p in products if p.get("rating")]
    highest_rating_item = None
    if rated:
        sorted_r = sorted(rated, key=lambda x: (x[1], x[2]), reverse=True)
        top_r, r_val, rev_count = sorted_r[0]
        highest_rating_item = {
            "variant_key": top_r.get("variant_key"),
            "title": top_r.get("title"),
            "rating": r_val,
            "review_count": rev_count,
        }

    scored = [(p, float(p.get("deal_score") or 0)) for p in products if p.get("deal_score") is not None]
    best_deal_score_item = None
    if scored:
        sorted_s = sorted(scored, key=lambda x: x[1], reverse=True)
        top_s, s_val = sorted_s[0]
        best_deal_score_item = {
            "variant_key": top_s.get("variant_key"),
            "title": top_s.get("title"),
            "deal_score": int(s_val),
            "recommendation": top_s.get("recommendation"),
        }

    # Spec leaders
    spec_leaders = []
    for spec_key, label in [("ram", "RAM"), ("storage", "Storage"), ("battery", "Battery"), ("refresh_rate", "Refresh Rate")]:
        pairs = []
        for p in products:
            val_str = resolve_product_spec(p, spec_key)
            num = _parse_number(val_str)
            if val_str and num:
                pairs.append((p, val_str, num))
        if len(pairs) >= 2:
            sorted_sp = sorted(pairs, key=lambda x: x[2], reverse=True)
            if sorted_sp[0][2] > sorted_sp[-1][2]:
                winner, w_val, _ = sorted_sp[0]
                spec_leaders.append({
                    "spec": label,
                    "variant_key": winner.get("variant_key"),
                    "title": winner.get("title"),
                    "value": w_val,
                })

    price_list = [
        {
            "variant_key": p.get("variant_key"),
            "title": p.get("title"),
            "price": float(p.get("price") or 0.0),
        }
        for p in products
    ]

    return {
        "price_list": price_list,
        "lowest_price": lowest_price_item,
        "highest_rating": highest_rating_item,
        "best_deal_score": best_deal_score_item,
        "spec_leaders": spec_leaders,
    }


def build_spec_matrix(products: List[Dict[str, Any]], category: str) -> List[Dict[str, Any]]:
    """Build structured comparison table rows with difference detection."""
    fields = CATEGORY_SPEC_FIELDS.get(category, CATEGORY_SPEC_FIELDS["general"])

    rows: List[Dict[str, Any]] = []

    # 1. Base Core Rows: Price, Rating, Deal Score, Stores, Availability
    # Price Row
    price_vals = {p.get("variant_key"): f"₹{float(p.get('price') or 0):,.0f}" if float(p.get("price") or 0) > 0 else "Not available" for p in products}
    valid_prices = [(p.get("variant_key"), float(p.get("price") or 0)) for p in products if float(p.get("price") or 0) > 0]
    cheapest_key = min(valid_prices, key=lambda x: x[1])[0] if valid_prices else None
    price_differs = len(set(v for v in price_vals.values() if v != "Not available")) > 1
    rows.append({
        "key": "price",
        "label": "Price",
        "is_different": price_differs,
        "highlight_best_key": cheapest_key if price_differs else None,
        "values": price_vals,
    })

    # Deal Score Row
    score_vals = {p.get("variant_key"): f"{int(p.get('deal_score'))}/100" if p.get("deal_score") is not None else "Not available" for p in products}
    valid_scores = [(p.get("variant_key"), float(p.get("deal_score") or 0)) for p in products if p.get("deal_score") is not None]
    best_score_key = max(valid_scores, key=lambda x: x[1])[0] if valid_scores else None
    score_differs = len(set(v for v in score_vals.values() if v != "Not available")) > 1
    rows.append({
        "key": "deal_score",
        "label": "Deal Score",
        "is_different": score_differs,
        "highlight_best_key": best_score_key if score_differs else None,
        "values": score_vals,
    })

    # Rating Row
    rating_vals = {
        p.get("variant_key"): f"{float(p.get('rating')):.1f} ★" if p.get("rating") else "Not available"
        for p in products
    }
    valid_ratings = [(p.get("variant_key"), float(p.get("rating") or 0)) for p in products if p.get("rating")]
    best_rating_key = max(valid_ratings, key=lambda x: x[1])[0] if valid_ratings else None
    rating_differs = len(set(v for v in rating_vals.values() if v != "Not available")) > 1
    rows.append({
        "key": "rating",
        "label": "Customer Rating",
        "is_different": rating_differs,
        "highlight_best_key": best_rating_key if rating_differs else None,
        "values": rating_vals,
    })

    # Reviews Row
    rev_vals = {
        p.get("variant_key"): f"{int(p.get('review_count')):,}" if p.get("review_count") else "Not available"
        for p in products
    }
    valid_revs = [(p.get("variant_key"), int(p.get("review_count") or 0)) for p in products if p.get("review_count")]
    best_rev_key = max(valid_revs, key=lambda x: x[1])[0] if valid_revs else None
    rev_differs = len(set(v for v in rev_vals.values() if v != "Not available")) > 1
    rows.append({
        "key": "reviews",
        "label": "Total Reviews",
        "is_different": rev_differs,
        "highlight_best_key": best_rev_key if rev_differs else None,
        "values": rev_vals,
    })

    # Availability Row
    avail_vals = {
        p.get("variant_key"): (p.get("availability") or "in_stock").replace("_", " ").title()
        for p in products
    }
    avail_differs = len(set(avail_vals.values())) > 1
    rows.append({
        "key": "availability",
        "label": "Availability",
        "is_different": avail_differs,
        "highlight_best_key": None,
        "values": avail_vals,
    })

    # 2. Category Specific Rows
    for field_key, field_label in fields:
        val_map: Dict[str, str] = {}
        parsed_nums: List[Tuple[str, float]] = []

        for p in products:
            vk = p.get("variant_key")
            resolved = resolve_product_spec(p, field_key)
            if resolved:
                val_map[vk] = resolved
                num = _parse_number(resolved)
                if num is not None:
                    parsed_nums.append((vk, num))
            else:
                val_map[vk] = "Not available"

        # Check if row has any non-"Not available" values
        has_any_data = any(v != "Not available" for v in val_map.values())
        if not has_any_data:
            continue

        distinct_vals = set(v for v in val_map.values() if v != "Not available")
        is_diff = (len(distinct_vals) > 1) or (len(distinct_vals) == 1 and any(v == "Not available" for v in val_map.values()))

        # Check if there is an objective winner (RAM, Storage, Battery, Refresh rate)
        highlight_best = None
        if is_diff and field_key in ("ram", "storage", "battery", "refresh_rate") and parsed_nums:
            max_num = max(n[1] for n in parsed_nums)
            leaders = [n[0] for n in parsed_nums if n[1] == max_num]
            if len(leaders) == 1:
                highlight_best = leaders[0]

        rows.append({
            "key": field_key,
            "label": field_label,
            "is_different": is_diff,
            "highlight_best_key": highlight_best,
            "values": val_map,
        })

    return rows


def format_faceoff_comparison(products: List[Dict[str, Any]]) -> Dict[str, Any]:
    """Build structured comparison matrix for 2-4 variants."""
    tradeoffs = []
    if len(products) >= 2:
        for i in range(len(products) - 1):
            tradeoffs.append(build_comparison_explanation(products[i], products[i + 1]))

    category = detect_comparison_category(products)
    differences = build_whats_different_bullets(products)
    at_a_glance = build_at_a_glance_summary(products)
    spec_rows = build_spec_matrix(products, category)

    return {
        "products": products,
        "items": products,  # Backwards compatibility alias for frontend
        "total_compared": len(products),
        "category": category,
        "tradeoffs": tradeoffs,
        "differences": differences,
        "at_a_glance": at_a_glance,
        "spec_rows": spec_rows,
    }

