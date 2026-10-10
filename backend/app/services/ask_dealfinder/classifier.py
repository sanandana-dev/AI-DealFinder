"""
Product Type Classification Layer for Ask DealFinder.
Accurately categorizes scanned products into canonical devices or accessory categories.
Prevents accessories (cases, screen protectors, lens guards, chargers) from being recommended
when the user requests a device (smartphones, laptops, tablets, etc.).
"""
from __future__ import annotations

import re
from typing import Any, Dict, Optional, Tuple

# ---------------------------------------------------------------------------
# ACCESSORY REGEX PATTERNS (Strong exclusion signals for device queries)
# ---------------------------------------------------------------------------
_CAMERA_LENS_PROTECTOR_RE = re.compile(
    r"\b(lens\s*(?:ring\s*)?guard|lens\s*protector|camera\s*(?:lens\s*)?protector|"
    r"camera\s*(?:lens\s*)?glass|lens\s*film|camera\s*(?:ring\s*)?guard|camera\s*ring|"
    r"camera\s*lens\s*ring|camera\s*shield)\b",
    re.IGNORECASE,
)

_SCREEN_PROTECTOR_RE = re.compile(
    r"\b(tempered\s*glass|screen\s*protector|screen\s*guard|edge-to-edge\s*glass|"
    r"matte\s*membrane|privacy\s*(?:screen|glass)|display\s*guard|9h\s*glass|"
    r"front\s*membrane|gorilla\s*glass\s*protector)\b",
    re.IGNORECASE,
)

_MOBILE_CASE_RE = re.compile(
    r"\b(back\s*cover|back\s*case|phone\s*case|mobile\s*case|protective\s*case|"
    r"bumper\s*case|flip\s*cover|leather\s*case|silicone\s*cover|silicone\s*case|"
    r"tpu\s*case|phone\s*cover|mobile\s*cover|pouch|sleeve\s*case|skin\s*wrap|"
    r"hard\s*case|armor\s*case|clear\s*case|rugged\s*case|shockproof\s*case)\b",
    re.IGNORECASE,
)

_CHARGER_RE = re.compile(
    r"\b(wall\s*charger|power\s*adapter|fast\s*charger|charging\s*brick|gan\s*charger|"
    r"car\s*charger|wireless\s*charging\s*pad|charger\s*adapter|\d+w\s*charger|"
    r"supervooc\s*charger|warp\s*charger|dash\s*charger|pd\s*charger)\b",
    re.IGNORECASE,
)

_CABLE_RE = re.compile(
    r"\b(type[- ]?c\s*cable|lightning\s*cable|usb\s*cable|charging\s*cable|data\s*cable|"
    r"aux\s*cable|hdmi\s*cable|otg\s*cable|thunderbolt\s*cable)\b",
    re.IGNORECASE,
)

_POWER_BANK_RE = re.compile(
    r"\b(power\s*bank|portable\s*charger|battery\s*pack|external\s*battery)\b",
    re.IGNORECASE,
)

_PHONE_HOLDER_RE = re.compile(
    r"\b(car\s*mount|phone\s*holder|mobile\s*holder|phone\s*stand|mobile\s*stand|"
    r"ring\s*holder|mobile\s*tripod|gimbal|selfie\s*stick|grip\s*holder)\b",
    re.IGNORECASE,
)

_REPLACEMENT_PART_RE = re.compile(
    r"\b(digitizer|touch\s*screen\s*glass|replacement\s*screen|replacement\s*battery|"
    r"spare\s*part|middle\s*frame|motherboard|sub\s*board|camera\s*module|"
    r"display\s*assembly|flex\s*cable|charging\s*port\s*board)\b",
    re.IGNORECASE,
)

_OTHER_ACCESSORY_RE = re.compile(
    r"\b(watch\s*strap|band\s*strap|stylus\s*pen|keyboard\s*cover|laptop\s*skin|"
    r"laptop\s*bag|laptop\s*sleeve|ear\s*tips|cooling\s*pad|dust\s*plug|"
    r"screen\s*cleaning|cable\s*protector|keychain)\b",
    re.IGNORECASE,
)

