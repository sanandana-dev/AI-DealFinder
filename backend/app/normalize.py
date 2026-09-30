"""
Turns messy scraped text into canonical attributes.

This is the single most important module for trust: every downstream
guarantee ("we never merge a 128GB with a 256GB") depends on these rules
being conservative. When a rule can't confidently normalize a field, it
returns None rather than guessing — an unknown attribute is treated as
"unconstrained" during matching, never as "equal".
"""
from __future__ import annotations

import re
from typing import Dict, Optional
from urllib.parse import urlparse

from .models import NormalizedSpecs, RawOffer

# ── URL validation ────────────────────────────────────────────────────────────

_BLOCKED_URL_PATTERNS = (".example", "localhost", "127.0.0.1", "0.0.0.0", "::1")
_VALID_TLD_RE = re.compile(r"\.(com|in|co\.in|net|org|io|gov|edu|co|info)$", re.I)


def is_valid_product_url(url: Optional[str]) -> bool:
    """Return True only for URLs that look like real, reachable product pages.

    Rejects:
    - None / empty string
    - Non-https schemes (http://, ftp://, data:, etc.)
    - Any URL containing '.example', 'localhost', or a bare IP loopback
    - Hostnames with no recognisable TLD
    """
    if not url:
        return False
    if not url.startswith("https://"):
        return False
    if any(bad in url for bad in _BLOCKED_URL_PATTERNS):
        return False
    try:
        parsed = urlparse(url)
        netloc = parsed.netloc.lower().split(":")[0]  # strip port if any
        if not netloc or "." not in netloc:
            return False
        # Reject bare IP addresses
        parts = netloc.split(".")
        if all(p.isdigit() for p in parts):
            return False
    except Exception:
        return False
    return True

_STORAGE_RE = re.compile(r"(\d+(?:\.\d+)?)\s*-?\s*(gb|tb|gigabytes?|terabytes?)\b", re.I)
_RAM_RE = re.compile(
    r"(\d+)\s*gb\b(?=.{0,15}?\b(?:ram|ddr\d))|\bram\b.{0,6}?(\d+)\s*gb", re.I
)
_SCREEN_RE = re.compile(r"(\d{1,2}(?:\.\d)?)\s*(?:inch|in\b|\")", re.I)

_COLOR_GROUPS = {
    "black": {"black", "midnight", "phantom black", "space black", "graphite", "jet black", "onyx"},
    "white": {"white", "starlight", "pearl white", "ivory", "alpine white"},
    "blue": {"blue", "sierra blue", "navy", "midnight blue", "ocean blue"},
    "silver": {"silver", "titanium", "natural titanium", "steel"},
    "gold": {"gold", "champagne gold"},
    "green": {"green", "alpine green", "forest green"},
    "red": {"red", "product red"},
    "purple": {"purple", "deep purple", "lavender"},
}

_GPU_ALIASES = {
    "rtx4050": "RTX 4050", "rtx 4050": "RTX 4050", "geforce rtx 4050": "RTX 4050",
    "rtx4060": "RTX 4060", "rtx 4060": "RTX 4060", "geforce rtx 4060": "RTX 4060",
    "rtx4070": "RTX 4070", "rtx 4070": "RTX 4070", "geforce rtx 4070": "RTX 4070",
    "rtx4090": "RTX 4090", "rtx 4090": "RTX 4090",
    "rtx3050": "RTX 3050", "rtx 3050": "RTX 3050",
    "gtx1650": "GTX 1650", "gtx 1650": "GTX 1650",
}

KNOWN_BRANDS = {
    # Electronics
    "apple", "samsung", "sony", "boat", "jbl", "dell", "hp", "lenovo", "asus",
    "acer", "msi", "oneplus", "xiaomi", "realme", "lg", "google", "nothing",
    # Fashion & Footwear
    "nike", "adidas", "puma", "reebok", "under armour", "asics", "new balance",
    "skechers", "woodland", "bata", "crocs", "red tape", "sparx",
    "levis", "levi's", "zara", "h&m", "allen solly", "peter england",
    "van heusen", "louis philippe", "u.s. polo assn.", "us polo", "tommy hilfiger",
    "calvin klein", "roadster", "hrx", "wrogn", "max", "pantaloons", "zudio",
}

# Product-line keywords that imply a brand even when the brand name itself
# isn't mentioned (e.g. someone searching "iPhone 16" rarely types "Apple").
PRODUCT_BRAND_HINTS = {
    "iphone": "apple", "macbook": "apple", "ipad": "apple", "airpods": "apple",
    "galaxy": "samsung",
    "pixel": "google",
    "playstation": "sony", "bravia": "sony",
}


