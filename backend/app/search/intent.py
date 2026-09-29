"""
Intent and Entity Classifier for DealFinder Search.

Classifies incoming search queries into:
- EXACT_PRODUCT: Target SKU, specific model, or direct retailer URL (e.g. iPhone 16 128GB, Sony WH-1000XM5, Amazon ASIN).
- DISCOVERY: Broad intent, budget constraints, or category sweeps (e.g. "best laptop under 60k", "running shoes for men", "hoodies").
"""
from __future__ import annotations

import re
import urllib.parse
from dataclasses import dataclass, field
from enum import Enum
from typing import Any, Dict, List, Optional

from ..common.taxonomy import detect_category_from_text, TAXONOMY
from ..normalize import (
    normalize_brand,
    normalize_gpu,
    normalize_ram,
    normalize_screen,
    normalize_storage,
)


class QueryIntentType(str, Enum):
    EXACT_PRODUCT = "EXACT_PRODUCT"
    DISCOVERY = "DISCOVERY"


@dataclass
class QueryIntent:
    raw_query: str
    intent_type: QueryIntentType
    normalized_query: str
    primary_category: Optional[str] = None
    subcategory: Optional[str] = None
    brand: Optional[str] = None
    min_price: Optional[float] = None
    max_price: Optional[float] = None
    asin_or_sku: Optional[str] = None
    retailer_url: Optional[str] = None
    detected_specs: Dict[str, str] = field(default_factory=dict)
    model_terms: List[str] = field(default_factory=list)
    confidence: float = 1.0


# Regex patterns for retailer URLs and SKU extraction
_AMAZON_ASIN_RE = re.compile(r"amazon\.(?:in|com)/.*?/(?:dp|gp/product)/([A-Z0-9]{10})", re.IGNORECASE)
_FLIPKART_PID_RE = re.compile(r"flipkart\.com/.*?/p/([a-zA-Z0-9]+)", re.IGNORECASE)
_CROMA_PID_RE = re.compile(r"croma\.com/.*?/p/([0-9]+)", re.IGNORECASE)

# Regex for non-budget units (age, dimensions, generations)
_NON_BUDGET_UNITS = re.compile(
    r"^\s*(?:years?|yrs?|yr|y|months?|m|days?|hours?|hrs?|am|pm|cm|mm|inches?|inch|\"|old|standard|std|class|grade|gen|generation)\b",
    re.I,
)

# Regex for price extraction
_UNDER_RE = re.compile(r"\b(?:under|below|less than|<=?)\s*(?:rs\.?|inr|\u20b9)?\s*([\d,]+)\s*(k)?\b", re.IGNORECASE)
_OVER_RE = re.compile(r"\b(?:over|above|greater than|>=?)\s*(?:rs\.?|inr|\u20b9)?\s*([\d,]+)\s*(k)?\b", re.IGNORECASE)
_RANGE_RE = re.compile(
    r"\b(?:(between|from|price range|range)\s+)?(?:(rs\.?|inr|\u20b9)\s*)?([\d,]+)\s*(k)?\s*(?:-|to|and)\s*(?:(rs\.?|inr|\u20b9)\s*)?([\d,]+)\s*(k)?\b",
    re.IGNORECASE,
)

# Discovery intent indicators
_DISCOVERY_KEYWORDS = {
    "best", "top", "cheap", "cheapest", "under", "below", "budget",
    "recommend", "recommended", "deal", "deals", "discount", "discounts",
    "offer", "offers", "sale", "gifts", "gift", "for men", "for women",
    "for kids", "running", "casual", "gaming", "office", "home"
}

# Known model patterns: e.g. iPhone 16, WH-1000XM5, RTX 4060, S24 Ultra, iPad Air
_EXACT_MODEL_PATTERNS = [
    re.compile(r"\b(?:iphone|galaxy|pixel|oneplus|macbook|ipad)\s+\d+[a-z0-9\s]*\b", re.IGNORECASE),
    re.compile(r"\b(?:wh-1000xm[345]|wf-1000xm[45]|airpods(?:\s+pro)?)\b", re.IGNORECASE),
    re.compile(r"\b(?:rtx|gtx|rx)\s*\d{4}[a-z]*\b", re.IGNORECASE),
    re.compile(r"\b(?:i[3579]|ryzen\s*[3579])[\s-]*\d{4,5}[a-z]*\b", re.IGNORECASE),
    re.compile(r"\b[A-Z0-9]{2,5}[-\s][A-Z0-9]{3,7}\b"),  # generic hardware SKU code like SM-S928B or WH-1000XM5
]


def _to_num(val_str: str, is_k: Optional[str]) -> float:
    v = float(val_str.replace(",", ""))
    if is_k:
        v *= 1000
    return v


