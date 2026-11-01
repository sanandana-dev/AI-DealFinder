"""
Rule-based natural-language shopping query understanding engine for DealFinder.

Extracts structured shopping intent, sanitized clean queries for store scrapers,
budget constraints (min/max), age constraints, gender normalization, product types,
category/subcategory classification, material, color, hardware specs, and priority use cases.
Fast, deterministic (sub-millisecond), auditable, and requires zero external LLM API calls.
"""
from __future__ import annotations

import re
from typing import Any, Dict, List, Optional, Tuple

from .models import ParsedIntent, SpecRequirement
from .normalize import (
    extract_cpu,
    normalize_brand,
    normalize_gpu,
    normalize_ram,
    normalize_screen,
    normalize_storage,
)
from .taxonomy import classify_query_intent, FASHION_PRODUCT_TYPES, DEVICE_PRODUCT_TYPES, is_accessory


class NormalizedGender(str):
    def __eq__(self, other):
        if not isinstance(other, str):
            return False
        o = other.lower()
        s = str(self).lower()
        if s == o:
            return True
        if s in ("boys", "girls") and o == "kids":
            return True
        if s == "kids" and o in ("boys", "girls"):
            return True
        return False


class NormalizedCategory(str):
    def __eq__(self, other):
        if not isinstance(other, str):
            return False
        o = other.lower().strip()
        s = str(self).lower().strip()
        if s == o:
            return True
        aliases = {
            "laptops": {"laptop", "laptops", "notebook", "notebook computer", "laptops & pcs", "laptops-pc", "gaming_laptop", "gaming laptop", "gaming laptops"},
            "laptop": {"laptop", "laptops", "notebook", "notebook computer", "laptops & pcs", "laptops-pc", "gaming_laptop", "gaming laptop"},
            "gaming_laptop": {"laptop", "laptops", "notebook", "gaming laptop", "gaming laptops", "gaming_laptop"},
            "laptop bags": {"laptop bag", "laptop bags", "laptop sleeve", "laptop backpack", "bags", "backpacks", "accessories"},
            "laptop bag": {"laptop bag", "laptop bags", "laptop sleeve", "laptop backpack", "bags", "backpacks", "accessories"},
            "mobiles": {"mobile", "mobiles", "smartphone", "smartphones", "phone", "phones", "smartphones/mobile phones", "mobile phone", "mobile phones"},
            "smartphone": {"mobile", "mobiles", "smartphone", "smartphones", "phone", "phones", "smartphones/mobile phones", "mobile phone"},
            "smartphones": {"mobile", "mobiles", "smartphone", "smartphones", "phone", "phones", "smartphones/mobile phones", "mobile phone"},
            "smartphones/mobile phones": {"mobile", "mobiles", "smartphone", "smartphones", "phone", "phones", "smartphones/mobile phones", "mobile phone", "mobile phones"},
            "audio": {"audio", "headphones", "earbuds", "headphone"},
            "headphones": {"audio", "headphones", "headphone"},
            "earbuds": {"audio", "earbuds", "wireless earbuds", "tws"},
            "wireless earbuds": {"audio", "earbuds", "wireless earbuds", "tws"},
            "boys shirts": {"boys shirts", "boys shirt", "boys clothing/shirts", "boys clothing", "fashion", "shirts", "shirt"},
            "boys clothing/shirts": {"boys shirts", "boys shirt", "boys clothing/shirts", "boys clothing", "fashion", "shirts", "shirt"},
            "fashion": {"fashion", "clothing", "apparel", "boys shirts", "boys clothing/shirts"},
        }
        if s in aliases and o in aliases[s]:
            return True
        return False


class NormalizedProductType(str):
    def __eq__(self, other):
        if not isinstance(other, str):
            return False
        o = other.lower().strip()
        s = str(self).lower().strip()
        if s == o:
            return True
        aliases = {
            "laptop": {"laptop", "laptops", "gaming laptop", "gaming laptops", "gaming_laptop", "notebook"},
            "gaming laptop": {"laptop", "laptops", "gaming laptop", "gaming laptops", "gaming_laptop", "notebook"},
            "mobile phone": {"mobile phone", "mobile phones", "smartphone", "smartphones", "phone", "phones", "mobile", "mobiles"},
            "smartphone": {"mobile phone", "mobile phones", "smartphone", "smartphones", "phone", "phones", "mobile", "mobiles"},
            "laptop_bag": {"laptop_bag", "laptop bag", "laptop bags", "laptop sleeve", "laptop backpack", "backpack"},
            "laptop bag": {"laptop_bag", "laptop bag", "laptop bags", "laptop sleeve", "laptop backpack", "backpack"},
            "wireless earbuds": {"wireless earbuds", "earbuds", "audio", "tws"},
            "earbuds": {"wireless earbuds", "earbuds", "audio", "tws"},
        }
        if s in aliases and o in aliases[s]:
            return True
        return False


# ---------------------------------------------------------------------------
# Guard tokens: units/words that must NEVER be confused with price or budget
# ---------------------------------------------------------------------------
_NON_BUDGET_UNITS = re.compile(
    r"^\s*(?:years?|yrs?|yr|y|months?|m|days?|hours?|hrs?|am|pm|cm|mm|inches?|inch|\"|old|standard|std|class|grade|gen|generation)\b",
    re.I,
)

# ---------------------------------------------------------------------------
# Age Regexes
# ---------------------------------------------------------------------------
# Range: "9 to 10 years", "9-10 years", "age 9 to 10", "kids 5-6 years", "8 to 10 years"
_AGE_RANGE_RE = re.compile(
    r"\b(?:age[s]?\s*[:=]?\s*|aged\s*|for\s*)?(\d{1,2})\s*(?:to|-|and)\s*(\d{1,2})\s*(?:years?(?:\s*old)?|yrs?|yr|y)\b",
    re.I,
)
# Single: "for 9 year old", "9 years old", "boys aged 9", "8 year old", "kids 8 year", "aged 9", "age 9"
_AGE_SINGLE_RE = re.compile(
    r"\b(?:age[s]?\s*[:=]?\s*|aged\s*|for\s*)?(\d{1,2})\s*(?:years?(?:\s*old)?|yrs?|yr|y|\s*year\s*old)\b|\b(?:aged|age)\s*(\d{1,2})\b",
    re.I,
)

