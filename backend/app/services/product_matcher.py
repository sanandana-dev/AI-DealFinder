"""
services/product_matcher.py
Deterministic variant extractor and cross-marketplace product matcher.

Ensures strict separation of product variants (preventing 128GB vs 256GB from merging)
and calculates variant fingerprints and title token cosine similarity.
"""
from __future__ import annotations

import hashlib
import math
import re
from collections import Counter
from typing import Any, Dict, Optional, Set, Tuple

# Pre-compiled regex patterns for deterministic attribute extraction
RE_RAM = re.compile(
    r'\b(\d{1,3})\s*(?:gb|mb)\s*(?:lpddr\d*|ddr\d*)?\s*(?:ram|memory)\b|\b(?:ram|memory)\s*[:=-]?\s*(\d{1,3})\s*(?:gb|mb)\b',
    re.IGNORECASE,
)
RE_STORAGE = re.compile(
    r'\b(\d{1,4})\s*(?:gb|tb)\s*(?:ssd|hdd|emmc|ufs|nvme|rom|storage|internal\s*storage)\b|\b(?:storage|ssd|rom|internal\s*memory)\s*[:=-]?\s*(\d{1,4})\s*(?:gb|tb)\b|\b(\d{2,4})\s*(?:gb|tb)\b',
    re.IGNORECASE,
)
RE_SCREEN_SIZE = re.compile(
    r'\b(\d{1,2}(?:\.\d{1,2})?)\s*(?:inch|inches|\"|\'|-inch)\b',
    re.IGNORECASE,
)
RE_COLOR = re.compile(
    r'\b(black|white|blue|midnight|starlight|space\s*gray|space\s*black|titanium|natural\s*titanium|desert\s*titanium|silver|gold|rose\s*gold|red|green|purple|pink|yellow|orange|graphite|graphite\s*black|phantom\s*black|cream|lavender|mint|olive|navy|maroon|grey|gray)\b',
    re.IGNORECASE,
)
RE_FASHION_SIZE = re.compile(
    r'\b(?:size\s*[:=-]?\s*|size\s+)?(xxs|xs|s|m|l|xl|xxl|2xl|3xl|4xl|5xl)\b|\b(?:size|uk|us|ind|eu)\s*[:=-]?\s*(\d{1,2}(?:\.\d)?)\b',
    re.IGNORECASE,
)

COMMON_BRANDS = [
    "apple", "samsung", "asus", "lenovo", "hp", "dell", "acer", "oneplus",
    "xiaomi", "redmi", "realme", "motorola", "vivo", "oppo", "sony", "boat",
    "noise", "boult", "jbl", "zebronics", "portronics", "logitech", "corsair",
    "razer", "lg", "tcl", "hisense", "panasonic", "philips", "whirlpool",
    "godrej", "haier", "voltas", "nike", "adidas", "puma", "reebok", "levis",
    "under armour", "zara", "h&m", "bata", "woodland", "campus", "wildcraft"
]

STOP_WORDS: Set[str] = {
    "with", "for", "and", "the", "in", "of", "a", "an", "to", "by", "from",
    "new", "original", "latest", "free", "best", "deal", "offer", "edition",
    "pack", "set", "combo", "inch", "inches", "cm", "mm", "kg", "g", "gm",
    "delivery", "warranty", "india", "online", "buy", "price", "sale"
}


def normalize_text(text: Optional[str]) -> str:
    """Normalize text: lowercase, remove special characters, collapse whitespace."""
    if not text:
        return ""
    text = text.lower()
    text = re.sub(r'[\(\)\[\]\{\},:;\-_/\\|*~`"\']', ' ', text)
    text = re.sub(r'\s+', ' ', text)
    return text.strip()


