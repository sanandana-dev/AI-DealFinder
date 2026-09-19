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

_UNDER_RE = re.compile(
    r"\b(?:under|below|less than|<=?)\s*(?:rs\.?|inr|\u20b9)?\s*([\d,]+)\s*(k)?\b", re.I
)
_OVER_RE = re.compile(
    r"\b(?:over|above|greater than|>=?)\s*(?:rs\.?|inr|\u20b9)?\s*([\d,]+)\s*(k)?\b", re.I
)
_RANGE_RE = re.compile(
    r"(?:rs\.?|inr|\u20b9)?\s*([\d,]+)\s*(k)?\s*(?:-|to)\s*(?:rs\.?|inr|\u20b9)?\s*([\d,]+)\s*(k)?", re.I
)

_CATEGORY_KEYWORDS = {
    "laptop": "laptop",
    "notebook": "laptop",
    "phone": "smartphone",
    "smartphone": "smartphone",
    "iphone": "smartphone",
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
    "and", "of", "in", "on",
}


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

    # --- category ---
    for kw, cat in _CATEGORY_KEYWORDS.items():
        if re.search(rf"\b{kw}s?\b", lowered):
            intent.category = cat
            break

    # --- brand (direct mention or product-line hint like "iPhone" -> Apple) ---
    intent.brand = normalize_brand(lowered)

    # --- specs ---
    storage = normalize_storage(lowered)
    if storage:
        intent.required_specs["storage"] = storage
    ram = normalize_ram(lowered)
    if ram:
        intent.required_specs["ram"] = ram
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
        if tok in ("gb", "tb", "ram", "rs", "inr") :
            continue
        if tok.isdigit() and tok in used_spec_numbers:
            continue
        keywords.append(tok)

    intent.keywords = keywords
    # crude "model terms": alphanumeric tokens that look like model numbers/names
    intent.model_terms = [t for t in keywords if any(c.isdigit() for c in t) or len(t) > 2]

    return intent
