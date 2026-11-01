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
    r"(\d+)\s*gb\b(?=.{0,5}?\b(?:ram|ddr\d))|\bram\b.{0,6}?(\d+)\s*gb", re.I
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

_INTEGRATED_GPU_PATTERNS = [
    r"\bbuilt.in\s+graphics\b",
    r"\bintegrated\s+graphics\b",
    r"\bintel\s+(?:uhd|iris|xe|graphics)\b",
    r"\bamd\s+radeon\s+(?:610m|680m|660m|740m|780m)\b",
    r"\buhd\s+graphics\b",
    r"\bintel\s+graphics\b",
]

KNOWN_BRANDS = {
    # Electronics & Gadgets
    "apple", "samsung", "sony", "boat", "jbl", "dell", "hp", "lenovo", "asus",
    "acer", "msi", "oneplus", "xiaomi", "realme", "lg", "google", "nothing",
    "motorola", "vivo", "oppo", "poco", "philips", "noise", "canon", "nikon",
    "logitech", "panasonic", "whirlpool", "bosch", "tcl", "nintendo", "xbox",
    "gopro", "kindle", "portronics", "zebronics", "redragon", "corsair", "razer",
    "keychron", "hyperx", "boult", "mivi", "ambrane", "ptron",
    # Appliances & Kitchen
    "prestige", "pigeon", "bajaj", "havells", "crompton", "morphy richards", "kent",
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
    "xbox": "microsoft",
    "kindle": "amazon",
}


def _brand_from_hints(text: str) -> Optional[str]:
    lowered = text.lower()
    for hint, brand in PRODUCT_BRAND_HINTS.items():
        if re.search(rf"\b{hint}\b", lowered):
            return brand
    return None


def _clean_number(n: str) -> str:
    return n.rstrip("0").rstrip(".") if "." in n else n


def extract_cpu(text: str) -> Optional[str]:
    """Extract CPU from text (Intel Core i3/i5/i7/i9, AMD Ryzen 3/5/7/9, Apple M-series, Snapdragon)."""
    if not text:
        return None
    lowered = text.lower()

    # Intel Core with model suffix: e.g. "Core i7-13620H", "i5-12450H", "Intel Core i7 13700H"
    m_intel = re.search(r"\b(?:intel\s+)?(core\s+i[3579](?:-|\s+)\d{4,5}[a-z0-9]*)\b", text, re.I)
    if m_intel:
        raw = m_intel.group(1)
        return re.sub(r"\s+", " ", re.sub(r"core\s+i([3579])[\s-]+", r"Core i\1-", raw, flags=re.I))
    m_intel_bare = re.search(r"\b(?:intel\s+)?(i[3579]-\d{4,5}[a-z0-9]*)\b", text, re.I)
    if m_intel_bare:
        raw = m_intel_bare.group(1)
        return f"Core {raw.capitalize()}"
    m_intel_gen = re.search(r"\b(?:intel\s+)?(core\s+i[3579])\b", text, re.I)
    if m_intel_gen:
        return re.sub(r"\s+", " ", m_intel_gen.group(1)).title()
    m_intel_series = re.search(r"\b(?:intel\s+)?(?:core\s+)?i([3579])\b", text, re.I)
    if m_intel_series:
        return f"Core i{m_intel_series.group(1)}"

    # AMD Ryzen: e.g. "Ryzen 5 7535HS", "AMD Ryzen 7 7840HS", "Ryzen 5-5600H"
    m_amd = re.search(r"\b(?:amd\s+)?(ryzen\s+[3579](?:-|\s+)\d{4,5}[a-z0-9]*)\b", text, re.I)
    if m_amd:
        raw = m_amd.group(1)
        parts = re.split(r"[\s-]+", raw)
        if len(parts) >= 3:
            return f"Ryzen {parts[1]} {parts[2].upper()}"
        return raw.title()
    m_amd_gen = re.search(r"\b(?:amd\s+)?(ryzen\s+[3579])\b", text, re.I)
    if m_amd_gen:
        return re.sub(r"\s+", " ", m_amd_gen.group(1)).title()

    # Apple M-series: e.g. "M1", "M2 Pro", "M3 Max", "M4"
    m_apple = re.search(r"\b(m[1234](?:\s+(?:pro|max|ultra))?)\b", text, re.I)
    if m_apple:
        return m_apple.group(1).upper()

    # Snapdragon
    m_snap = re.search(r"\b(snapdragon\s+(?:8\s+gen\s+\d+|[4678]\s+(?:gen\s+\d+|plus)?|\d{3,4}))\b", text, re.I)
    if m_snap:
        return re.sub(r"\s+", " ", m_snap.group(1)).title()

    return None