def extract_variant_attributes(title: str, specs: Optional[Dict[str, Any]] = None) -> Dict[str, str]:
    """Extract strict discriminators (brand, model, ram, storage, color, size, screen_size)."""
    attrs: Dict[str, str] = {
        "brand": "",
        "model": "",
        "ram": "",
        "storage": "",
        "color": "",
        "size": "",
        "screen_size": "",
    }
    specs = specs or {}
    norm_title = f" {title} "

    # 1. Brand extraction
    for spec_key in ("brand", "Brand", "manufacturer"):
        if spec_key in specs and specs[spec_key]:
            attrs["brand"] = normalize_text(str(specs[spec_key]))
            break
    if not attrs["brand"]:
        title_lower = title.lower()
        for b in COMMON_BRANDS:
            if re.search(rf'\b{re.escape(b)}\b', title_lower):
                attrs["brand"] = b
                break

    # 2. RAM extraction
    for spec_key in ("ram", "RAM", "memory", "ram_memory"):
        if spec_key in specs and specs[spec_key]:
            m = re.search(r'(\d+)\s*(?:gb|mb)', str(specs[spec_key]), re.IGNORECASE)
            if m:
                attrs["ram"] = f"{m.group(1)}gb".lower()
                break
    if not attrs["ram"]:
        m_ram = RE_RAM.search(norm_title)
        if m_ram:
            val = m_ram.group(1) or m_ram.group(2)
            if val:
                attrs["ram"] = f"{val}gb".lower()

    # 3. Storage extraction
    for spec_key in ("storage", "Storage", "internal_storage", "rom", "ssd", "hdd"):
        if spec_key in specs and specs[spec_key]:
            m = re.search(r'(\d+)\s*(?:gb|tb)', str(specs[spec_key]), re.IGNORECASE)
            if m:
                unit = "tb" if "tb" in str(specs[spec_key]).lower() else "gb"
                attrs["storage"] = f"{m.group(1)}{unit}".lower()
                break
    if not attrs["storage"]:
        for match in RE_STORAGE.finditer(norm_title):
            val = match.group(1) or match.group(2) or match.group(3)
            matched_str = match.group(0).lower()
            unit = "tb" if "tb" in matched_str else "gb"
            candidate = f"{val}{unit}".lower()
            # Prevent using RAM value as storage if identical
            if candidate != attrs["ram"]:
                attrs["storage"] = candidate
                break

    # 4. Color extraction
    for spec_key in ("color", "Color", "colour"):
        if spec_key in specs and specs[spec_key]:
            attrs["color"] = normalize_text(str(specs[spec_key]))
            break
    if not attrs["color"]:
        m_color = RE_COLOR.search(norm_title)
        if m_color:
            attrs["color"] = normalize_text(m_color.group(1))

    # 5. Size (clothing / shoes)
    for spec_key in ("size", "Size"):
        if spec_key in specs and specs[spec_key]:
            attrs["size"] = normalize_text(str(specs[spec_key]))
            break
    if not attrs["size"]:
        m_size = RE_FASHION_SIZE.search(norm_title)
        if m_size:
            attrs["size"] = normalize_text(m_size.group(1) or m_size.group(2))

    # 6. Screen Size
    for spec_key in ("screen_size", "display_size", "Screen Size"):
        if spec_key in specs and specs[spec_key]:
            m = RE_SCREEN_SIZE.search(str(specs[spec_key]))
            if m:
                attrs["screen_size"] = f"{m.group(1)}inch"
                break
    if not attrs["screen_size"]:
        m_screen = RE_SCREEN_SIZE.search(norm_title)
        if m_screen:
            attrs["screen_size"] = f"{m_screen.group(1)}inch"

    # 7. Model code heuristic
    model_match = re.search(
        r'\b(?:iphone\s*\d+(?:\s*(?:pro\s*max|pro|plus|mini))?|galaxy\s*[a-z0-9]+|vivobook\s*[a-z0-9x]+|ideapad\s*[a-z0-9]+|macbook\s*(?:air|pro)\b[^\(\)]*|pixel\s*\d+[a-z]?)\b',
        title,
        re.IGNORECASE,
    )
    if model_match:
        attrs["model"] = normalize_text(model_match.group(0))

    return attrs


def compute_variant_fingerprint(
    brand: str,
    model: str,
    ram: str = "",
    storage: str = "",
    color: str = "",
    size: str = "",
    screen_size: str = "",
) -> str:
    """Generate canonical SHA-256 fingerprint for a variant."""
    norm_brand = (brand or "").strip().lower()
    norm_model = (model or "").strip().lower()
    norm_ram = (ram or "").strip().lower()
    norm_storage = (storage or "").strip().lower()
    norm_color = (color or "").strip().lower()
    norm_size = (size or "").strip().lower()
    norm_screen = (screen_size or "").strip().lower()

    canonical_repr = f"{norm_brand}|{norm_model}|{norm_ram}|{norm_storage}|{norm_color}|{norm_size}|{norm_screen}"
    return hashlib.sha256(canonical_repr.encode("utf-8")).hexdigest()