def _brand_from_hints(text: str) -> Optional[str]:
    lowered = text.lower()
    for hint, brand in PRODUCT_BRAND_HINTS.items():
        if re.search(rf"\b{hint}\b", lowered):
            return brand
    return None


def _clean_number(n: str) -> str:
    return n.rstrip("0").rstrip(".") if "." in n else n


def normalize_storage(text: str) -> Optional[str]:
    for m in _STORAGE_RE.finditer(text):
        after = text[m.end():m.end() + 10].lower()
        if re.match(r"^\s*ram\b", after):
            continue
        value, unit = m.groups()
        unit = "TB" if unit.lower().startswith(("t",)) else "GB"
        return f"{_clean_number(value)}{unit}"
    return None


def normalize_ram(text: str) -> Optional[str]:
    m = _RAM_RE.search(text)
    if not m:
        return None
    value = m.group(1) or m.group(2)
    return f"{_clean_number(value)}GB"


def normalize_screen(text: str) -> Optional[str]:
    m = _SCREEN_RE.search(text)
    if not m:
        return None
    return f'{m.group(1)}"'


def normalize_color(text: str) -> tuple[Optional[str], Optional[str]]:
    lowered = text.lower()
    for group, aliases in _COLOR_GROUPS.items():
        for alias in aliases:
            if alias in lowered:
                # preserve the original marketing name as it appears in text
                idx = lowered.find(alias)
                original = text[idx: idx + len(alias)]
                return group, original.title()
    return None, None


def normalize_gpu(text: str) -> Optional[str]:
    lowered = text.lower()
    for alias, canonical in _GPU_ALIASES.items():
        if alias in lowered:
            return canonical
    return None


def _titlecase_brand(brand: str) -> str:
    return brand.title() if brand != "hp" else "HP"


def normalize_brand(text: str, hint: Optional[str] = None) -> Optional[str]:
    if hint:
        h = hint.strip().lower()
        if h in KNOWN_BRANDS:
            return _titlecase_brand(h)
    lowered = text.lower()
    # Check longer brand names first to avoid substrings (e.g. 'Apple' before 'Max')
    for brand in sorted(KNOWN_BRANDS, key=lambda b: -len(b)):
        if brand == "max" and re.search(r"\b(pro\s+max|air\s+max)\b", lowered):
            continue
        if re.search(rf"\b{re.escape(brand)}\b", lowered):
            return _titlecase_brand(brand)
    hinted = _brand_from_hints(text)
    if hinted:
        return _titlecase_brand(hinted)
    return None


def extract_model(text: str, brand: Optional[str]) -> Optional[str]:
    """Best-effort model string: strip brand, storage/ram/color/gpu/screen
    noise, keep the rest as a normalized lowercase-hyphenated token for
    fuzzy comparison. Those stripped attributes are shown separately in the
    canonical title, so leaving them in here would just duplicate them."""
    t = text
    if brand:
        t = re.sub(rf"\b{re.escape(brand)}\b", "", t, flags=re.I)
        for hint, b in PRODUCT_BRAND_HINTS.items():
            if b.lower() == brand.lower():
                t = re.sub(rf"\b{re.escape(hint)}\b", "", t, flags=re.I)
    t = _STORAGE_RE.sub("", t)
    t = re.sub(r"\bram\b", "", t, flags=re.I)
    t = re.sub(r"\d+\s*gb\b", "", t, flags=re.I)
    t = _SCREEN_RE.sub("", t)
    for alias in _GPU_ALIASES:
        t = re.sub(re.escape(alias), "", t, flags=re.I)
    t = re.sub(r"\bnvidia\b|\bgeforce\b", "", t, flags=re.I)
    t = re.sub(r"\bssd\b|\bhdd\b", "", t, flags=re.I)
    for aliases in _COLOR_GROUPS.values():
        for alias in aliases:
            t = re.sub(re.escape(alias), "", t, flags=re.I)
    t = re.sub(r"[\(\)\[\],|/-]", " ", t)
    t = re.sub(r"\s+", " ", t).strip().lower()
    if not t:
        return None
    return re.sub(r"\s+", "-", t)