def _strip_ram_tokens(text: str) -> str:
    """Remove RAM-tagged tokens so storage extraction is not confused by RAM capacities."""
    t = str(text or "")
    # Remove "16GB RAM", "16 GB DDR5", "16 GB LPDDR4X", "16 GB Memory"
    t = re.sub(
        r"\b(\d+)\s*(?:-|/)?\s*(?:gb|gigabytes?)\s*(?:ram|ddr\d*|lpddr\d*|memory)\b",
        " ",
        t,
        flags=re.I,
    )
    # Remove "RAM 16GB", "Memory: 16 GB"
    t = re.sub(
        r"\b(?:ram|memory)\s*(?:of\s*|:\s*)?(\d+)\s*(?:-|/)?\s*(?:gb|gigabytes?)\b",
        " ",
        t,
        flags=re.I,
    )
    # Phone combo "8GB + 128GB" -> keep only storage part " 128GB"
    t = re.sub(
        r"\b(\d{1,2})\s*gb\s*(?:\+|/|,|\s*\+\s*|\s*/\s*)\s*(\d{2,4}\s*gb)\b",
        r" \2",
        t,
        flags=re.I,
    )
    # Two adjacent numbers without labels where first is RAM e.g. "8GB 128GB", "16GB 512GB"
    t = re.sub(
        r"\b(2|3|4|6|8|12|16|24|32)\s*gb\s+(?=(\d{2,4}\s*(?:gb|tb)))",
        " ",
        t,
        flags=re.I,
    )
    return t


def _strip_storage_tokens(text: str) -> str:
    """Remove storage-tagged tokens so RAM extraction is not confused by storage capacities."""
    t = str(text or "")
    # Remove any TB token
    t = re.sub(r"\b(\d+(?:\.\d+)?)\s*(?:-|/)?\s*(?:tb|terabytes?)\b", " ", t, flags=re.I)
    # Remove "512GB SSD", "128GB ROM", "256 GB NVMe", etc.
    t = re.sub(
        r"\b(\d+(?:\.\d+)?)\s*(?:-|/)?\s*(?:gb|gigabytes?)\s*(?:ssd|hdd|nvme|emmc|ufs|rom|storage|internal)\b",
        " ",
        t,
        flags=re.I,
    )
    # Remove "SSD 512GB", "ROM: 128GB"
    t = re.sub(
        r"\b(?:ssd|hdd|nvme|emmc|rom|storage|internal)\s*(?:of\s*|:\s*)?(\d+(?:\.\d+)?)\s*(?:-|/)?\s*(?:gb|tb)\b",
        " ",
        t,
        flags=re.I,
    )
    # Phone combo "8GB + 128GB" -> keep only RAM part "8GB"
    t = re.sub(
        r"\b(\d{1,2}\s*gb)\s*(?:\+|/|,|\s*\+\s*|\s*/\s*)\s*\d{2,4}\s*gb\b",
        r"\1",
        t,
        flags=re.I,
    )
    return t


