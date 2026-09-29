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
from .taxonomy import classify_query_intent, FASHION_PRODUCT_TYPES

_NON_BUDGET_UNITS = re.compile(
    r"^\s*(?:years?|yrs?|yr|y|months?|m|days?|hours?|hrs?|am|pm|cm|mm|inches?|inch|\"|old|standard|std|class|grade|gen|generation)\b",
    re.I,
)

_AGE_RANGE_RE = re.compile(
    r"\b(?:age[s]?\s*)?(\d{1,2})\s*(?:to|-|and)\s*(\d{1,2})\s*(?:years?|yrs?|yr|y)\b",
    re.I,
)

_AGE_SINGLE_RE = re.compile(
    r"\b(?:age[s]?\s*)?(\d{1,2})\s*(?:years?|yrs?|yr|y)(?:\s*old)?\b",
    re.I,
)

_UNDER_RE = re.compile(
    r"\b(?:under|below|less than|<=?|budget\s*(?:is|of|around|approx|approximately)?|"
    r"my\s+budget\s*(?:is|of)?|around|approx|approximately|within|up\s*to|upto|maximum|max)\s*"
    r"(?:rs\.?|inr|\u20b9)?\s*([\d,]+)\s*(k)?\b",
    re.I,
)

_OVER_RE = re.compile(
    r"\b(?:over|above|greater than|>=?|minimum|min|at least)\s*(?:rs\.?|inr|\u20b9)?\s*([\d,]+)\s*(k)?\b",
    re.I,
)