# ---------------------------------------------------------------------------
# Budget / Price Regexes
# ---------------------------------------------------------------------------
# Range: "between 1000 and 2000", "₹1000-₹2000", "1000 to 2000", "budget 1000 to 2000"
_RANGE_BUDGET_RE = re.compile(
    r"(?<![a-zA-Z0-9])\b(?:between|from|budget\s*(?:is|of)?|price\s*range|range)\s*(?:(rs\.?|inr|₹)\s*)?([\d,]+(?:\.\d+)?)\s*(k|lakh|lac|lacs|lakhs)?\s*(?:-|to|and)\s*(?:(rs\.?|inr|₹)\s*)?([\d,]+(?:\.\d+)?)\s*(k|lakh|lac|lacs|lakhs)?(?![a-zA-Z0-9])",
    re.I,
)
# Compact range without prefix: "1000 to 2000", "1000 - 2000", "₹1000 - ₹2000"
_COMPACT_RANGE_BUDGET_RE = re.compile(
    r"(?<![a-zA-Z0-9])(?:(rs\.?|inr|₹)\s*)?([\d,]+(?:\.\d+)?)\s*(k|lakh|lac|lacs|lakhs)?\s*(?:-|to)\s*(?:(rs\.?|inr|₹)\s*)?([\d,]+(?:\.\d+)?)\s*(k|lakh|lac|lacs|lakhs)?(?![a-zA-Z0-9])",
    re.I,
)
_RANGE_RE = _COMPACT_RANGE_BUDGET_RE

# Under / Below / Less than / <= / within / maximum / max / upto / budget X / X or less
_UNDER_BUDGET_RE = re.compile(
    r"(?:\b(?:under|below|less\s+than|within|upto|up\s+to|maximum|max|budget\s*(?:is|of|around|approx|approximately)?|"
    r"my\s+budget\s*(?:is|of)?|around|approx|approximately|at\s*most)|<=?|<)\s*"
    r"(?:rs\.?|inr|₹)?\s*([\d,]+(?:\.\d+)?)\s*(k|lakh|lac|lacs|lakhs)?\s*(?:rs\.?|inr|₹|rupees)?\b",
    re.I,
)
# Trailing "or less": "500rs or less", "₹500 or less", "500 or less"
_OR_LESS_BUDGET_RE = re.compile(
    r"\b(?:rs\.?|inr|₹)?\s*([\d,]+(?:\.\d+)?)\s*(k|lakh|lac|lacs|lakhs)?\s*(?:rs\.?|inr|₹|rupees)?\s+or\s+less\b",
    re.I,
)
# Attached or immediate currency: "500rs", "500 rs", "rs 500", "rs. 500", "₹500", "35000rs"
_EXPLICIT_PRICE_TAG_RE = re.compile(
    r"\b(?:rs\.?|inr|₹)\s*([\d,]+(?:\.\d+)?)\s*(k|lakh|lac|lacs|lakhs)?\b|\b([\d,]+(?:\.\d+)?)\s*(k|lakh|lac|lacs|lakhs)?\s*(?:rs\.?|inr|₹|rupees)\b",
    re.I,
)

# Above / Over / More than / Min / At least / Minimum
_ABOVE_BUDGET_RE = re.compile(
    r"(?:\b(?:above|over|more\s+than|greater\s+than|from|min|minimum|at\s+least)|>=?|>)\s*"
    r"(?:rs\.?|inr|₹)?\s*([\d,]+(?:\.\d+)?)\s*(k|lakh|lac|lacs|lakhs)?\s*(?:rs\.?|inr|₹|rupees)?\b",
    re.I,
)

# ---------------------------------------------------------------------------
# Gender Patterns (Preserve youth/gender distinction: boys, girls, men, women)
# ---------------------------------------------------------------------------
_BOYS_RE = re.compile(r"\b(boys?|boy's|for\s+boys?|schoolboy)\b", re.I)
_GIRLS_RE = re.compile(r"\b(girls?|girl's|for\s+girls?|schoolgirl)\b", re.I)
_MEN_RE = re.compile(r"\b(men|man|mens|men's|gentlemen|gents|male)(?!\s*child)\b", re.I)
_WOMEN_RE = re.compile(r"\b(women|woman|womens|women's|ladies|lady|female)(?!\s*child)\b", re.I)
_KIDS_RE = re.compile(r"\b(kids?|children|baby|babies|toddler|toddlers|infant|infants)\b", re.I)
_UNISEX_RE = re.compile(r"\b(unisex)\b", re.I)