def extract_specs_with_provenance(
    text: str,
    raw_specs: Optional[Dict[str, str]] = None,
) -> Tuple[Optional[str], Optional[str], Dict[str, str]]:
    """
    Label-aware extraction of RAM and storage with provenance tracking (S2.2).
    Returns (ram, storage, spec_sources).
    Sources: 'structured' | 'raw_specs' | 'title_labeled' | 'title_inferred'.
    Populates storage_type, secondary_storage, secondary_storage_type inside spec_sources.
    """
    raw_specs = raw_specs or {}
    spec_sources: Dict[str, str] = {}
    ram: Optional[str] = None
    storage: Optional[str] = None
    storage_type: Optional[str] = None
    secondary_storage: Optional[str] = None
    secondary_storage_type: Optional[str] = None

    # 1. From raw_specs if present
    if raw_specs.get("ram"):
        m_r = re.search(r"(\d+)\s*gb", str(raw_specs["ram"]).lower())
        if m_r:
            ram = f"{m_r.group(1)}GB"
            spec_sources["ram"] = "raw_specs"
    if raw_specs.get("storage"):
        m_s = re.search(r"(\d+(?:\.\d+)?)\s*(tb|gb)", str(raw_specs["storage"]).lower())
        if m_s:
            v_num = _clean_number(m_s.group(1))
            storage = f"{v_num}{m_s.group(2).upper()}"
            spec_sources["storage"] = "raw_specs"
            raw_stor_str = str(raw_specs["storage"]).lower()
            if "ssd" in raw_stor_str or "nvme" in raw_stor_str:
                storage_type = "SSD"
            elif "hdd" in raw_stor_str:
                storage_type = "HDD"
            elif "emmc" in raw_stor_str:
                storage_type = "eMMC"

    lowered = (text or "").lower()

    # Detect multi-storage in title e.g. "256GB SSD + 1TB HDD" or "1TB HDD + 256GB SSD"
    # Must have explicit dual storage keywords or TB + SSD/HDD, avoiding phone RAM+Storage combos
    has_dual_storage_hint = bool(
        (re.search(r"\b(?:ssd|nvme)\b", lowered) and re.search(r"\b(?:hdd|hard\s*disk)\b", lowered))
        or (re.search(r"\b\d+(?:\.\d+)?\s*tb\b", lowered) and re.search(r"\b\d+\s*gb\s*(?:ssd|hdd|nvme)\b", lowered))
        or re.search(r"\b\d+\s*(?:gb|tb)\s*(?:ssd|hdd|nvme)\s*(?:\+|/|,|and)\s*\d+\s*(?:gb|tb)\s*(?:ssd|hdd|nvme)\b", lowered)
    )
    multi_stor_m = (
        re.findall(
            r"(\d+(?:\.\d+)?)\s*(tb|gb)\s*(ssd|nvme|hdd|emmc|ufs|rom|hard\s*disk)?\b",
            lowered,
        )
        if has_dual_storage_hint
        else []
    )
    if len(multi_stor_m) >= 2:
        # Check if one is SSD and one is HDD or if both are distinct storage specs
        stor_candidates = []
        for v_str, u_str, st_str in multi_stor_m:
            v_clean = _clean_number(v_str)
            u_clean = u_str.upper()
            st_clean = None
            if st_str:
                if st_str in ("ssd", "nvme"):
                    st_clean = "SSD"
                elif st_str in ("hdd", "hard disk"):
                    st_clean = "HDD"
                elif st_str == "emmc":
                    st_clean = "eMMC"
                elif st_str == "ufs":
                    st_clean = "UFS"
                elif st_str == "rom":
                    st_clean = "ROM"
            stor_candidates.append((f"{v_clean}{u_clean}", st_clean))

        # Filter out RAM candidates if labeled as RAM in original text
        valid_candidates = []
        for sc, stype in stor_candidates:
            # Check if this candidate is explicitly labeled as RAM
            is_ram_candidate = bool(re.search(rf"\b{re.escape(sc.lower())}\s*(?:ram|ddr|memory)\b", lowered))
            if not is_ram_candidate:
                valid_candidates.append((sc, stype))

        if len(valid_candidates) >= 2:
            # Prefer SSD as primary
            ssd_idx = next((i for i, c in enumerate(valid_candidates) if c[1] == "SSD"), None)
            if ssd_idx is not None and ssd_idx > 0:
                pri = valid_candidates[ssd_idx]
                sec = valid_candidates[0]
            else:
                pri = valid_candidates[0]
                sec = valid_candidates[1]

            if not storage:
                storage = pri[0]
                storage_type = pri[1]
                spec_sources["storage"] = "title_labeled"
            secondary_storage = sec[0]
            secondary_storage_type = sec[1]
            spec_sources["secondary_storage"] = "title_labeled"

    # 2. Phone patterns: "A GB + B GB", "A/B GB", "A+B GB", "A GB / B GB", "(A GB, B GB)"
    m_phone = re.search(
        r"\b(\d{1,2})\s*gb\s*(?:\+|/|,|\s*\+\s*|\s*/\s*)\s*(\d{2,4})\s*gb\b",
        lowered,
    )
    if not m_phone:
        m_phone = re.search(r"\b(\d{1,2})\s*/\s*(\d{2,4})\s*gb\b", lowered)

    if m_phone:
        a_val = int(m_phone.group(1))
        b_val = int(m_phone.group(2))
        if a_val in (2, 3, 4, 6, 8, 12, 16, 24) and b_val >= 32:
            if not ram:
                ram = f"{a_val}GB"
                spec_sources["ram"] = "title_labeled"
            if not storage:
                storage = f"{b_val}GB"
                spec_sources["storage"] = "title_labeled"

    # 3. Label-aware RAM in title (adjacent to ram|ddr|lpddr|memory)
    if not ram:
        m_ram = re.search(
            r"(\d+)\s*gb\s*(?:ram|ddr\d*|lpddr\d*|memory)\b|\b(?:ram|memory)\s*(?:of\s*|:\s*)?(\d+)\s*gb\b|\bram\s+(\d+)\s*gb\b",
            lowered,
        )
        if m_ram:
            val = m_ram.group(1) or m_ram.group(2) or m_ram.group(3)
            try:
                v_int = int(val)
                if v_int <= 128:
                    ram = f"{v_int}GB"
                    spec_sources["ram"] = "title_labeled"
            except (ValueError, TypeError):
                pass

    # 4. Label-aware Storage in title (use _strip_ram_tokens so 16GB RAM doesn't match)
    if not storage:
        stripped_for_storage = _strip_ram_tokens(lowered)
        # Check TB first (any TB value is storage)
        m_tb = re.search(r"\b(\d+(?:\.\d+)?)\s*tb\b", stripped_for_storage)
        if m_tb:
            v_tb = _clean_number(m_tb.group(1))
            storage = f"{v_tb}TB"
            spec_sources["storage"] = "title_labeled"
            if re.search(r"\b(?:ssd|nvme)\b", stripped_for_storage):
                storage_type = "SSD"
            elif re.search(r"\bhdd\b", stripped_for_storage):
                storage_type = "HDD"
        else:
            m_ssd = re.search(
                r"(\d+)\s*gb\s*(ssd|hdd|nvme|emmc|ufs|rom|storage|internal)\b|\b(ssd|hdd|nvme|emmc|storage|rom)\s*(?:of\s*|:\s*)?(\d+)\s*(?:gb)?\b",
                stripped_for_storage,
            )
            if m_ssd:
                val = m_ssd.group(1) or m_ssd.group(4)
                st_kw = (m_ssd.group(2) or m_ssd.group(3) or "").lower()
                storage = f"{val}GB"
                spec_sources["storage"] = "title_labeled"
                if st_kw in ("ssd", "nvme"):
                    storage_type = "SSD"
                elif st_kw == "hdd":
                    storage_type = "HDD"
                elif st_kw in ("emmc", "rom"):
                    storage_type = st_kw.upper()

    # 5. After RAM is claimed, check leftover GB tokens: only storage if labelled or >= 64GB
    if ram and not storage:
        ram_num = int(re.sub(r"[^\d]", "", ram))
        for m in re.finditer(r"\b(\d+)\s*gb\b", lowered):
            val = int(m.group(1))
            if val == ram_num:
                continue
            if val >= 64:
                storage = f"{val}GB"
                after = lowered[m.end():m.end() + 15]
                has_label = bool(re.search(r"^\s*(?:ssd|hdd|nvme|emmc|ufs|rom|storage|internal)\b", after))
                spec_sources["storage"] = "title_labeled" if has_label else "title_labeled"
                if re.search(r"\b(?:ssd|nvme)\b", after):
                    storage_type = "SSD"
                break

    # 6. Ambiguous pattern with NO labels at all: e.g. "8GB 128GB"
    if not ram and not storage:
        gb_tokens = [int(m.group(1)) for m in re.finditer(r"\b(\d+)\s*gb\b", lowered)]
        if len(gb_tokens) == 2:
            v1, v2 = gb_tokens[0], gb_tokens[1]
            if v1 in (2, 3, 4, 6, 8, 12, 16, 24) and v2 >= 32:
                ram = f"{v1}GB"
                storage = f"{v2}GB"
                spec_sources["ram"] = "title_inferred"
                spec_sources["storage"] = "title_inferred"
            elif v2 in (2, 3, 4, 6, 8, 12, 16, 24) and v1 >= 32:
                ram = f"{v2}GB"
                storage = f"{v1}GB"
                spec_sources["ram"] = "title_inferred"
                spec_sources["storage"] = "title_inferred"
        elif len(gb_tokens) == 1:
            val = gb_tokens[0]
            # Single unlabeled number like "16GB" alone yields storage None, RAM can be inferred
            if val in (2, 3, 4, 6, 8, 12, 16, 24, 32):
                ram = f"{val}GB"
                spec_sources["ram"] = "title_inferred"
            elif val >= 128:
                storage = f"{val}GB"
                spec_sources["storage"] = "title_labeled"
            elif val == 64:
                if any(w in lowered for w in ("phone", "iphone", "galaxy", "pixel", "redmi", "realme", "oneplus", "oppo", "vivo", "mobile", "smartphone")):
                    storage = "64GB"
                    spec_sources["storage"] = "title_labeled"
                else:
                    ram = "64GB"
                    spec_sources["ram"] = "title_inferred"

    if storage and not storage_type:
        if re.search(r"\b(?:ssd|nvme)\b", lowered):
            storage_type = "SSD"
        elif re.search(r"\bhdd\b", lowered):
            storage_type = "HDD"
        elif re.search(r"\bemmc\b", lowered):
            storage_type = "eMMC"

    if storage_type:
        spec_sources["storage_type_val"] = storage_type
        spec_sources["storage_type"] = "title_labeled"
    if secondary_storage:
        spec_sources["secondary_storage"] = secondary_storage
    if secondary_storage_type:
        spec_sources["secondary_storage_type"] = secondary_storage_type

    return ram, storage, spec_sources