# ---------------------------------------------------------------------------
# PRIMARY DEVICE REGEX PATTERNS
# ---------------------------------------------------------------------------
_SMARTPHONE_RE = re.compile(
    r"\b(smartphone|mobile|phone|android|iphone|galaxy\s*[msa]\d+|galaxy\s*s\d+|"
    r"galaxy\s*z\s*(?:flip|fold)|oneplus\s*(?:nord|\d+)|redmi|realme|iqoo|poco|"
    r"pixel\s*\d+|motorola\s*(?:edge|g\d+|e\d+)|moto\s*g\d+|infinix|oppo|vivo|"
    r"xiaomi|nokia|nothing\s*phone|lava\s*(?:blaze|agni)|tecno\s*(?:camon|pova|spark))\b",
    re.IGNORECASE,
)

_LAPTOP_RE = re.compile(
    r"\b(laptop|notebook|ultrabook|macbook|chromebook|ideapad|thinkpad|vivobook|"
    r"zenbook|tuf\s*gaming|legion|loq|omen|victus|pavilion|inspiron|vostro|aspire|"
    r"predator|surface\s*laptop|galaxy\s*book|expertbook|predator\s*helios)\b",
    re.IGNORECASE,
)

_TABLET_RE = re.compile(
    r"\b(tablet|ipad|galaxy\s*tab|lenovo\s*tab|pad\s*\d|xiaomi\s*pad|redmi\s*pad|"
    r"realme\s*pad|oneplus\s*pad|honor\s*pad)\b",
    re.IGNORECASE,
)

_SMARTWATCH_RE = re.compile(
    r"\b(smartwatch|smart\s*watch|fitness\s*tracker|apple\s*watch|galaxy\s*watch|"
    r"noise\s*colorfit|boat\s*wave|fire-boltt|amazfit)\b",
    re.IGNORECASE,
)

_EARBUDS_RE = re.compile(
    r"\b(earbuds|tws|airpods|galaxy\s*buds|true\s*wireless|in-ear\s*earphone|neckband|"
    r"wireless\s*earphones|airpods\s*pro)\b",
    re.IGNORECASE,
)

_HEADPHONES_RE = re.compile(
    r"\b(headphones|headset|over-ear|on-ear|wh-?1000\w*)\b",
    re.IGNORECASE,
)

_MONITOR_RE = re.compile(
    r"\b(monitor|gaming\s*monitor|ultrawide\s*monitor)\b",
    re.IGNORECASE,
)

_TV_RE = re.compile(
    r"\b(television|smart\s*tv|oled\s*tv|qled\s*tv|4k\s*tv|uhd\s*tv|\b\d{2}\s*inch\s*tv\b)\b",
    re.IGNORECASE,
)

_STANDALONE_CAMERA_RE = re.compile(
    r"\b(dslr|mirrorless\s*camera|digital\s*camera|action\s*camera|gopro|"
    r"canon\s*eos|nikon\s*z|sony\s*alpha)\b",
    re.IGNORECASE,
)

_MICROPHONE_RE = re.compile(
    r"\b(mic|microphone|microphones|lavalier|collar\s*mic|wireless\s*mic|button\s*mic|condenser\s*mic|shotgun\s*mic|lapel\s*mic)\b",
    re.IGNORECASE,
)