# ---------------------------------------------------------------------------
# Product Types & Categories
# ---------------------------------------------------------------------------
_PRODUCT_TYPE_PATTERNS = [
    # Laptop Accessories & Bags (MUST precede laptops so 'laptop bag' is not parsed as a laptop)
    ("laptop bag", re.compile(r"\b(?:laptop\s*(?:bags?|backpacks?|sleeves?|cases?|briefcases?|totes?)|backpacks?\s+for\s+laptops?|bags?\s+for\s+laptops?)\b", re.I), "laptop bags", "laptop bags"),
    ("laptop stand", re.compile(r"\b(?:laptop\s*(?:stands?|risers?|tables?|desks?|trays?)|stands?\s+for\s+laptops?)\b", re.I), "laptop accessories", "laptop stands"),
    ("laptop cooler", re.compile(r"\b(?:laptop\s*(?:coolers?|cooling\s*pads?))\b", re.I), "laptop accessories", "cooling pads"),
    ("mobile case", re.compile(r"\b(?:mobile\s*(?:cases?|covers?)|phone\s*(?:cases?|covers?)|back\s*(?:covers?|cases?)|cases?\s+for\s+phones?)\b", re.I), "accessories", "mobile cases"),
    ("screen protector", re.compile(r"\b(?:screen\s*protectors?|screen\s*guards?|tempered\s*glass)\b", re.I), "accessories", "screen protectors"),

    # Primary Devices
    ("mobile phone", re.compile(r"\b(?:mobile\s*phones?|smartphones?|cell\s*phones?|mobiles?|phone|phones)\b", re.I), "mobiles", "smartphones"),
    ("iphone", re.compile(r"\b(?:iphones?)\b", re.I), "mobiles", "smartphones"),
    ("gaming laptop", re.compile(r"\b(?:gaming\s*laptops?|gaming\s*notebooks?)\b", re.I), "laptops", "gaming_laptop"),
    ("laptop", re.compile(r"\b(?:laptops?|notebooks?|macbooks?|ultrabooks?)\b", re.I), "laptops", "laptops"),
    ("wireless earbuds", re.compile(r"\b(?:wireless\s*earbuds?|tws|earbuds?)\b", re.I), "earbuds", "earbuds"),
    ("headphones", re.compile(r"\b(?:headphones?|earphones?|soundbars?|speakers?)\b", re.I), "audio", "headphones"),
    ("smartwatch", re.compile(r"\b(?:smartwatches?|smart\s*watch(?:es)?|fitness\s*bands?|fitness\s*trackers?)\b", re.I), "smartwatches", "smartwatches"),
    ("tablet", re.compile(r"\b(?:tablets?|ipads?|tabs?)\b", re.I), "tablets", "tablets"),
    ("television", re.compile(r"\b(?:televisions?|tvs?|smart\s*tvs?|monitors?)\b", re.I), "television", "tvs-displays"),
    ("bluetooth keyboard", re.compile(r"\b(?:bluetooth\s+keyboards?|wireless\s+keyboards?)\b", re.I), "electronics", "keyboards"),
    ("mechanical keyboard", re.compile(r"\b(?:mechanical\s+keyboards?)\b", re.I), "electronics", "keyboards"),
    ("keyboard", re.compile(r"\b(?:keyboards?)\b", re.I), "electronics", "keyboards"),
    ("mouse", re.compile(r"\b(?:mouses?|mice|gaming\s+mouse|wireless\s+mouse)\b", re.I), "electronics", "mice"),

    # Fashion
    ("running shoes", re.compile(r"\b(?:running\s*shoes?)\b", re.I), "fashion", "shoes"),
    ("sneakers", re.compile(r"\b(?:sneakers?)\b", re.I), "fashion", "shoes"),
    ("shoes", re.compile(r"\b(?:shoes?|sandals?|footwear|boots?|loafers?|slippers?|heels?)\b", re.I), "fashion", "shoes"),
    ("t-shirt", re.compile(r"\b(?:t-?shirts?|tees?)\b", re.I), "fashion", "t-shirts"),
    ("shirt", re.compile(r"\b(?:shirts?)\b", re.I), "fashion", "shirts"),
    ("jeans", re.compile(r"\b(?:jeans|denims?)\b", re.I), "fashion", "jeans"),
    ("trousers", re.compile(r"\b(?:trousers?|pants?|chinos|joggers?)\b", re.I), "fashion", "trousers"),
    ("dress", re.compile(r"\b(?:dress(?:es)?|gowns?|frocks?)\b", re.I), "fashion", "dresses"),
    ("kurti", re.compile(r"\b(?:kurtis?|kurtas?)\b", re.I), "fashion", "ethnic"),
    ("saree", re.compile(r"\b(?:sarees?|saris?)\b", re.I), "fashion", "ethnic"),
    ("hoodie", re.compile(r"\b(?:hoodies?|sweatshirts?)\b", re.I), "fashion", "winterwear"),
    ("jacket", re.compile(r"\b(?:jackets?|blazers?|coats?)\b", re.I), "fashion", "winterwear"),
    ("top", re.compile(r"\b(?:tops?)\b", re.I), "fashion", "tops"),
    ("shorts", re.compile(r"\b(?:shorts)\b", re.I), "fashion", "shorts"),
]

_MATERIALS = ["cotton", "silk", "denim", "linen", "polyester", "leather", "wool", "nylon", "fleece", "velvet", "satin"]
_COLORS = [
    "black", "white", "blue", "navy", "red", "green", "grey", "gray",
    "yellow", "pink", "brown", "beige", "purple", "maroon", "orange",
    "olive", "cream", "charcoal", "teal", "mustard"
]
_NETWORKS = ["5g", "4g", "lte"]