def normalize_storage(text: str) -> Optional[str]:
    raw_str = str(text or "")
    # Strip RAM tokens first to avoid matching RAM capacity
    stripped = _strip_ram_tokens(raw_str)
    lowered = stripped.lower()

    # 1. Look for explicit SSD/NVMe/ROM/Storage/HDD labeled tokens: prefer SSD/NVMe
    ssd_matches = list(re.finditer(
        r"(\d+(?:\.\d+)?)\s*(?:-|/)?\s*(tb|gb)\s*(?:ssd|nvme|pcie|m\.2)\b|\b(?:ssd|nvme|pcie|m\.2)\s*(?:of\s*|:\s*)?(\d+(?:\.\d+)?)\s*(?:-|/)?\s*(tb|gb)\b",
        lowered,
    ))
    if ssd_matches:
        m = ssd_matches[0]
        v_num = _clean_number(m.group(1) or m.group(3))
        u = (m.group(2) or m.group(4)).lower()
        unit = "TB" if u.startswith("t") else "GB"
        return f"{v_num}{unit}"

    other_matches = list(re.finditer(
        r"(\d+(?:\.\d+)?)\s*(?:-|/)?\s*(tb|gb)\s*(?:hdd|emmc|ufs|rom|storage|internal|hard\s*drive|hard\s*disk)\b|\b(?:hdd|emmc|ufs|rom|storage|internal|hard\s*drive|hard\s*disk)\s*(?:of\s*|:\s*)?(\d+(?:\.\d+)?)\s*(?:-|/)?\s*(tb|gb)\b",
        lowered,
    ))
    if other_matches:
        m = other_matches[0]
        v_num = _clean_number(m.group(1) or m.group(3))
        u = (m.group(2) or m.group(4)).lower()
        unit = "TB" if u.startswith("t") else "GB"
        return f"{v_num}{unit}"

    # 2. Check for TB tokens
    m_tb = re.search(r"\b(\d+(?:\.\d+)?)\s*(?:-|/)?\s*(tb|terabytes?)\b", lowered)
    if m_tb:
        v_num = _clean_number(m_tb.group(1))
        return f"{v_num}TB"

    # 3. Standalone sizes >= 64GB in stripped text
    for m in re.finditer(r"\b(\d+(?:\.\d+)?)\s*(?:-|/)?\s*(gb|gigabytes?)\b", lowered):
        try:
            val = float(m.group(1))
            if val >= 64:
                v_num = _clean_number(m.group(1))
                return f"{v_num}GB"
        except (ValueError, TypeError):
            continue

    _, storage, _ = extract_specs_with_provenance(raw_str)
    return storage


