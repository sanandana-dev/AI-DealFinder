"""
Search Intent Service for DealFinder.

Parses natural-language queries for structured constraints (e.g. price ceilings,
brands, categories), cleans keywords, and executes SQL search queries using numeric
bounds and directed sorting (current price for specific brand/model, deal_score DESC for generic).
"""
from __future__ import annotations

import re
import sqlite3
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Tuple

from .. import db
from ..normalize import normalize_brand

_UNDER_PATTERNS = [
    re.compile(r"\b(?:under|below|less\s+than|<=?)\s*(?:rs\.?|inr|₹)?\s*([\d,]+)\s*(k)?\b", re.I),
    re.compile(r"(?:rs\.?|inr|₹)\s*([\d,]+)\s*(k)?\s*(?:under|below|budget)\b", re.I),
]

_OVER_PATTERNS = [
    re.compile(r"\b(?:over|above|greater\s+than|>=?)\s*(?:rs\.?|inr|₹)?\s*([\d,]+)\s*(k)?\b", re.I),
]

_CATEGORY_KEYWORDS = {
    "laptop": "laptops",
    "laptops": "laptops",
    "notebook": "laptops",
    "phone": "mobiles",
    "phones": "mobiles",
    "mobile": "mobiles",
    "mobiles": "mobiles",
    "smartphone": "mobiles",
    "smartphones": "mobiles",
    "iphone": "mobiles",
    "headphone": "audio",
    "headphones": "audio",
    "earphone": "audio",
    "earphones": "audio",
    "earbuds": "audio",
    "audio": "audio",
    "tv": "televisions",
    "television": "televisions",
    "televisions": "televisions",
    "smartwatch": "wearables",
    "watch": "wearables",
    "tablet": "tablets",
    "tablets": "tablets",
}

_STOPWORDS = {
    "best", "cheapest", "cheap", "good", "find", "me", "the", "a", "an", "for",
    "price", "deal", "deals", "buy", "under", "below", "over", "above", "with",
    "and", "of", "in", "on", "rs", "inr", "k",
}


@dataclass
class SearchConstraints:
    raw_query: str
    cleaned_query: str
    max_price: Optional[float] = None
    min_price: Optional[float] = None
    brand: Optional[str] = None
    category: Optional[str] = None
    is_directed_brand_model: bool = False
    keywords: List[str] = field(default_factory=list)


def _to_number(raw: str, is_k: Optional[str]) -> float:
    value = float(raw.replace(",", ""))
    if is_k:
        value *= 1000.0
    return value


def parse_search_constraints(query: str) -> SearchConstraints:
    """Extract price ceilings/floors, brand, category, and clean keyword tokens."""
    raw = query.strip()
    lowered = raw.lower()

    max_price: Optional[float] = None
    min_price: Optional[float] = None

    # 1. Price constraint extraction
    cleaned = lowered
    for pat in _UNDER_PATTERNS:
        m = pat.search(cleaned)
        if m:
            num_str, k_flag = m.group(1), m.group(2) if len(m.groups()) >= 2 else None
            max_price = _to_number(num_str, k_flag)
            cleaned = pat.sub(" ", cleaned)
            break

    for pat in _OVER_PATTERNS:
        m = pat.search(cleaned)
        if m:
            num_str, k_flag = m.group(1), m.group(2) if len(m.groups()) >= 2 else None
            min_price = _to_number(num_str, k_flag)
            cleaned = pat.sub(" ", cleaned)
            break

    # 2. Category detection
    detected_cat: Optional[str] = None
    for kw, cat in _CATEGORY_KEYWORDS.items():
        if re.search(rf"\b{kw}\b", cleaned):
            detected_cat = cat
            break

    # 3. Brand detection
    brand = normalize_brand(cleaned)

    # 4. Keyword token isolation
    tokens = re.findall(r"[a-z0-9]+", cleaned)
    filtered_tokens = [
        t for t in tokens
        if t not in _STOPWORDS and t not in _CATEGORY_KEYWORDS and len(t) > 1
    ]

    is_directed = bool(brand or (len(filtered_tokens) >= 2 and not detected_cat))

    return SearchConstraints(
        raw_query=raw,
        cleaned_query=" ".join(filtered_tokens),
        max_price=max_price,
        min_price=min_price,
        brand=brand,
        category=detected_cat,
        is_directed_brand_model=is_directed,
        keywords=filtered_tokens,
    )


def search_deals_with_intent(
    query: str,
    page: int = 1,
    per_page: int = 20,
    min_score: Optional[float] = None,
) -> Tuple[List[Dict[str, Any]], int, SearchConstraints]:
    """Execute SQL query applying numeric bounds for extracted constraints and directed sorting."""
    constraints = parse_search_constraints(query)
    clauses = ["current_price > 0"]
    params: List[Any] = []

    # Apply numeric bounds for price
    if constraints.max_price is not None:
        clauses.append("current_price <= ?")
        params.append(constraints.max_price)

    if constraints.min_price is not None:
        clauses.append("current_price >= ?")
        params.append(constraints.min_price)

    # Category filter
    if constraints.category:
        clauses.append("(category = ? OR category LIKE ?)")
        params.extend([constraints.category, f"%{constraints.category}%"])

    # Brand / Keyword filter
    if constraints.brand:
        clauses.append("(brand = ? OR product_title LIKE ?)")
        params.extend([constraints.brand, f"%{constraints.brand}%"])

    # Substring keyword matches on product_title
    for kw in constraints.keywords[:3]:  # Top 3 salient keywords
        if constraints.brand and kw == constraints.brand.lower():
            continue
        clauses.append("product_title LIKE ?")
        params.append(f"%{kw}%")

    if min_score is not None:
        clauses.append("deal_score >= ?")
        params.append(min_score)

    where_sql = " AND ".join(clauses)

    # Directed sorting:
    # If explicit brand/model detected: sort by current_price ASC
    # For generic categories: sort by deal_score DESC NULLS LAST
    if constraints.is_directed_brand_model:
        order_sql = "current_price ASC, id DESC"
    else:
        order_sql = "CASE WHEN deal_score IS NULL THEN 1 ELSE 0 END, deal_score DESC, current_price ASC, id DESC"

    offset = max(0, (page - 1) * per_page)
    data_sql = f"SELECT * FROM deals WHERE {where_sql} ORDER BY {order_sql} LIMIT ? OFFSET ?"
    count_sql = f"SELECT COUNT(*) as cnt FROM deals WHERE {where_sql}"

    with db._lock:
        conn = db.get_conn()
        try:
            cur = conn.execute(data_sql, tuple(params + [per_page, offset]))
            rows = cur.fetchall()
            cnt_cur = conn.execute(count_sql, tuple(params))
            total = cnt_cur.fetchone()["cnt"]
            formatted = [db.format_deal_row(r) for r in rows]
            return formatted, total, constraints
        finally:
            conn.close()