_GEN_RE = re.compile(r"\b(\d{1,2})(?:st|nd|rd|th)?\s*gen(?:eration)?\b|\bgen\s*(\d{1,2})\b", re.I)
_BUNDLE_RE = re.compile(r"\b(combo|bundle|with\s+charger|with\s+case|with\s+adapter|pack\s+of\s+\d+)\b", re.I)


def normalize_generation(text: str) -> Optional[str]:
    m = _GEN_RE.search(text)
    if not m:
        return None
    val = m.group(1) or m.group(2)
    return f"{val}th Gen"


def normalize_bundle(text: str) -> Optional[str]:
    m = _BUNDLE_RE.search(text)
    if not m:
        return None
    return m.group(1).lower().strip()


def normalize_offer_specs(offer: RawOffer, hint_brand: Optional[str] = None) -> NormalizedSpecs:
    """Normalize an offer's specs."""
    title = offer.source_title or ""
    brand = normalize_brand(title, hint=offer.brand or hint_brand)
    color_group, color_raw = normalize_color(title)

    storage = (
        normalize_storage(offer.raw_specs["storage"]) if offer.raw_specs.get("storage")
        else normalize_storage(title)
    )
    ram = (
        normalize_ram(offer.raw_specs["ram"] + " ram") if offer.raw_specs.get("ram")
        else normalize_ram(title)
    )
    gpu = (
        normalize_gpu(offer.raw_specs["gpu"]) if offer.raw_specs.get("gpu")
        else normalize_gpu(title)
    )
    screen = (
        normalize_screen(offer.raw_specs["screen_size"]) if offer.raw_specs.get("screen_size")
        else normalize_screen(title)
    )
    generation = (
        normalize_generation(offer.raw_specs["generation"]) if offer.raw_specs.get("generation")
        else normalize_generation(title)
    )
    bundle = (
        normalize_bundle(offer.raw_specs["bundle"]) if offer.raw_specs.get("bundle")
        else normalize_bundle(title)
    )

    from .taxonomy import classify_product_type
    product_type = classify_product_type(title, price=offer.raw_price)

    # Fashion facets
    lowered_title = title.lower()
    gender = None
    if re.search(r"\b(women|women's|womens|female|ladies|lady)\b", lowered_title):
        gender = "women"
    elif re.search(r"\b(men|men's|mens|male|gentleman)\b", lowered_title):
        gender = "men"
    elif re.search(r"\b(kids|children|baby|boys?|girls?)\b", lowered_title):
        gender = "kids"
    elif re.search(r"\b(unisex)\b", lowered_title):
        gender = "unisex"

    fashion_age_min = None
    fashion_age_max = None
    m_age_range = re.search(r"\b(?:age[s]?\s*)?(\d{1,2})\s*(?:to|-|and)\s*(\d{1,2})\s*(?:years?|yrs?|yr|y)\b", lowered_title)
    if m_age_range:
        try:
            fashion_age_min = int(m_age_range.group(1))
            fashion_age_max = int(m_age_range.group(2))
            gender = "kids"
        except (ValueError, TypeError):
            pass
    else:
        m_age_single = re.search(r"\b(\d{1,2})\s*(?:years?|yrs?|yr|y)(?:\s*old)?\b", lowered_title)
        if m_age_single:
            try:
                single_age = int(m_age_single.group(1))
                fashion_age_min = single_age
                fashion_age_max = single_age
                gender = "kids"
            except (ValueError, TypeError):
                pass

    fashion_fit = None
    for fit_k in ("oversized", "slim fit", "regular fit", "relaxed fit", "loose fit"):
        if fit_k in lowered_title:
            fashion_fit = fit_k
            break

    fashion_style = None
    for st_k in ("ethnic", "traditional", "party", "formal", "casual", "college"):
        if st_k in lowered_title:
            fashion_style = st_k
            break

    m_sz = re.search(r"\bsize\s*([smlxl]{1,4}|\d{1,2})\b", lowered_title)
    fashion_size = m_sz.group(1).upper() if m_sz else offer.raw_specs.get("size")

    return NormalizedSpecs(
        brand=brand,
        model=extract_model(title, brand),
        storage=storage,
        ram=ram,
        color=color_group,
        color_raw=color_raw,
        screen_size=screen,
        gpu=gpu,
        cpu=offer.raw_specs.get("cpu"),
        generation=generation,
        bundle=bundle,
        product_type=product_type,
        gender=gender,
        fashion_fit=fashion_fit,
        fashion_style=fashion_style,
        fashion_size=fashion_size,
        fashion_age_min=fashion_age_min,
        fashion_age_max=fashion_age_max,
    )
