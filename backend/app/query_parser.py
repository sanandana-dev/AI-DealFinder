"""
Rule-based natural-language query understanding.

Deliberately not an LLM call: budget/spec extraction needs to be
deterministic and auditable ("why did it filter to under 60000?"), and a
regex+keyword parser costs nothing and is instant. This module is also where
an optional local Ollama pass would plug in later for messier queries — the
ParsedIntent contract wouldn't need to change.
"""
from __future__ import annotations

import re
from typing import Optional

from .models import ParsedIntent
from .normalize import (
    normalize_brand,
    normalize_gpu,
    normalize_ram,
    normalize_screen,
    normalize_storage,
)
from .taxonomy import classify_query_intent

_UNDER_RE = re.compile(
    r"\b(?:under|below|less than|<=?|budget\s*(?:is|of|around|approx|approximately)?|"
    r"my\s+budget\s*(?:is|of)?|around|approx|approximately|within|up\s*to|upto)\s*"
    r"(?:rs\.?|inr|\u20b9)?\s*([\d,]+)\s*(k)?\b",
    re.I,
)

_OVER_RE = re.compile(
    r"\b(?:over|above|greater than|>=?|minimum|min|at least)\s*(?:rs\.?|inr|\u20b9)?\s*([\d,]+)\s*(k)?\b",
    re.I,
)

_RANGE_RE = re.compile(
    r"\b(?:between|from|price range|range)?\s*(?:rs\.?|inr|\u20b9)?\s*([\d,]+)\s*(k)?\s*(?:-|to|and)\s*(?:rs\.?|inr|\u20b9)?\s*([\d,]+)\s*(k)?\b",
    re.I,
)

_REVERSE_BUDGET_RE = re.compile(
    r"\b([\d,]+)\s*(k)?\s*(?:rs\.?|inr|\u20b9|rupees)\s*(?:budget|or less|max|maximum)?\b",
    re.I,
)

_CATEGORY_KEYWORDS = {
    "laptop": "laptop",
    "notebook": "laptop",
    "phone": "smartphone",
    "smartphone": "smartphone",
    "iphone": "smartphone",
    "mobile": "smartphone",
    "mobiles": "smartphone",
    "cell phone": "smartphone",
    "cellphone": "smartphone",
    "headphone": "headphones",
    "headphones": "headphones",
    "earphone": "headphones",
    "earbuds": "earbuds",
    "tv": "television",
    "television": "television",
    "watch": "smartwatch",
    "tablet": "tablet",
}

_STOPWORDS = {
    "best", "cheapest", "cheap", "good", "find", "me", "the", "a", "an", "for",
    "price", "deal", "deals", "buy", "under", "below", "over", "above", "with",
    "and", "of", "in", "on", "i", "want", "to", "my", "is", "rs", "rupees", "around",
}

_REQUIREMENT_PATTERNS = [
    ("camera", re.compile(r"\b(camera|clarity|photo|photos|megapixel|mp|selfie|portrait)\b", re.I)),
    ("battery", re.compile(r"\b(battery|backup|charging|mah|battery life|fast charging)\b", re.I)),
    ("gaming", re.compile(r"\b(gaming|gamer|games|fps|performance|heavy games|bgmi|gpu)\b", re.I)),
    ("5g", re.compile(r"\b(5g)\b", re.I)),
    ("display", re.compile(r"\b(display|screen|amoled|oled|120hz|refresh rate)\b", re.I)),
    ("value", re.compile(r"\b(cheap|cheapest|value|budget|deal|discount)\b", re.I)),
]


def _to_number(raw: str, is_k: Optional[str]) -> float:
    value = float(raw.replace(",", ""))
    if is_k:
        value *= 1000
    return value


