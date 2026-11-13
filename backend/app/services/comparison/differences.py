"""
Key Differences Generator:
Extracts and ranks high-impact material differentiators in plain language:
- Price deltas & real savings
- Fake discount anomalies & price traps
- Verified discount leads against historical benchmarks
- Dominant hardware specification leads with deterministic why_it_matters explanations
- Customer rating and satisfaction gaps
"""

from __future__ import annotations

import logging
from typing import Any, Dict, List, Optional
from app.services.comparison.models import DifferenceItem

logger = logging.getLogger("dealfinder.comparison.differences")

WHY_IT_MATTERS_TEMPLATES = {
    "ram": "More RAM allows smoother multitasking, heavy background apps, and future-proof responsiveness.",
    "storage": "Larger internal storage accommodates more 4K video, high-resolution photos, games, and local offline files.",
    "battery_mah": "Higher capacity battery delivers extended all-day screen-on time between charges.",
    "refresh_rate_hz": "Faster refresh rate makes scrolling, UI animations, and gameplay visibly smoother and more responsive.",
    "fast_charging_w": "Higher wattage allows substantially faster battery recharge times during brief stops.",
    "camera_mp": "Higher resolution camera sensor captures finer detail for cropping and large photo prints.",
    "screen_size_inch": "Larger display area provides more immersion for video, reading, and productivity.",
    "weight_g": "Lighter weight is more comfortable to hold one-handed or carry during commutes.",
    "price": "Lower upfront expense directly preserves cash and delivers immediate value.",
    "discount": "Authentic verified discounts ensure real savings against recent historical price baselines.",
    "rating": "Verified buyer satisfaction correlates directly with real-world product reliability and quality control.",
}