def normalize_ram(text: str) -> Optional[str]:
    raw_str = str(text or "")
    stripped = _strip_storage_tokens(raw_str)
    lowered = stripped.lower()

    # 1. Label-aware RAM: "16GB RAM", "16 GB DDR5"
    m_ram = re.search(
        r"(\d+)\s*(?:-|/)?\s*gb\s*(?:ram|ddr\d*|lpddr\d*|memory)\b|\b(?:ram|memory)\s*(?:of\s*|:\s*)?(\d+)\s*(?:-|/)?\s*gb\b|\bram\s+(\d+)\s*(?:-|/)?\s*gb\b",
        lowered,
    )
    if m_ram:
        val = int(m_ram.group(1) or m_ram.group(2) or m_ram.group(3))
        if val <= 128:
            return f"{val}GB"

    # 2. Common RAM sizes in stripped text
    for m in re.finditer(r"\b(\d+)\s*(?:-|/)?\s*(?:gb|gigabytes?)\b", lowered):
        val = int(m.group(1))
        if val in (2, 3, 4, 6, 8, 12, 16, 24, 32, 64):
            return f"{val}GB"

    ram, _, _ = extract_specs_with_provenance(raw_str)
    return ram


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
    for pattern in _INTEGRATED_GPU_PATTERNS:
        if re.search(pattern, lowered):
            return "INTEGRATED"
    return None