def compute_variant_fingerprint_from_title(title: str, specs: Optional[Dict[str, Any]] = None) -> Tuple[str, Dict[str, str]]:
    """Convenience helper extracting attributes from title and generating fingerprint."""
    attrs = extract_variant_attributes(title, specs)
    fp = compute_variant_fingerprint(
        brand=attrs["brand"],
        model=attrs["model"],
        ram=attrs["ram"],
        storage=attrs["storage"],
        color=attrs["color"],
        size=attrs["size"],
        screen_size=attrs["screen_size"],
    )
    return fp, attrs


def tokenize(text: str) -> Counter:
    """Tokenize text into filtered word frequency counter with unit normalization."""
    # Normalize units: e.g. "128 gb" -> "128gb"
    text = re.sub(r'(\d+)\s*(gb|mb|tb|inch|in|cm)\b', r'\1\2', text.lower())
    words = re.findall(r'[a-z0-9]+', text)
    filtered = [w for w in words if w not in STOP_WORDS and len(w) > 1]
    return Counter(filtered)


def token_cosine_similarity(title1: str, title2: str) -> float:
    """Calculate cosine similarity between word frequencies of two titles."""
    vec1 = tokenize(title1)
    vec2 = tokenize(title2)
    if not vec1 or not vec2:
        return 0.0

    intersection = set(vec1.keys()) & set(vec2.keys())
    numerator = sum(vec1[k] * vec2[k] for k in intersection)

    sum1 = sum(v * v for v in vec1.values())
    sum2 = sum(v * v for v in vec2.values())
    denominator = math.sqrt(sum1) * math.sqrt(sum2)

    if denominator == 0:
        return 0.0
    return float(numerator / denominator)


def is_product_match(
    title1: str,
    title2: str,
    gtin1: Optional[str] = None,
    gtin2: Optional[str] = None,
    specs1: Optional[Dict[str, Any]] = None,
    specs2: Optional[Dict[str, Any]] = None,
    similarity_threshold: float = 0.88,
) -> Tuple[bool, str, float]:
    """
    Determine if two product listings represent the exact same variant across stores.
    
    Returns:
        (is_match: bool, reason: str, match_score: float)
    """
    # 1. Exact Identifier Match (Tier 1)
    if gtin1 and gtin2 and len(gtin1.strip()) >= 8 and len(gtin2.strip()) >= 8:
        if gtin1.strip() == gtin2.strip():
            return True, "GTIN_EAN_EXACT_MATCH", 1.0

    # 2. Strict Variant Attribute Inspection (Tier 2)
    attrs1 = extract_variant_attributes(title1, specs1)
    attrs2 = extract_variant_attributes(title2, specs2)

    # Variant conflicts that strictly prevent merging:
    if attrs1["storage"] and attrs2["storage"] and attrs1["storage"] != attrs2["storage"]:
        return False, f"STORAGE_MISMATCH: {attrs1['storage']} != {attrs2['storage']}", 0.0

    if attrs1["ram"] and attrs2["ram"] and attrs1["ram"] != attrs2["ram"]:
        return False, f"RAM_MISMATCH: {attrs1['ram']} != {attrs2['ram']}", 0.0

    if attrs1["color"] and attrs2["color"] and attrs1["color"] != attrs2["color"]:
        return False, f"COLOR_MISMATCH: {attrs1['color']} != {attrs2['color']}", 0.0

    if attrs1["size"] and attrs2["size"] and attrs1["size"] != attrs2["size"]:
        return False, f"SIZE_MISMATCH: {attrs1['size']} != {attrs2['size']}", 0.0

    if attrs1["brand"] and attrs2["brand"] and attrs1["brand"] != attrs2["brand"]:
        return False, f"BRAND_MISMATCH: {attrs1['brand']} != {attrs2['brand']}", 0.0

    # 3. Title token cosine similarity
    similarity = token_cosine_similarity(title1, title2)
    fp1 = compute_variant_fingerprint(
        attrs1["brand"], attrs1["model"], attrs1["ram"], attrs1["storage"], attrs1["color"], attrs1["size"], attrs1["screen_size"]
    )
    fp2 = compute_variant_fingerprint(
        attrs2["brand"], attrs2["model"], attrs2["ram"], attrs2["storage"], attrs2["color"], attrs2["size"], attrs2["screen_size"]
    )

    if fp1 == fp2 and (attrs1["brand"] or attrs1["model"]) and similarity >= 0.75:
        return True, "VARIANT_FINGERPRINT_MATCH", max(similarity, 0.95)

    if similarity >= similarity_threshold:
        return True, "FINGERPRINT_AND_TITLE_COSINE_SIMILARITY", similarity

    return False, f"INSUFFICIENT_SIMILARITY: {similarity:.2f} < {similarity_threshold}", similarity