def generate_key_differences(
    products: List[Dict[str, Any]],
    price_evals: List[Any],
    spec_rows: List[Any],
    review_evals: Optional[List[Dict[str, Any]]] = None,
) -> List[Any]:
    """
    Returns an ordered list of up to 5 material differences ranked by impact and importance.
    """
    diffs: List[Any] = []
    num_items = len(products)
    if num_items < 2:
        return []

    vks = [str(p.get("variant_key") or p.get("product_id")) for p in products]

    # 1. Price Difference
    prices: List[float] = []
    for pe in price_evals:
        if isinstance(pe, dict):
            p = float(pe.get("current_price") or 0.0)
        elif hasattr(pe, "current_price"):
            p = float(pe.current_price or 0.0)
        else:
            p = 0.0
        prices.append(p)

    valid_prices = [(i, pr) for i, pr in enumerate(prices) if pr > 0]
    if len(valid_prices) >= 2:
        min_tuple = min(valid_prices, key=lambda x: x[1])
        max_tuple = max(valid_prices, key=lambda x: x[1])
        delta = max_tuple[1] - min_tuple[1]
        if delta >= 300:
            pct = round((delta / max_tuple[1]) * 100, 1)
            min_title = products[min_tuple[0]].get("title", f"Product #{min_tuple[0]+1}")[:35]
            max_title = products[max_tuple[0]].get("title", f"Product #{max_tuple[0]+1}")[:35]
            item = DifferenceItem(
                type="price",
                title="Price & Upfront Cost",
                summary=f"{min_title} is ₹{int(delta):,} ({pct}%) cheaper than {max_title}.",
                advantage_index=min_tuple[0],
                advantage_key=vks[min_tuple[0]],
                badge=f"Saves ₹{int(delta):,}",
                why_it_matters=WHY_IT_MATTERS_TEMPLATES["price"],
            )
            diffs.append(DifferenceItemDict(item))

    # 2. Fake Discount / MRP Inflation Flag
    for idx, pe in enumerate(price_evals):
        is_fake = False
        fake_reason = None
        if isinstance(pe, dict):
            is_fake = bool(pe.get("fake_discount_detected") or pe.get("is_fake_discount"))
            fake_reason = pe.get("fake_discount_reason")
        elif hasattr(pe, "is_fake_discount"):
            is_fake = bool(pe.is_fake_discount)
            fake_reason = getattr(pe, "fake_discount_reason", None)

        if is_fake:
            other_idx = 1 if idx == 0 else 0
            flagged_title = products[idx].get("title", f"Product #{idx+1}")[:35]
            honest_title = products[other_idx].get("title", f"Product #{other_idx+1}")[:35]
            item = DifferenceItem(
                type="discount",
                title="Discount Integrity Warning",
                summary=f"{flagged_title} shows an inflated MRP pattern ({fake_reason or 'artificial markup'}). {honest_title} has verified honest pricing.",
                advantage_index=other_idx,
                advantage_key=vks[other_idx],
                badge="Price Trap Alert",
                why_it_matters=WHY_IT_MATTERS_TEMPLATES["discount"],
            )
            diffs.append(DifferenceItemDict(item))
            break

    # 3. Verified Historical Discount Lead
    disc_list = []
    for pe in price_evals:
        d_val = pe.get("verified_discount_pct") if isinstance(pe, dict) else getattr(pe, "verified_discount_pct", None)
        disc_list.append(float(d_val) if d_val is not None else 0.0)

    if disc_list and (max(disc_list) - min(disc_list)) >= 10.0:
        best_disc_idx = disc_list.index(max(disc_list))
        best_title = products[best_disc_idx].get("title", "Product")[:35]
        item = DifferenceItem(
            type="deal",
            title="Verified Deal Score Lead",
            summary=f"{best_title} offers a {disc_list[best_disc_idx]}% verified discount against rolling historical benchmarks (vs {min(disc_list)}% on peer).",
            advantage_index=best_disc_idx,
            advantage_key=vks[best_disc_idx],
            badge=f"{disc_list[best_disc_idx]}% Off Verified",
            why_it_matters=WHY_IT_MATTERS_TEMPLATES["discount"],
        )
        diffs.append(DifferenceItemDict(item))

    # 4. Top Spec Differences (ranked by importance: core > secondary)
    spec_rows_list = spec_rows or []
    spec_diffs = []
    for r in spec_rows_list:
        is_diff = r.get("is_difference") if isinstance(r, dict) else getattr(r, "is_difference", False)
        w_idx = r.get("winner_index") if isinstance(r, dict) else getattr(r, "winner_index", None)
        if is_diff and w_idx is not None:
            spec_diffs.append(r)

    # Sort core specs first
    def get_sort_key(r):
        imp = r.get("importance") if isinstance(r, dict) else getattr(r, "importance", "secondary")
        return 0 if imp == "core" else 1

    spec_diffs.sort(key=get_sort_key)

    for sd in spec_diffs[:3]:
        w_idx = sd.get("winner_index") if isinstance(sd, dict) else getattr(sd, "winner_index", None)
        if w_idx is None or w_idx >= num_items:
            continue
        key = sd.get("key") if isinstance(sd, dict) else getattr(sd, "key", "")
        dname = (
            (sd.get("label") or sd.get("display_name") or key)
            if isinstance(sd, dict)
            else (getattr(sd, "label", None) or key)
        )
        vals = sd.get("values") if isinstance(sd, dict) else getattr(sd, "values", [])
        w_title = products[w_idx].get("title", f"Product #{w_idx+1}")[:35]

        val_strings = []
        for i in range(num_items):
            if i < len(vals) and vals[i] and vals[i] != "Not available":
                val_strings.append(f"#{i+1}: {vals[i]}")
        vals_str = ", ".join(val_strings)

        template = (
            sd.get("why_it_matters")
            if isinstance(sd, dict)
            else getattr(sd, "why_it_matters", None)
        ) or WHY_IT_MATTERS_TEMPLATES.get(key, f"Superior {dname} enhances daily user experience.")

        item = DifferenceItem(
            type="spec",
            title=f"Superior {dname}",
            summary=f"{w_title} leads on {dname} ({vals_str}).",
            advantage_index=w_idx,
            advantage_key=vks[w_idx],
            badge=f"+{dname}",
            why_it_matters=template,
        )
        diffs.append(DifferenceItemDict(item))

    # 5. Customer Rating Lead
    if review_evals:
        ratings = []
        for re in review_evals:
            r = re.get("rating") if isinstance(re, dict) else getattr(re, "rating", None)
            ratings.append(float(r) if r is not None else None)

        valid_rats = [(i, r) for i, r in enumerate(ratings) if r is not None]
        if len(valid_rats) >= 2:
            best_r = max(valid_rats, key=lambda x: x[1])
            worst_r = min(valid_rats, key=lambda x: x[1])
            if (best_r[1] - worst_r[1]) >= 0.3:
                best_title = products[best_r[0]].get("title", f"Product #{best_r[0]+1}")[:35]
                item = DifferenceItem(
                    type="rating",
                    title="Customer Satisfaction Lead",
                    summary=f"{best_title} has higher buyer satisfaction ({best_r[1]}★ vs {worst_r[1]}★).",
                    advantage_index=best_r[0],
                    advantage_key=vks[best_r[0]],
                    badge=f"{best_r[1]}★ Rating",
                    why_it_matters=WHY_IT_MATPLATES["rating"] if "rating" in WHY_IT_MATTERS_TEMPLATES else "",
                )
                diffs.append(DifferenceItemDict(item))

    return diffs[:5]


class DifferenceItemDict(dict):
    """Wrapper that behaves both as DifferenceItem model and dictionary."""

    def __init__(self, item: DifferenceItem):
        super().__init__()
        self.item = item
        self["type"] = item.type
        self["title"] = item.title
        self["summary"] = item.summary
        self["advantage_index"] = item.advantage_index
        self["advantage_key"] = item.advantage_key
        self["badge"] = item.badge
        self["why_it_matters"] = item.why_it_matters

    def __getattr__(self, name: str):
        return getattr(self.item, name)