def classify_intent(query_str: str, category_override: Optional[str] = None, subcategory_override: Optional[str] = None) -> QueryIntent:
    """
    Parse a query into a structured QueryIntent object.
    Uses regex pattern matching and domain entity extraction.
    """
    clean_q = query_str.strip()
    lowered = clean_q.lower()

    # 1. Check if direct retailer URL
    if clean_q.startswith("http://") or clean_q.startswith("https://"):
        asin = None
        m_az = _AMAZON_ASIN_RE.search(clean_q)
        if m_az:
            asin = m_az.group(1).upper()
        else:
            m_fk = _FLIPKART_PID_RE.search(clean_q)
            if m_fk:
                asin = m_fk.group(1)
            else:
                m_cr = _CROMA_PID_RE.search(clean_q)
                if m_cr:
                    asin = m_cr.group(1)

        # Derive title tokens from URL path slug
        parsed_url = urllib.parse.urlparse(clean_q)
        path_segs = [s for s in parsed_url.path.split("/") if s and s.lower() not in ("dp", "p", "gp", "product", "item", "buy", "pd")]
        derived_title = ""
        if path_segs:
            slug = path_segs[0]
            derived_title = re.sub(r"[-_+]+", " ", slug).strip()
            derived_title = re.sub(r"\b[A-Z0-9]{10}\b", "", derived_title).strip()

        detected_cat = category_override or detect_category_from_text(derived_title) or "electronics"

        return QueryIntent(
            raw_query=clean_q,
            intent_type=QueryIntentType.EXACT_PRODUCT,
            normalized_query=derived_title or clean_q,
            primary_category=detected_cat,
            subcategory=subcategory_override,
            asin_or_sku=asin,
            retailer_url=clean_q,
            confidence=0.98,
        )

    # 2. Extract budget bounds
    min_price: Optional[float] = None
    max_price: Optional[float] = None

    range_m = _RANGE_RE.search(lowered)
    under_m = _UNDER_RE.search(lowered)
    over_m = _OVER_RE.search(lowered)

    if range_m:
        kw, cur1, lo, lo_k, cur2, hi, hi_k = range_m.groups()
        after = lowered[range_m.end():]
        if not _NON_BUDGET_UNITS.match(after):
            has_currency = bool(cur1 or cur2 or lo_k or hi_k)
            has_keyword = bool(kw)
            lo_val = _to_num(lo, lo_k)
            hi_val = _to_num(hi, hi_k)
            if has_currency or has_keyword or (lo_val >= 100 and hi_val >= 100):
                min_price = lo_val
                max_price = hi_val

    if max_price is None and min_price is None:
        if under_m:
            after = lowered[under_m.end():]
            if not _NON_BUDGET_UNITS.match(after):
                max_price = _to_num(under_m.group(1), under_m.group(2))
        if over_m:
            after = lowered[over_m.end():]
            if not _NON_BUDGET_UNITS.match(after):
                min_price = _to_num(over_m.group(1), over_m.group(2))

    # 3. Detect Brand and Specs
    brand = normalize_brand(lowered)
    specs: Dict[str, str] = {}

    storage = normalize_storage(lowered)
    if storage:
        specs["storage"] = storage
    ram = normalize_ram(lowered)
    if ram:
        specs["ram"] = ram
    gpu = normalize_gpu(lowered)
    if gpu:
        specs["gpu"] = gpu
    screen = normalize_screen(lowered)
    if screen:
        specs["screen_size"] = screen

    # Check for color / size specs
    for color in ["black", "white", "blue", "grey", "silver", "red", "green", "gold", "titanium"]:
        if re.search(rf"\b{color}\b", lowered):
            specs["color"] = color.capitalize()
            break

    # 4. Detect Category and Subcategory
    primary_category = category_override or detect_category_from_text(lowered)
    subcategory = subcategory_override
    if not subcategory and primary_category and primary_category in TAXONOMY:
        for sub in TAXONOMY[primary_category].get("subcategories", []):
            if sub["slug"] in lowered or sub["name"].lower() in lowered:
                subcategory = sub["slug"]
                break
            for kw in sub.get("keywords", []):
                if re.search(rf"\b{re.escape(kw)}\b", lowered):
                    subcategory = sub["slug"]
                    break
            if subcategory:
                break

    # 5. Classify Intent Type: EXACT_PRODUCT vs DISCOVERY
    intent_type = QueryIntentType.DISCOVERY

    # Model pattern match (e.g. iPhone 16 128GB, Sony WH-1000XM5, RTX 4060)
    has_exact_model = any(pat.search(clean_q) for pat in _EXACT_MODEL_PATTERNS)
    has_discovery_words = any(re.search(rf"\b{re.escape(w)}\b", lowered) for w in _DISCOVERY_KEYWORDS)

    # An exact SKU / model indicator with specific specs without generic "best/top" words
    if has_exact_model:
        intent_type = QueryIntentType.EXACT_PRODUCT
    elif brand and (specs.get("storage") or specs.get("ram") or specs.get("gpu")) and not has_discovery_words:
        intent_type = QueryIntentType.EXACT_PRODUCT
    elif max_price is not None or has_discovery_words or not brand:
        intent_type = QueryIntentType.DISCOVERY
    else:
        # Fallback heuristic: query with specific alphanumeric model tokens
        tokens = clean_q.split()
        alphanumeric_sku = any(re.match(r"^[A-Za-z0-9-]{3,15}$", t) and any(c.isdigit() for c in t) and any(c.isalpha() for c in t) for t in tokens)
        if alphanumeric_sku:
            intent_type = QueryIntentType.EXACT_PRODUCT

    # Extract model terms
    tokens = re.findall(r"[a-z0-9]+", lowered)
    model_terms = [t for t in tokens if (any(c.isdigit() for c in t) or len(t) > 3) and t not in _DISCOVERY_KEYWORDS]

    return QueryIntent(
        raw_query=clean_q,
        intent_type=intent_type,
        normalized_query=clean_q,
        primary_category=primary_category,
        subcategory=subcategory,
        brand=brand,
        min_price=min_price,
        max_price=max_price,
        detected_specs=specs,
        model_terms=model_terms,
        confidence=0.90 if has_exact_model else 0.80,
    )