def parse_query(raw_query: str) -> ParsedIntent:
    query = raw_query.strip()
    lowered = query.lower()

    intent = ParsedIntent(raw_query=raw_query)

    # --- budget ---
    range_match = _RANGE_RE.search(lowered)
    under_match = _UNDER_RE.search(lowered)
    over_match = _OVER_RE.search(lowered)

    if range_match:
        lo, lo_k, hi, hi_k = range_match.groups()
        intent.min_price = _to_number(lo, lo_k)
        intent.max_price = _to_number(hi, hi_k)
    else:
        if under_match:
            intent.max_price = _to_number(under_match.group(1), under_match.group(2))
        if over_match:
            intent.min_price = _to_number(over_match.group(1), over_match.group(2))
        if not intent.max_price and not intent.min_price:
            rev_match = _REVERSE_BUDGET_RE.search(lowered)
            if rev_match:
                intent.max_price = _to_number(rev_match.group(1), rev_match.group(2))

    # --- category ---
    for kw, cat in _CATEGORY_KEYWORDS.items():
        if re.search(rf"\b{kw}s?\b", lowered):
            intent.category = cat
            break

    # --- taxonomy product type & accessory permission ---
    req_pt, acc_allowed = classify_query_intent(lowered)
    intent.requested_product_type = req_pt
    intent.accessory_allowed = acc_allowed

    # If requested_product_type is set and intent.category is still unset, align category
    if not intent.category and req_pt:
        if req_pt == "smartphone":
            intent.category = "smartphone"
        elif req_pt in ("laptop", "tablet", "television", "smartwatch", "headphones", "earbuds"):
            intent.category = req_pt

    # --- requirements / priorities ---
    for req_name, pat in _REQUIREMENT_PATTERNS:
        if pat.search(lowered):
            if not intent.primary_requirement:
                intent.primary_requirement = req_name
            else:
                intent.secondary_requirements.append(req_name)

    # --- brand (direct mention or product-line hint like "iPhone" -> Apple) ---
    intent.brand = normalize_brand(lowered)

    # --- specs ---
    ram = normalize_ram(lowered)
    if not ram and intent.requested_product_type in ("laptop", "desktop"):
        m_ram_laptop = re.search(r"\b(4|8|16|32|64)\s*gb\b(?!\s*(?:ssd|hdd|storage|rom|emmc))", lowered)
        if m_ram_laptop:
            ram = f"{m_ram_laptop.group(1)}GB"

    if ram:
        intent.required_specs["ram"] = ram

    storage = normalize_storage(lowered)
    if storage:
        # If storage is identical to RAM or is a common laptop RAM size on a laptop query without SSD/storage suffix, don't confuse with storage
        if ram and storage == ram:
            pass
        elif intent.requested_product_type in ("laptop", "desktop") and storage in ("4GB", "8GB", "16GB", "32GB") and not re.search(r"\b(?:ssd|hdd|storage|rom)\b", lowered):
            pass
        else:
            intent.required_specs["storage"] = storage

    gpu = normalize_gpu(lowered)
    if gpu:
        intent.required_specs["gpu"] = gpu
    screen = normalize_screen(lowered)
    if screen:
        intent.required_specs["screen_size"] = screen

    # --- remaining keywords / model terms ---
    tokens = re.findall(r"[a-z0-9]+", lowered)
    used_spec_numbers = set()
    for v in intent.required_specs.values():
        used_spec_numbers.update(re.findall(r"\d+", v))

    keywords = []
    for tok in tokens:
        if tok in _STOPWORDS:
            continue
        if tok in _CATEGORY_KEYWORDS:
            continue
        if intent.brand and tok == intent.brand.lower():
            continue
        if tok in ("gb", "tb", "ram", "rs", "inr"):
            continue
        if tok.isdigit() and tok in used_spec_numbers:
            continue
        keywords.append(tok)

    intent.keywords = keywords
    # model terms: alphanumeric tokens that look like model numbers/names
    intent.model_terms = [t for t in keywords if any(c.isdigit() for c in t) or len(t) > 2]

    return intent