_RANGE_RE = re.compile(
    r"\b(?:(between|from|price range|range)\s+)?(?:(rs\.?|inr|\u20b9)\s*)?([\d,]+)\s*(k)?\s*(?:-|to|and)\s*(?:(rs\.?|inr|\u20b9)\s*)?([\d,]+)\s*(k)?\b",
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
    "t-shirt": "fashion",
    "tshirt": "fashion",
    "tee": "fashion",
    "shirt": "fashion",
    "jeans": "fashion",
    "trousers": "fashion",
    "pants": "fashion",
    "hoodie": "fashion",
    "jacket": "fashion",
    "kurti": "fashion",
    "kurta": "fashion",
    "saree": "fashion",
    "dress": "fashion",
    "top": "fashion",
    "shorts": "fashion",
    "shoes": "fashion",
    "sneakers": "fashion",
    "sandals": "fashion",
    "boots": "fashion",
    "clothing": "fashion",
    "apparel": "fashion",
    "fashion": "fashion",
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

_GENDER_PATTERNS = [
    ("men", re.compile(r"\b(men|men's|mens|male|gentleman|gents)\b", re.I)),
    ("women", re.compile(r"\b(women|women's|womens|female|ladies|lady)\b", re.I)),
    ("kids", re.compile(r"\b(kids|children|baby|boys?|girls?)\b", re.I)),
    ("unisex", re.compile(r"\b(unisex)\b", re.I)),
]

_FIT_PATTERNS = [
    ("oversized", re.compile(r"\b(oversized|oversize|loose\s*fit|baggy)\b", re.I)),
    ("slim", re.compile(r"\b(slim\s*fit|skinny)\b", re.I)),
    ("regular", re.compile(r"\b(regular\s*fit|classic\s*fit)\b", re.I)),
    ("relaxed", re.compile(r"\b(relaxed\s*fit)\b", re.I)),
]

_STYLE_PATTERNS = [
    ("ethnic", re.compile(r"\b(ethnic|traditional|indian|festive|wedding)\b", re.I)),
    ("party", re.compile(r"\b(party|party\s*wear|clubwear|evening)\b", re.I)),
    ("formal", re.compile(r"\b(formal|office\s*wear|business\s*casual)\b", re.I)),
    ("casual", re.compile(r"\b(casual|daily\s*wear|streetwear)\b", re.I)),
    ("college", re.compile(r"\b(college|campus|student)\b", re.I)),
]

_FASHION_COLORS = [
    "black", "white", "blue", "navy", "red", "green", "grey", "gray",
    "yellow", "pink", "brown", "beige", "purple", "maroon", "orange",
    "olive", "cream", "charcoal", "teal", "mustard"
]

_GARMENT_TYPE_PATTERNS = [
    ("tops", re.compile(r"\b(t-?shirts?|tees?|shirts?|jackets?|hoodies?|sweatshirts?|blazers?|coats?|tops?|kurtas?|sweaters?)\b", re.I)),
    ("bottoms", re.compile(r"\b(jeans|trousers?|pants?|shorts|skirts?|leggings|joggers?|chinos)\b", re.I)),
    ("one-pieces", re.compile(r"\b(dress(?:es)?|kurti(?:s)?|saree(?:s)?|jumpsuit(?:s)?|gown(?:s)?|romper(?:s)?)\b", re.I)),
    ("footwear", re.compile(r"\b(shoes?|sneakers?|sandals?|boots?|loafers?|slippers?|heels?)\b", re.I)),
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

    # --- age specifications (e.g. 9 to 10 years, 5 yrs old) ---
    age_m = _AGE_RANGE_RE.search(lowered)
    if age_m:
        intent.age_min = int(age_m.group(1))
        intent.age_max = int(age_m.group(2))
        intent.fashion_attributes["age_range"] = f"{intent.age_min}-{intent.age_max}y"
        intent.gender = "kids"
        intent.fashion_attributes["gender"] = "kids"
    else:
        age_s = _AGE_SINGLE_RE.search(lowered)
        if age_s:
            single_a = int(age_s.group(1))
            intent.age_min = single_a
            intent.age_max = single_a
            intent.fashion_attributes["age_range"] = f"{single_a}y"
            intent.gender = "kids"
            intent.fashion_attributes["gender"] = "kids"

    # --- budget ---
    range_match = _RANGE_RE.search(lowered)
    under_match = _UNDER_RE.search(lowered)
    over_match = _OVER_RE.search(lowered)

    if range_match:
        kw, cur1, lo, lo_k, cur2, hi, hi_k = range_match.groups()
        after = lowered[range_match.end():]
        if not _NON_BUDGET_UNITS.match(after):
            has_currency = bool(cur1 or cur2 or lo_k or hi_k)
            has_keyword = bool(kw)
            lo_val = _to_number(lo, lo_k)
            hi_val = _to_number(hi, hi_k)
            if has_currency or has_keyword or (lo_val >= 100 and hi_val >= 100):
                intent.min_price = lo_val
                intent.max_price = hi_val

    if not intent.max_price and not intent.min_price:
        if under_match:
            after = lowered[under_match.end():]
            if not _NON_BUDGET_UNITS.match(after):
                intent.max_price = _to_number(under_match.group(1), under_match.group(2))
        if over_match:
            after = lowered[over_match.end():]
            if not _NON_BUDGET_UNITS.match(after):
                intent.min_price = _to_number(over_match.group(1), over_match.group(2))
        if not intent.max_price and not intent.min_price:
            rev_match = _REVERSE_BUDGET_RE.search(lowered)
            if rev_match:
                after = lowered[rev_match.end():]
                if not _NON_BUDGET_UNITS.match(after):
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
        elif req_pt in FASHION_PRODUCT_TYPES:
            intent.category = "fashion"

    # --- fashion attributes ---
    for g_name, g_pat in _GENDER_PATTERNS:
        if g_pat.search(lowered):
            intent.gender = g_name
            intent.fashion_attributes["gender"] = g_name
            break

    for fit_name, fit_pat in _FIT_PATTERNS:
        if fit_pat.search(lowered):
            intent.fit = fit_name
            intent.fashion_attributes["fit"] = fit_name
            break

    for style_name, style_pat in _STYLE_PATTERNS:
        if style_pat.search(lowered):
            intent.style = style_name
            intent.fashion_attributes["style"] = style_name
            break

    for col in _FASHION_COLORS:
        if re.search(rf"\b{col}\b", lowered):
            intent.color = col
            intent.fashion_attributes["color"] = col
            break

    # --- fashion size & garment type ---
    size_match = re.search(r"\b(?:size\s+)?(xxs|xs|s|m|l|xl|xxl|2xl|3xl|4xl)\b", lowered)
    if not size_match:
        size_match = re.search(r"\b(?:uk|us|eu|size)\s*([4-9]|1[0-4])\b", lowered)
    if size_match:
        intent.size = size_match.group(1).upper()
        intent.fashion_attributes["size"] = intent.size

    for gtype, gpat in _GARMENT_TYPE_PATTERNS:
        if gpat.search(lowered):
            intent.garment_type = gtype
            intent.fashion_attributes["garment_type"] = gtype
            break

    if intent.requested_product_type in FASHION_PRODUCT_TYPES or (intent.gender and (intent.fit or intent.style or intent.color or intent.garment_type)):
        intent.category = "fashion"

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