def classify_product_type(
    title: str,
    brand: Optional[str] = None,
    category: Optional[str] = None,
    price: Optional[float] = None,
    specs: Optional[Dict[str, Any]] = None,
) -> Tuple[str, bool]:
    """
    Classifies a product into a canonical product type and determines if it is an accessory.
    Returns:
        (product_type, is_accessory)
    """
    text = f"{title} {brand or ''} {category or ''}".strip().lower()

    # Microphones / Audio recording devices (primary devices, not generic accessories)
    if _MICROPHONE_RE.search(text):
        return "microphone", False

    # 1. High-priority check for ACCESSORIES (guards against accessory misclassification)
    from ...taxonomy import _LAPTOP_NEGATIVE_RE, _PHONE_NEGATIVE_RE

    if _LAPTOP_NEGATIVE_RE.search(text):
        if re.search(r"\b(bag|bags|backpack|backpacks|sleeve|sleeves|briefcase|briefcases|tote|totes|carry\s*case)\b", text, re.I):
            return "laptop_bag", True
        if re.search(r"\b(stand|stands|riser|risers|table|tables|desk|desks|tray|trays)\b", text, re.I):
            return "laptop_stand", True
        if re.search(r"\b(cooler|coolers|cooling\s*pad|cooling\s*mat|fan)\b", text, re.I):
            return "laptop_cooler", True
        if re.search(r"\b(mouse|mice|keyboard|keyboards|keypad|mouse\s*pad|mousepad)\b", text, re.I):
            return "peripheral", True
        return "other_accessory", True

    if _PHONE_NEGATIVE_RE.search(text):
        if any(c in text for c in ("case", "cover", "pouch")):
            return "mobile_case", True
        if any(c in text for c in ("glass", "protector", "guard")):
            return "screen_protector", True
        return "other_accessory", True

    if _CAMERA_LENS_PROTECTOR_RE.search(text):
        return "camera_lens_protector", True

    if _SCREEN_PROTECTOR_RE.search(text):
        return "screen_protector", True

    if _MOBILE_CASE_RE.search(text):
        return "mobile_case", True

    if _CHARGER_RE.search(text):
        return "charger", True

    if _CABLE_RE.search(text):
        return "cable", True

    if _POWER_BANK_RE.search(text):
        return "power_bank", True

    if _PHONE_HOLDER_RE.search(text):
        return "phone_holder", True

    if _REPLACEMENT_PART_RE.search(text):
        return "replacement_part", True

    if _OTHER_ACCESSORY_RE.search(text):
        return "other_accessory", True

    # 2. Strong price heuristic for accessories:
    # In Indian e-commerce, listings with price < ₹1,000 having words like "protector", "guard",
    # "cover", "case", "ring", "strap", "adapter" are almost always accessories
    if price is not None and price < 1000:
        if any(w in text for w in ("guard", "protector", "cover", "case", "ring", "film", "strap", "cable", "skin", "stand", "table")):
            return "other_accessory", True

    # 3. Canonical Device Classification
    if _LAPTOP_RE.search(text):
        if price is not None and price < 5000:
            return "other_accessory", True
        return "laptop", False

    if _TABLET_RE.search(text):
        return "tablet", False

    if _SMARTWATCH_RE.search(text):
        return "smartwatch", False

    if _EARBUDS_RE.search(text):
        return "earbuds", False

    if _HEADPHONES_RE.search(text):
        return "headphones", False

    if _TV_RE.search(text):
        return "tv", False

    if _MONITOR_RE.search(text):
        return "monitor", False

    if _STANDALONE_CAMERA_RE.search(text):
        return "camera", False

    if _SMARTPHONE_RE.search(text):
        # Additional sanity check: if price is very low (< ₹1,500), it's likely an accessory or part
        if price is not None and price < 1500:
            return "other_accessory", True
        return "smartphone", False

    # 4. Fallback based on category string
    cat_lower = (category or "").lower()
    if "mobile" in cat_lower or "phone" in cat_lower:
        if price is not None and price < 1500:
            return "other_accessory", True
        return "smartphone", False
    elif "laptop" in cat_lower or "pc" in cat_lower:
        return "laptop", False
    elif "audio" in cat_lower or "headphone" in cat_lower:
        return "headphones", False
    elif "tv" in cat_lower:
        return "tv", False
    elif "tablet" in cat_lower:
        return "tablet", False
    elif "watch" in cat_lower:
        return "smartwatch", False

    return "general", False