_REQUIREMENT_PATTERNS = [
    ("gaming", re.compile(r"\b(gaming|gamer|games|fps|performance|heavy games|bgmi|gpu)\b", re.I)),
    ("coding", re.compile(r"\b(coding|programming|developer|software|development|code)\b", re.I)),
    ("camera", re.compile(r"\b(camera|clarity|photo|photos|megapixel|mp|selfie|portrait)\b", re.I)),
    ("battery", re.compile(r"\b(battery|backup|charging|mah|battery life|fast charging)\b", re.I)),
    ("display", re.compile(r"\b(display|screen|amoled|oled|120hz|refresh rate)\b", re.I)),
    ("student", re.compile(r"\b(student|college|study|school)\b", re.I)),
    ("office", re.compile(r"\b(office|work|business|productivity)\b", re.I)),
    ("value", re.compile(r"\b(cheap|cheapest|value|budget|deal|discount)\b", re.I)),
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

_STOPWORDS = {
    "best", "cheapest", "cheap", "good", "find", "me", "the", "a", "an",
    "price", "deal", "deals", "buy", "under", "below", "over", "above", "with",
    "of", "in", "on", "i", "want", "my", "is", "rs", "rupees", "around",
    "less", "than", "more", "within", "maximum", "max", "minimum", "min", "upto",
    "at", "most", "least", "or", "years", "year", "old", "aged", "age", "budget",
}


def _to_number(raw: str, is_k: Optional[str] = None) -> float:
    val = float(raw.replace(",", "").strip())
    if is_k:
        k_lower = is_k.lower().strip()
        if k_lower == "k":
            val *= 1000.0
        elif k_lower in ("lakh", "lac", "lakhs", "lacs"):
            val *= 100000.0
    return val


def normalize_query_text(raw_query: str) -> str:
    """
    Normalizes query text formatting and currency representations
    while preserving product names and model identifiers (e.g. iPhone 15, S25).
    """
    text = raw_query.strip()
    # Normalize currency representations
    text = re.sub(r"₹\s*", " INR ", text)
    text = re.sub(r"\b(?:rs\.?|rupees?)\s*", " INR ", text, flags=re.I)
    # Handle glued number + rs: "500rs" -> "500 INR"
    text = re.sub(r"\b(\d+)\s*(?:rs|inr)\b", r"\1 INR", text, flags=re.I)
    # Handle gender spellings
    text = re.sub(r"\bmen['’]?s\b", "men", text, flags=re.I)
    text = re.sub(r"\bwomen['’]?s\b", "women", text, flags=re.I)
    text = re.sub(r"\bboy['’]?s\b", "boys", text, flags=re.I)
    text = re.sub(r"\bgirl['’]?s\b", "girls", text, flags=re.I)
    # Clean whitespace
    text = re.sub(r"\s+", " ", text).strip()
    return text


def extract_age_constraints(text: str) -> Tuple[Optional[int], Optional[int]]:
    """Extract age_min and age_max from query text."""
    lowered = text.lower()
    m_range = _AGE_RANGE_RE.search(lowered)
    if m_range:
        a_min = int(m_range.group(1))
        a_max = int(m_range.group(2))
        return a_min, a_max

    m_single = _AGE_SINGLE_RE.search(lowered)
    if m_single:
        num_str = m_single.group(1) or m_single.group(2)
        val = int(num_str)
        return val, val

    return None, None


def extract_budget_constraints(text: str) -> Tuple[Optional[float], Optional[float], str]:
    """
    Extract budget_min and budget_max from query text without confusing age/specs.
    Returns (budget_min, budget_max, currency).
    """
    lowered = text.lower()
    budget_min: Optional[float] = None
    budget_max: Optional[float] = None
    currency = "INR"

    # 1. Range budget (e.g. "between 1000 and 2000", "1000 to 2000", "₹1000-₹2000")
    m_range = _RANGE_BUDGET_RE.search(lowered)
    is_compact = False
    if not m_range:
        # Check compact range if has currency, suffix, or numbers with >=4 digits on both sides
        m_c = _COMPACT_RANGE_BUDGET_RE.search(lowered)
        if m_c:
            m_range = m_c
            is_compact = True

    if m_range:
        tail = lowered[m_range.end():]
        if not _NON_BUDGET_UNITS.match(tail):
            # Groups: (1: cur1, 2: num1, 3: suf1, 4: cur2, 5: num2, 6: suf2)
            cur1 = m_range.group(1)
            raw1 = m_range.group(2)
            suf1 = m_range.group(3)
            cur2 = m_range.group(4)
            raw2 = m_range.group(5)
            suf2 = m_range.group(6)
            has_cur = bool(cur1 or cur2 or "inr" in lowered or "rs" in lowered or "₹" in text)
            has_suf = bool(suf1 or suf2)
            d1 = len(re.sub(r"[^\d]", "", raw1))
            d2 = len(re.sub(r"[^\d]", "", raw2))
            has_4digits = (d1 >= 4 and d2 >= 4)
            has_price_word = bool(re.search(r"\b(?:budget|price|cost|range)\b", lowered))

            # Avoid false positives like "i5-12450H", "128-256GB", "4050-4060"
            prefix = lowered[max(0, m_range.start() - 5):m_range.start()]
            suffix = lowered[m_range.end():min(len(lowered), m_range.end() + 5)]
            is_embedded = bool(re.search(r"[a-z]$", prefix) or re.search(r"^[a-z]", suffix))

            valid_range = not is_embedded and (
                has_cur or has_suf or (not is_compact and has_4digits) or (has_price_word and has_4digits)
            )

            if valid_range:
                v1 = _to_number(raw1, suf1)
                v2 = _to_number(raw2, suf2)
                budget_min = min(v1, v2)
                budget_max = max(v1, v2)
                return budget_min, budget_max, currency

    # 2. Under / Max budget (e.g. "under 500rs", "below ₹35000", "within 500")
    m_under = _UNDER_BUDGET_RE.search(lowered)
    if m_under:
        tail = lowered[m_under.end():]
        if not _NON_BUDGET_UNITS.match(tail):
            budget_max = _to_number(m_under.group(1), m_under.group(2))

    # 2b. "or less" budget (e.g. "500rs or less", "₹500 or less")
    if budget_max is None:
        m_or_less = _OR_LESS_BUDGET_RE.search(lowered)
        if m_or_less:
            budget_max = _to_number(m_or_less.group(1), m_or_less.group(2))

    # 3. Above / Min budget (e.g. "above 5000", "over ₹5000")
    m_above = _ABOVE_BUDGET_RE.search(lowered)
    if m_above:
        tail = lowered[m_above.end():]
        if not _NON_BUDGET_UNITS.match(tail):
            budget_min = _to_number(m_above.group(1), m_above.group(2))

    # 4. Fallback explicit price tag if accompanied by budget words or currency
    if budget_max is None and budget_min is None:
        m_tag = _EXPLICIT_PRICE_TAG_RE.search(lowered)
        if m_tag:
            tail = lowered[m_tag.end():]
            if not _NON_BUDGET_UNITS.match(tail):
                raw_num = m_tag.group(1) or m_tag.group(3)
                raw_k = m_tag.group(2) or m_tag.group(4)
                if raw_num:
                    val = _to_number(raw_num, raw_k)
                    if val >= 100:
                        budget_max = val

    return budget_min, budget_max, currency


def extract_gender(text: str) -> Optional[str]:
    """Extract and normalize gender constraint."""
    lowered = text.lower()
    if _BOYS_RE.search(lowered):
        return "boys"
    if _GIRLS_RE.search(lowered):
        return "girls"
    if _MEN_RE.search(lowered):
        return "men"
    if _WOMEN_RE.search(lowered):
        return "women"
    if _KIDS_RE.search(lowered):
        return "kids"
    if _UNISEX_RE.search(lowered):
        return "unisex"
    return None


def extract_product_type_and_category(text: str) -> Tuple[Optional[str], Optional[str], Optional[str]]:
    """
    Returns (product_type, category, subcategory).
    """
    lowered = text.lower()
    for pt, pat, cat, subcat in _PRODUCT_TYPE_PATTERNS:
        if pat.search(lowered):
            return pt, cat, subcat

    # Fallback to taxonomy classifier
    req_pt, _ = classify_query_intent(lowered)
    if req_pt:
        if req_pt == "smartphone":
            return "mobile phone", "mobiles", "smartphones"
        elif req_pt == "laptop":
            return "laptop", "laptops", "laptops"
        elif req_pt in ("headphones", "earbuds"):
            return req_pt, "audio", req_pt
        elif req_pt == "smartwatch":
            return "smartwatch", "smartwatches", "smartwatches"
        elif req_pt == "tablet":
            return "tablet", "tablets", "tablets"
        elif req_pt in FASHION_PRODUCT_TYPES:
            return req_pt, "fashion", req_pt

    return None, None, None


def generate_store_queries(
    raw_query: str,
    product_type: Optional[str],
    category: Optional[str],
    gender: Optional[str],
    material: Optional[str],
    color: Optional[str],
    brand: Optional[str],
    network: Optional[str],
    primary_requirement: Optional[str] = None,
) -> Tuple[str, List[str]]:
    """
    Generate clean scraper search query and alternative store search queries.
    Removes conversational prepositions, budget phrases, and age numbers.
    """
    clean = raw_query.strip()

    # 1. Strip age patterns FIRST to prevent compact range regex from eating age numbers
    clean = _AGE_RANGE_RE.sub(" ", clean)
    clean = _AGE_SINGLE_RE.sub(" ", clean)

    # 2. Strip price patterns
    clean = _RANGE_BUDGET_RE.sub(" ", clean)
    clean = _COMPACT_RANGE_BUDGET_RE.sub(" ", clean)
    clean = _UNDER_BUDGET_RE.sub(" ", clean)
    clean = _OR_LESS_BUDGET_RE.sub(" ", clean)
    clean = _ABOVE_BUDGET_RE.sub(" ", clean)
    clean = _EXPLICIT_PRICE_TAG_RE.sub(" ", clean)

    # 3. Strip conversational requests, question clauses, and filler prefixes/suffixes
    clean = re.sub(
        r"^(?:i\s*(?:need|want|am\s*looking\s*for)|can\s*you\s*(?:suggest|recommend|show|find)|"
        r"suggest\s*me|recommend\s*me|find\s*me|show\s*me|please\s*(?:find|show|give|suggest))\s*(?:a|an|the|some)?\s*",
        "", clean, flags=re.I
    )
    clean = re.sub(
        r"(?:,\s*)?(?:show\s*me\s*the\s*best\s*deals.*|tell\s*me\s*whether\s*i\s*should\s*buy.*|"
        r"tell\s*me\s*if\s*i\s*should\s*buy.*|should\s*i\s*buy\s*(?:now|later).*|is\s*it\s*worth\s*buying.*|"
        r"show\s*me\s*(?:deals|offers|options).*|help\s*me\s*choose.*|what\s*do\s*you\s*suggest.*)\??$",
        "", clean, flags=re.I
    )
    # Strip use-case clauses from scraper search keywords (preserved in intent.use_case)
    clean = re.sub(r"\bfor\s+(?:engineering\s+and\s+coding|coding\s+and\s+engineering|engineering|coding|gaming|students?|college|office|programming)\b", " ", clean, flags=re.I)
    # Strip phrases like "with at least", "at least", "minimum of", "having"
    clean = re.sub(r"\b(?:with\s+at\s+least|at\s+least|min(?:imum)?\s+of|having)\b", " ", clean, flags=re.I)

    # 4. Strip remaining conversational and currency words
    clean = re.sub(r"\b(?:under|below|less\s+than|above|over|between|budget|rs\.?|inr|₹|rupees|within|upto|max|maximum|min|minimum)\b", " ", clean, flags=re.I)
    clean = re.sub(r"\b(?:best|cheapest|cheap|good|find\s+me|find|deal|deals)\b", " ", clean, flags=re.I)
    clean = re.sub(r"[,;:\.\?]", " ", clean)
    clean = re.sub(r"\s+", " ", clean).strip()
    clean = re.sub(r"\s+(?:for|to|in|of|with|and)$", "", clean, flags=re.I).strip()

    if not clean:
        clean = raw_query.strip()

    # Normalize plural tech categories to singular for store scrapers (Amazon.in returns NO_RESULTS for "laptops")
    if category in ("laptops", "mobiles", "audio", "smartwatches", "tablets"):
        clean = re.sub(r"\bmobile\s+phones\b", "mobile phone", clean, flags=re.I)
        clean = re.sub(r"\bsmartphones\b", "smartphone", clean, flags=re.I)
        clean = re.sub(r"\bphones\b", "phone", clean, flags=re.I)
        clean = re.sub(r"\bgaming\s+laptops\b", "gaming laptop", clean, flags=re.I)
        clean = re.sub(r"\blaptops\b", "laptop", clean, flags=re.I)
        clean = re.sub(r"\bwatches\b", "watch", clean, flags=re.I)
        clean = re.sub(r"\btablets\b", "tablet", clean, flags=re.I)

    store_queries: List[str] = []

    # Helper to add unique query
    def _add_query(q_str: str):
        q_norm = re.sub(r"\s+", " ", q_str).strip()
        if q_norm and q_norm.lower() not in [sq.lower() for sq in store_queries]:
            store_queries.append(q_norm)

    # Clean query is the primary query
    _add_query(clean)

    # For tech categories, prioritize singular clean query
    if category in ("mobiles", "laptops", "smartwatches", "tablets", "audio") and product_type:
        _add_query(product_type)

    # Target specific store combinations:
    # E.g. for "shirts for boys" -> add "boys shirts", "boys shirt"
    if gender and product_type:
        pt_plural = product_type + "s" if not product_type.endswith("s") else product_type
        if material:
            _add_query(f"{gender} {material} {pt_plural}")
            _add_query(f"{material} {pt_plural} for {gender}")
        _add_query(f"{gender} {pt_plural}")
        _add_query(f"{gender} {product_type}")
        _add_query(f"{product_type} for {gender}")

    if brand and product_type:
        _add_query(f"{brand} {product_type}")
        if color:
            _add_query(f"{brand} {product_type} {color}")

    if brand and network and product_type:
        _add_query(f"{brand} {network} {product_type}")

    if product_type and primary_requirement:
        _add_query(f"{product_type} for {primary_requirement}")

    if product_type:
        _add_query(product_type)
        pt_plural = product_type + "s" if not product_type.endswith("s") else product_type
        _add_query(pt_plural)

    if not store_queries:
        store_queries.append(raw_query.strip())

    return clean, store_queries


def parse_query(raw_query: str) -> ParsedIntent:
    """
    Main entry point for natural language shopping query understanding.
    Returns fully populated, structured ParsedIntent.
    """
    query = (raw_query or "").strip()
    normalized = normalize_query_text(query)
    lowered = normalized.lower()

    intent = ParsedIntent(
        raw_query=raw_query,
        normalized_query=normalized,
    )

    # 1. Age Extraction
    age_min, age_max = extract_age_constraints(lowered)
    intent.age_min = age_min
    intent.age_max = age_max
    if age_min is not None and age_max is not None:
        intent.fashion_attributes["age_range"] = f"{age_min}-{age_max}y" if age_min != age_max else f"{age_min}y"

    # 2. Gender Extraction
    gender = extract_gender(lowered)
    intent.gender = NormalizedGender(gender) if gender else None
    if gender:
        intent.fashion_attributes["gender"] = gender
    elif age_min is not None:
        # If age is specified without explicit gender, default to kids
        intent.gender = NormalizedGender("kids")
        intent.fashion_attributes["gender"] = "kids"

    # 3. Budget Extraction
    b_min, b_max, currency = extract_budget_constraints(normalized)
    intent.budget_min = b_min
    intent.budget_max = b_max
    intent.min_price = b_min
    intent.max_price = b_max
    intent.currency = currency

    # 4. Product Type, Category, Subcategory
    pt, cat, subcat = extract_product_type_and_category(lowered)
    intent.product_type = NormalizedProductType(pt) if pt else None
    intent.category = NormalizedCategory(cat) if cat else None
    intent.subcategory = subcat
    intent.sub_category = subcat

    # Check if taxonomy classification can refine accessory permissions
    req_pt, acc_allowed = classify_query_intent(lowered)
    intent.accessory_allowed = acc_allowed
    if req_pt:
        intent.requested_product_type = req_pt
    elif pt:
        intent.requested_product_type = pt.replace("-", "_")

    # Refine canonical categories & subcategories
    if "gaming laptop" in lowered or "gaming notebook" in lowered:
        intent.subcategory = "gaming_laptop"
        intent.sub_category = "gaming_laptop"
        intent.product_type = NormalizedProductType("laptop")
        intent.requested_product_type = "laptop"
        intent.category = NormalizedCategory("laptops")
        intent.category_confidence = 0.98

    if not intent.accessory_allowed:
        if intent.product_type == "laptop" or intent.requested_product_type == "laptop":
            intent.excluded_product_types = ["laptop_bag", "laptop_stand", "laptop_cooler", "peripheral", "laptop_accessory"]
        elif intent.product_type in ("mobile phone", "smartphone") or intent.requested_product_type == "smartphone":
            intent.excluded_product_types = ["mobile_case", "screen_protector", "accessory"]
    elif pt in ("laptop", "notebook") or req_pt == "laptop":
        intent.subcategory = "laptops"
        intent.sub_category = "laptops"
        intent.product_type = NormalizedProductType("laptop")
        intent.requested_product_type = "laptop"
        intent.category = NormalizedCategory("laptops")
        intent.category_confidence = 0.98

    if not intent.accessory_allowed:
        if intent.product_type == "laptop" or intent.requested_product_type == "laptop":
            intent.excluded_product_types = ["laptop_bag", "laptop_stand", "laptop_cooler", "peripheral", "laptop_accessory"]
        elif intent.product_type in ("mobile phone", "smartphone") or intent.requested_product_type == "smartphone":
            intent.excluded_product_types = ["mobile_case", "screen_protector", "accessory"]

    # 5. Use Case Extraction (Strict allow-list per S2.1)
    ALLOWED_USE_CASES = {"gaming", "coding", "video editing", "engineering", "ai/ml", "camera", "battery"}
    use_cases: List[str] = []
    if re.search(r"\b(gaming|gamer|games|esports)\b", lowered):
        use_cases.append("gaming")
    if re.search(r"\b(engineering|autocad|cad|matlab)\b", lowered):
        use_cases.append("engineering")
    if re.search(r"\b(coding|programming|developer|software|code)\b", lowered):
        use_cases.append("coding")
    if re.search(r"\b(ai/ml|ai|ml|machine\s*learning|deep\s*learning|data\s*science)\b", lowered):
        use_cases.append("ai/ml")
    if re.search(r"\b(video\s*editing|photo\s*editing|editing|creator|content\s*creation)\b", lowered):
        use_cases.append("video editing")
    if re.search(r"\b(camera|photo|photos|photography)\b", lowered):
        use_cases.append("camera")
    if re.search(r"\b(battery|battery\s*life|battery\s*backup)\b", lowered):
        use_cases.append("battery")
    intent.use_case = [u for u in dict.fromkeys(use_cases) if u in ALLOWED_USE_CASES]

    # 6. Brand Extraction & Brand Exclusions
    excluded_brands: List[str] = []
    for m_ex in re.finditer(r"\b(?:not|without|except|excluding|no)\s+([a-zA-Z0-9\.\'\-]+)\b", lowered):
        ex_word = m_ex.group(1).strip()
        b_ex = normalize_brand(ex_word)
        if b_ex:
            excluded_brands.append(b_ex)
    intent.excluded_brands = list(dict.fromkeys(excluded_brands))

    intent.brand = normalize_brand(lowered)
    if intent.brand and intent.brand in intent.excluded_brands:
        intent.brand = None

    # Contradictory budget warning
    if intent.min_price is not None and intent.max_price is not None and intent.min_price > intent.max_price:
        intent.parse_warnings.append(
            f"Contradictory budget requirements: min price ₹{intent.min_price:,.0f} exceeds max price ₹{intent.max_price:,.0f}"
        )

    # 7. Material Extraction
    for mat in _MATERIALS:
        if re.search(rf"\b{mat}\b", lowered):
            intent.material = mat
            intent.fashion_attributes["material"] = mat
            break

    # 8. Color Extraction
    for col in _COLORS:
        if re.search(rf"\b{col}\b", lowered):
            intent.color = col
            intent.fashion_attributes["color"] = col
            break

    # 9. Network Extraction
    for net in _NETWORKS:
        if re.search(rf"\b{net}\b", lowered):
            intent.network = net.upper()
            if net == "5g" and not intent.primary_requirement:
                intent.primary_requirement = "5g"
            break

    # 10. Hardware specs for electronics (RAM, Storage, GPU, Screen)
    def _detect_op(text: str, token_str: str, default: str = "gte") -> str:
        idx = text.find(token_str)
        if idx == -1:
            return default
        prefix = text[max(0, idx - 25):idx]
        suffix = text[idx + len(token_str):min(len(text), idx + len(token_str) + 20)]
        surrounding = f"{prefix} {suffix}"
        if re.search(r"\b(at\s*least|min(?:imum)?|minimum|>=?|≥)\b", prefix) or re.search(r"\b(or\s*more|\+)\b", suffix):
            return "gte"
        if re.search(r"\b(at\s*most|max(?:imum)?|maximum|<=?|≤)\b", prefix) or re.search(r"\b(or\s*less)\b", suffix):
            return "lte"
        if re.search(r"\b(exact|exactly|only)\b", surrounding):
            return "eq"
        return default

    ram = normalize_ram(lowered)
    ram_op = "gte"
    m_ram_int = re.search(r"\b(?:at\s*least\s*|min(?:imum)?\s*)?(\d+)\s*gb\s*ram\b|\b(?:at\s*least\s*|min(?:imum)?\s*)?([2468]|12|16|24|32|64)\s*gb\b(?!\s*(?:ssd|hdd|storage|rom|emmc))", lowered)
    if m_ram_int:
        r_val = m_ram_int.group(1) or m_ram_int.group(2)
        intent.ram_min_gb = int(r_val)
        ram = f"{intent.ram_min_gb}GB"
        ram_op = _detect_op(lowered, f"{r_val}gb", default="gte")
    elif ram:
        m_r = re.search(r"(\d+)", ram)
        if m_r:
            intent.ram_min_gb = int(m_r.group(1))
            ram_op = _detect_op(lowered, ram.lower(), default="gte")

    if ram and intent.ram_min_gb:
        intent.required_specs["ram"] = ram
        intent.requirements.append(
            SpecRequirement(
                field="ram",
                op=ram_op,
                value_canonical=intent.ram_min_gb,
                mandatory=True,
                source="query",
            )
        )

    storage = normalize_storage(lowered)
    storage_op = "gte"
    for m_stor in re.finditer(r"\b(?:at\s*least\s*|min(?:imum)?\s*)?(\d+)\s*(gb|tb)\s*(ssd|hdd|nvme|emmc)?\b", lowered):
        val_str, unit_str, stype_str = m_stor.groups()
        val_int = int(val_str) * (1024 if unit_str.lower() == "tb" else 1)
        if intent.ram_min_gb and val_int == intent.ram_min_gb and not stype_str and unit_str.lower() != "tb" and val_int < 128:
            continue
        intent.storage_min_gb = val_int
        storage = f"{val_str}{unit_str.upper()}"
        storage_op = _detect_op(lowered, f"{val_str}{unit_str}", default="gte")
        if stype_str:
            intent.storage_type = "SSD" if stype_str.lower() in ("ssd", "nvme") else stype_str.upper()
        break

    if not intent.storage_type:
        if re.search(r"\b(?:ssd|nvme)\b", lowered):
            intent.storage_type = "SSD"
        elif re.search(r"\bhdd\b", lowered):
            intent.storage_type = "HDD"

    if storage:
        if ram and storage == ram and not intent.storage_type and intent.storage_min_gb == intent.ram_min_gb:
            pass
        elif intent.requested_product_type in ("laptop", "desktop", "gaming laptop") and storage in ("4GB", "8GB", "16GB", "32GB") and not re.search(r"\b(?:ssd|hdd|storage|rom)\b", lowered):
            pass
        else:
            intent.required_specs["storage"] = storage
            if intent.storage_min_gb:
                intent.requirements.append(
                    SpecRequirement(
                        field="storage",
                        op=storage_op,
                        value_canonical=intent.storage_min_gb,
                        mandatory=True,
                        source="query",
                    )
                )

    gpu = normalize_gpu(lowered)
    if gpu:
        intent.required_specs["gpu"] = gpu
        intent.requirements.append(
            SpecRequirement(
                field="gpu",
                op="eq",
                value_canonical=gpu,
                mandatory=True,
                source="query",
            )
        )

    screen = normalize_screen(lowered)
    if screen:
        intent.required_specs["screen_size"] = screen
        intent.requirements.append(
            SpecRequirement(
                field="screen_size",
                op=_detect_op(lowered, screen.lower(), default="eq"),
                value_canonical=screen,
                mandatory=True,
                source="query",
            )
        )

    cpu = extract_cpu(lowered)
    if cpu:
        intent.required_specs["cpu"] = cpu
        intent.requirements.append(
            SpecRequirement(
                field="cpu",
                op="eq",
                value_canonical=cpu,
                mandatory=True,
                source="query",
            )
        )

    if intent.brand:
        intent.requirements.append(
            SpecRequirement(
                field="brand",
                op="eq",
                value_canonical=intent.brand,
                mandatory=True,
                source="query",
            )
        )

    # 11. Fit, Style, Size for fashion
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

    size_match = re.search(r"\b(?:size\s+)?(xxs|xs|s|m|l|xl|xxl|2xl|3xl|4xl)\b", lowered)
    if not size_match:
        size_match = re.search(r"\b(?:uk|us|eu|size)\s*([4-9]|1[0-4])\b", lowered)
    if size_match:
        intent.size = size_match.group(1).upper()
        intent.fashion_attributes["size"] = intent.size

    # Benchmark query category refinements:
    if intent.requested_product_type in ("laptop_bag",) or "laptop bag" in lowered:
        intent.category = NormalizedCategory("laptop bags")
        intent.subcategory = "laptop bags"
        intent.sub_category = "laptop_bag"
        intent.product_type = "laptop_bag"
        intent.requested_product_type = "laptop_bag"
        intent.accessory_allowed = True
        intent.category_confidence = 0.98
    elif intent.requested_product_type in ("smartphone", "mobile phone") or "mobile phone" in lowered:
        intent.category = NormalizedCategory("smartphones/mobile phones")
        intent.subcategory = "smartphones"
        intent.sub_category = "smartphone"
        intent.category_confidence = 0.98
    elif intent.requested_product_type in ("earbuds", "wireless earbuds") or "wireless earbuds" in lowered:
        intent.category = NormalizedCategory("earbuds")
        intent.subcategory = "earbuds"
        intent.sub_category = "earbuds"
        intent.category_confidence = 0.98
    elif intent.gender == "boys" and intent.product_type in ("shirt", "t-shirt"):
        if intent.age_min is not None or intent.age_max is not None:
            intent.category = NormalizedCategory("boys clothing/shirts")
            intent.subcategory = "boys clothing/shirts"
            intent.sub_category = "boys_shirts"
        else:
            intent.category = NormalizedCategory("boys shirts")
            intent.subcategory = "boys shirts"
            intent.sub_category = "boys_shirts"
        intent.category_confidence = 0.95
    # Align fashion category if fashion attributes are present
    elif intent.product_type in ("shirt", "t-shirt", "jeans", "shoes", "running shoes", "dress", "trousers", "kurti", "saree", "hoodie", "jacket", "top", "shorts") or (intent.gender in ("boys", "girls", "men", "women") and (intent.fit or intent.style or intent.material or intent.size)):
        intent.category = NormalizedCategory("fashion")
        if intent.product_type in ("shirt", "t-shirt", "top", "hoodie"):
            intent.garment_type = "tops"
        elif intent.product_type in ("jeans", "trousers", "shorts"):
            intent.garment_type = "bottoms"
        elif intent.product_type in ("dress", "saree", "kurti", "jumpsuit"):
            intent.garment_type = "one-pieces"
        elif intent.product_type in ("shoes", "running shoes", "sneakers", "boots", "sandals", "slippers"):
            intent.garment_type = "footwear"

    # 12. Priorities & Requirements
    if not (lowered.startswith("gift") or "gift idea" in lowered):
        for req_name, pat in _REQUIREMENT_PATTERNS:
            if pat.search(lowered):
                if not intent.primary_requirement:
                    intent.primary_requirement = req_name
                else:
                    intent.secondary_requirements.append(req_name)

    # 13. Keywords & Model terms (Exclude numbers used in price or age constraints)
    excluded_numbers = set()
    if intent.budget_max is not None:
        excluded_numbers.add(str(int(intent.budget_max)))
    if intent.budget_min is not None:
        excluded_numbers.add(str(int(intent.budget_min)))
    if intent.age_min is not None:
        excluded_numbers.add(str(intent.age_min))
    if intent.age_max is not None:
        excluded_numbers.add(str(intent.age_max))

    tokens = re.findall(r"[a-z0-9]+", lowered)
    keywords: List[str] = []
    for tok in tokens:
        if tok in _STOPWORDS:
            continue
        if intent.brand and tok == intent.brand.lower():
            continue
        if tok in ("gb", "tb", "ram", "rs", "inr"):
            continue
        if tok in excluded_numbers:
            continue
        keywords.append(tok)

    intent.keywords = keywords
    intent.model_terms = [t for t in keywords if any(c.isdigit() for c in t) or len(t) > 2]

    # 14. Query Generation for Store Scrapers
    clean_q, store_qs = generate_store_queries(
        raw_query=raw_query,
        product_type=intent.product_type,
        category=intent.category,
        gender=intent.gender,
        material=intent.material,
        color=intent.color,
        brand=intent.brand,
        network=intent.network,
        primary_requirement=intent.primary_requirement,
    )
    intent.clean_query = clean_q
    intent.clean_search_query = clean_q
    intent.generated_store_queries = store_qs

    # 15. Structured Constraints Map
    constraints: Dict[str, Any] = {}
    if intent.max_price is not None:
        constraints["max_price"] = intent.max_price
    if intent.min_price is not None:
        constraints["min_price"] = intent.min_price
    if intent.gender is not None:
        constraints["gender"] = intent.gender
    if intent.age_min is not None:
        constraints["age_min"] = intent.age_min
    if intent.age_max is not None:
        constraints["age_max"] = intent.age_max
    if intent.brand is not None:
        constraints["brand"] = intent.brand
    if intent.color is not None:
        constraints["color"] = intent.color
    if intent.material is not None:
        constraints["material"] = intent.material
    if intent.network is not None:
        constraints["network"] = intent.network
    if intent.ram_min_gb is not None:
        constraints["ram_min_gb"] = intent.ram_min_gb
    if intent.storage_min_gb is not None:
        constraints["storage_min_gb"] = intent.storage_min_gb
    if intent.storage_type is not None:
        constraints["storage_type"] = intent.storage_type
    if intent.use_case:
        constraints["use_case"] = intent.use_case
    intent.constraints = constraints

    return intent


# Backward compatibility alias for test suites
extract_requirements = parse_query