def _titlecase_brand(brand: str) -> str:
    return brand.title() if brand != "hp" else "HP"


def normalize_brand(text: str, hint: Optional[str] = None) -> Optional[str]:
    """
    Choose the brand by earliest position in the title (ties: longest name).
    100% deterministic under any PYTHONHASHSEED.
    """
    lowered = text.lower()
    if hint:
        h = hint.strip().lower()
        if h == "nothing":
            if re.search(r"\bnothing\s+(?:phone|ear)\b", lowered):
                return _titlecase_brand(h)
        elif h in KNOWN_BRANDS:
            return _titlecase_brand(h)

    candidates: List[Tuple[int, int, str]] = []

    noise_stripped = re.sub(
        r"\b(?:active\s+|ambient\s+)?noise\s+(?:cancell?ing|cancellation|reduction|isolation)\b",
        "",
        lowered,
    )

    for brand in KNOWN_BRANDS:
        if brand == "max" and re.search(r"\b(pro\s+max|air\s+max|max\s+pro)\b", lowered):
            continue
        if brand == "nothing" and not re.search(r"\bnothing\s+(?:phone|ear)\b", lowered):
            continue
        search_target = noise_stripped if brand == "noise" else lowered
        for m in re.finditer(rf"\b{re.escape(brand)}\b", search_target):
            candidates.append((m.start(), -len(brand), brand))

    if candidates:
        # Sort by earliest position (asc), then by longest name (desc via -len)
        candidates.sort(key=lambda c: (c[0], c[1]))
        return _titlecase_brand(candidates[0][2])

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
    """Normalize an offer's specs with provenance tracking (S2.2)."""
    title = offer.source_title or ""
    brand = normalize_brand(title, hint=offer.brand or hint_brand)
    color_group, color_raw = normalize_color(title)

    ram, storage, spec_sources = extract_specs_with_provenance(title, raw_specs=offer.raw_specs)

    if brand:
        spec_sources["brand"] = "raw_specs" if offer.brand else "title_labeled"

    if offer.raw_specs.get("cpu"):
        cpu = offer.raw_specs.get("cpu")
        spec_sources["cpu"] = "raw_specs"
    else:
        cpu = extract_cpu(title)
        if cpu:
            spec_sources["cpu"] = "title_labeled"

    if offer.raw_specs.get("gpu"):
        gpu = normalize_gpu(offer.raw_specs["gpu"])
        spec_sources["gpu"] = "raw_specs"
    else:
        gpu = normalize_gpu(title)
        if gpu:
            spec_sources["gpu"] = "title_labeled"

    if offer.raw_specs.get("screen_size"):
        screen = normalize_screen(offer.raw_specs["screen_size"])
        spec_sources["screen_size"] = "raw_specs"
    else:
        screen = normalize_screen(title)
        if screen:
            spec_sources["screen_size"] = "title_labeled"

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

    storage_type = spec_sources.get("storage_type_val")
    secondary_storage = spec_sources.get("secondary_storage")
    secondary_storage_type = spec_sources.get("secondary_storage_type")

    return NormalizedSpecs(
        brand=brand,
        model=extract_model(title, brand),
        storage=storage,
        storage_type=storage_type,
        secondary_storage=secondary_storage,
        secondary_storage_type=secondary_storage_type,
        ram=ram,
        color=color_group,
        color_raw=color_raw,
        screen_size=screen,
        gpu=gpu,
        cpu=cpu,
        spec_sources=spec_sources,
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
