"""
Product taxonomy and classification engine for DealFinder.
Defines canonical product types, accessories vs devices, and deterministic
keyword/regex rules for classifying offers and search queries.
"""
from __future__ import annotations

import re
from enum import Enum
from typing import Optional, Set, Tuple


class ProductType(str, Enum):
    # Devices
    SMARTPHONE = "smartphone"
    TABLET = "tablet"
    LAPTOP = "laptop"
    DESKTOP = "desktop"
    MONITOR = "monitor"
    TV = "tv"
    SMARTWATCH = "smartwatch"
    EARBUDS = "earbuds"
    HEADPHONES = "headphones"
    CAMERA = "camera"
    GAMING_CONSOLE = "gaming_console"

    # Accessories & Peripherals
    MOBILE_CASE = "mobile_case"
    MOBILE_COVER = "mobile_cover"
    SCREEN_PROTECTOR = "screen_protector"
    CAMERA_LENS_PROTECTOR = "camera_lens_protector"
    CHARGER = "charger"
    CABLE = "cable"
    POWER_BANK = "power_bank"
    PHONE_HOLDER = "phone_holder"
    REPLACEMENT_PART = "replacement_part"
    LAPTOP_BAG = "laptop_bag"
    LAPTOP_STAND = "laptop_stand"
    LAPTOP_COOLER = "laptop_cooler"
    LAPTOP_ACCESSORY = "laptop_accessory"
    PERIPHERAL = "peripheral"
    BAG = "bag"
    OTHER_ACCESSORY = "other_accessory"

    # Fashion
    T_SHIRT = "t_shirt"
    SHIRT = "shirt"
    JEANS = "jeans"
    TROUSERS = "trousers"
    HOODIE = "hoodie"
    JACKET = "jacket"
    KURTI = "kurti"
    SAREE = "saree"
    DRESS = "dress"
    TOP = "top"
    SHORTS = "shorts"
    SHOES = "shoes"
    SNEAKERS = "sneakers"
    SANDALS = "sandals"


DEVICE_PRODUCT_TYPES: Set[str] = {
    ProductType.SMARTPHONE.value,
    ProductType.TABLET.value,
    ProductType.LAPTOP.value,
    ProductType.DESKTOP.value,
    ProductType.MONITOR.value,
    ProductType.TV.value,
    ProductType.SMARTWATCH.value,
    ProductType.EARBUDS.value,
    ProductType.HEADPHONES.value,
    ProductType.CAMERA.value,
    ProductType.GAMING_CONSOLE.value,
}

ACCESSORY_PRODUCT_TYPES: Set[str] = {
    ProductType.MOBILE_CASE.value,
    ProductType.MOBILE_COVER.value,
    ProductType.SCREEN_PROTECTOR.value,
    ProductType.CAMERA_LENS_PROTECTOR.value,
    ProductType.CHARGER.value,
    ProductType.CABLE.value,
    ProductType.POWER_BANK.value,
    ProductType.PHONE_HOLDER.value,
    ProductType.REPLACEMENT_PART.value,
    ProductType.LAPTOP_BAG.value,
    ProductType.LAPTOP_STAND.value,
    ProductType.LAPTOP_COOLER.value,
    ProductType.LAPTOP_ACCESSORY.value,
    ProductType.PERIPHERAL.value,
    ProductType.BAG.value,
    ProductType.OTHER_ACCESSORY.value,
}

FASHION_PRODUCT_TYPES: Set[str] = {
    ProductType.T_SHIRT.value,
    ProductType.SHIRT.value,
    ProductType.JEANS.value,
    ProductType.TROUSERS.value,
    ProductType.HOODIE.value,
    ProductType.JACKET.value,
    ProductType.KURTI.value,
    ProductType.SAREE.value,
    ProductType.DRESS.value,
    ProductType.TOP.value,
    ProductType.SHORTS.value,
    ProductType.SHOES.value,
    ProductType.SNEAKERS.value,
    ProductType.SANDALS.value,
}


def is_accessory(product_type: Optional[str]) -> bool:
    """Check if a product_type belongs to the accessory category."""
    if not product_type:
        return False
    pt = str(product_type).lower().strip()
    if pt in ACCESSORY_PRODUCT_TYPES:
        return True
    return any(
        w in pt
        for w in (
            "accessory", "protector", "case", "cover", "bag", "stand",
            "cooler", "peripheral", "sleeve", "charger", "cable", "skin",
            "backpack", "table", "mount", "strap"
        )
    )


# ── Negative Category Protection Patterns ─────────────────────────────────────
# Patterns that explicitly indicate an item is NOT a genuine device, even if the device name is present
_LAPTOP_NEGATIVE_RE = re.compile(
    r"\b(bag|bags|backpack|backpacks|sleeve|sleeves|briefcase|briefcases|tote|totes|"
    r"case|cases|cover|covers|pouch|pouches|skin|skins|decal|decals|sticker|stickers|"
    r"stand|stands|riser|risers|table|tables|desk|desks|tray|trays|dock|docks|docking\s*station|"
    r"cooler|coolers|cooling\s*pad|cooling\s*mat|fan|fans|cleaning|cleaner|dust\s*plug|"
    r"charger|chargers|adapter|adapters|cable|cables|cord|cords|power\s*supply|"
    r"mouse|mice|keyboard|keyboards|keypad|mouse\s*pad|mousepad|"
    r"screen\s*protector|tempered\s*glass|guard|guards|shield|privacy\s*filter)\b",
    re.I,
)

_PHONE_NEGATIVE_RE = re.compile(
    r"\b(case|cases|cover|covers|guard|guards|protector|protectors|tempered\s*glass|"
    r"skin|skins|cable|cables|charger|chargers|adapter|adapters|holder|holders|"
    r"stand|stands|mount|mounts|ring|pouch|pouches|strap|straps|lens\s*protector|"
    r"screen\s*protector|back\s*cover|flip\s*cover|bumper)\b",
    re.I,
)


# ── Accessory Patterns ────────────────────────────────────────────────────────

_CAMERA_LENS_PROTECTOR_RE = re.compile(
    r"\b(lens\s*(?:ring\s*)?guard|lens\s*protector|camera\s*(?:lens\s*)?protector|"
    r"camera\s*(?:lens\s*)?glass|lens\s*film|camera\s*(?:ring\s*)?guard|camera\s*ring|"
    r"camera\s*lens\s*ring|camera\s*shield)\b",
    re.I,
)

_SCREEN_PROTECTOR_RE = re.compile(
    r"\b(tempered\s*glass|screen\s*protector|screen\s*guard|edge-to-edge\s*glass|"
    r"matte\s*membrane|privacy\s*(?:screen|glass)|display\s*guard|9h\s*glass|"
    r"front\s*membrane|gorilla\s*glass\s*protector)\b",
    re.I,
)

_MOBILE_CASE_RE = re.compile(
    r"\b(back\s*cover|back\s*case|phone\s*case|mobile\s*case|protective\s*case|"
    r"bumper\s*case|flip\s*cover|leather\s*case|silicon[e]?\s*cover|silicon[e]?\s*case|"
    r"silicon[e]?\s*case\s*cover|case\s*cover|phone\s*cover|mobile\s*cover|pouch|sleeve\s*case|skin\s*wrap|"
    r"hard\s*case|armor\s*case|clear\s*case|rugged\s*case|shockproof\s*case|"
    r"tpu\s*(?:case|cover)|matte\s*(?:case|cover)|magnetic\s*(?:case|cover)|"
    r"transparent\s*(?:case|cover)|wallet\s*(?:case|cover)|kickstand\s*(?:case|cover)|"
    r"(?:case|cover)\s+(?:for|compatible\s+with))\b",
    re.I,
)

_CHARGER_RE = re.compile(
    r"\b(wall\s*charger|power\s*adapter|fast\s*charger|charging\s*brick|gan\s*charger|"
    r"car\s*charger|wireless\s*charging\s*pad|charger\s*adapter|\d+w\s*charger|"
    r"supervooc\s*charger|warp\s*charger|dash\s*charger|pd\s*charger)\b",
    re.I,
)

_CABLE_RE = re.compile(
    r"\b(type[- ]?c\s*cable|lightning\s*cable|usb\s*cable|charging\s*cable|data\s*cable|"
    r"aux\s*cable|hdmi\s*cable|otg\s*cable|thunderbolt\s*cable)\b",
    re.I,
)

_POWER_BANK_RE = re.compile(
    r"\b(power\s*bank|portable\s*charger|battery\s*pack|external\s*battery)\b",
    re.I,
)

_PHONE_HOLDER_RE = re.compile(
    r"\b(car\s*mount|phone\s*holder|mobile\s*holder|phone\s*stand|mobile\s*stand|"
    r"ring\s*holder|mobile\s*tripod|gimbal|selfie\s*stick|grip\s*holder)\b",
    re.I,
)

_REPLACEMENT_PART_RE = re.compile(
    r"\b(digitizer|touch\s*screen\s*glass|replacement\s*screen|replacement\s*battery|"
    r"spare\s*part|middle\s*frame|motherboard|sub\s*board|camera\s*module|"
    r"display\s*assembly|flex\s*cable|charging\s*port\s*board)\b",
    re.I,
)

_OTHER_ACCESSORY_RE = re.compile(
    r"\b(watch\s*strap|band\s*strap|stylus\s*pen|keyboard\s*cover|laptop\s*skin|"
    r"laptop\s*bag|laptop\s*sleeve|ear\s*tips|cooling\s*pad|dust\s*plug|"
    r"screen\s*cleaning|cable\s*protector|keychain)\b",
    re.I,
)


# ── Device Patterns ───────────────────────────────────────────────────────────

_SMARTPHONE_RE = re.compile(
    r"\b(smartphone|mobile|phone|android|iphone|galaxy\s*[msa]\d+|galaxy\s*s\d+|"
    r"galaxy\s*z\s*(?:flip|fold)|oneplus\s*(?:nord|\d+)|redmi|realme|iqoo|poco|"
    r"pixel\s*\d+|motorola\s*(?:edge|g\d+|e\d+)|moto\s*g\d+|infinix|oppo|vivo|"
    r"xiaomi|nokia|nothing\s*phone|lava\s*(?:blaze|agni)|tecno\s*(?:camon|pova|spark))\b",
    re.I,
)

_LAPTOP_RE = re.compile(
    r"\b(laptop|notebook|ultrabook|macbook|chromebook|ideapad|thinkpad|vivobook|"
    r"zenbook|tuf\s*gaming|legion|loq|omen|victus|pavilion|inspiron|vostro|aspire|"
    r"predator|surface\s*laptop|galaxy\s*book|expertbook|predator\s*helios)\b",
    re.I,
)

_TABLET_RE = re.compile(
    r"\b(tablet|ipad|galaxy\s*tab|lenovo\s*tab|pad\s*\d|xiaomi\s*pad|redmi\s*pad|"
    r"realme\s*pad|oneplus\s*pad|honor\s*pad)\b",
    re.I,
)

_SMARTWATCH_RE = re.compile(
    r"\b(smartwatch|smart\s*watch|fitness\s*tracker|apple\s*watch|galaxy\s*watch|"
    r"noise\s*colorfit|boat\s*wave|fire-boltt|amazfit)\b",
    re.I,
)

_EARBUDS_RE = re.compile(
    r"\b(earbuds|tws|airpods|galaxy\s*buds|true\s*wireless|in-ear\s*earphone|neckband|"
    r"wireless\s*earphones|airpods\s*pro)\b",
    re.I,
)

_HEADPHONES_RE = re.compile(
    r"\b(headphones|headset|over-ear|on-ear|wh-?1000\w*)\b",
    re.I,
)

_MONITOR_RE = re.compile(
    r"\b(monitor|gaming\s*monitor|ultrawide\s*monitor)\b",
    re.I,
)

_TV_RE = re.compile(
    r"\b(television|smart\s*tv|oled\s*tv|qled\s*tv|4k\s*tv|uhd\s*tv|\b\d{2}\s*inch\s*tv\b)\b",
    re.I,
)

_GAMING_CONSOLE_RE = re.compile(
    r"\b(playstation|ps5|ps4|xbox\s*(?:series\s*[xs]|one)|nintendo\s*switch)\b",
    re.I,
)

_CAMERA_RE = re.compile(
    r"\b(dslr|mirrorless\s*camera|digital\s*camera|action\s*camera|gopro|"
    r"canon\s*eos|nikon\s*z|sony\s*alpha)\b",
    re.I,
)

# ── Fashion Patterns ──────────────────────────────────────────────────────────

_T_SHIRT_RE = re.compile(r"\b(t[- ]?shirts?|tees?|polo\s*(?:t[- ]?shirt|tee)?)\b", re.I)
_HOODIE_RE = re.compile(r"\b(hoodies?|sweatshirts?)\b", re.I)
_JACKET_RE = re.compile(r"\b(jackets?|blazers?|coats?|bomber\s*jacket|windbreaker)\b", re.I)
_KURTI_RE = re.compile(r"\b(kurtis?|kurtas?|anarkali|kurta\s*set)\b", re.I)
_SAREE_RE = re.compile(r"\b(sarees?|saris?)\b", re.I)
_DRESS_RE = re.compile(r"\b(dress(?:es)?|gowns?|maxi\s*dress|frocks?|jumpsuits?)\b", re.I)
_JEANS_RE = re.compile(r"\b(jeans?|denims?)\b", re.I)
_TROUSERS_RE = re.compile(r"\b(trousers?|pants?|chinos?|cargo\s*pants?|joggers?|track\s*pants?)\b", re.I)
_TOP_RE = re.compile(r"\b(tops?|tunics?|crop\s*tops?)\b", re.I)
_SHORTS_RE = re.compile(r"\b(shorts?|bermudas?)\b", re.I)
_SNEAKERS_RE = re.compile(r"\b(sneakers?|running\s*shoes?|sports\s*shoes?|canvas\s*shoes?)\b", re.I)
_SANDALS_RE = re.compile(r"\b(sandals?|slippers?|flip[- ]flops?|slides|clogs?)\b", re.I)
_SHOES_RE = re.compile(r"\b(shoes?|footwear|loafers?|boots?|formal\s*shoes?|heels?|flats?)\b", re.I)
_SHIRT_RE = re.compile(r"\b(shirts?|formal\s*shirt|casual\s*shirt)\b", re.I)


def classify_product_type(title: str, price: Optional[float] = None) -> Optional[str]:
    """
    Infer product_type from an offer's title and price.
    Follows conservative philosophy: returns None when uncertain, never guesses.
    Enforces strict Negative Category Protection: accessories/bags/stands for a device
    are NEVER classified as the device itself.
    """
    if not title:
        return None
    t = title.strip().lower()

    # 1. High-confidence accessory detection first
    if _CAMERA_LENS_PROTECTOR_RE.search(t):
        return ProductType.CAMERA_LENS_PROTECTOR.value
    if _SCREEN_PROTECTOR_RE.search(t):
        return ProductType.SCREEN_PROTECTOR.value
    if _MOBILE_CASE_RE.search(t):
        return ProductType.MOBILE_CASE.value
    if _CHARGER_RE.search(t):
        return ProductType.CHARGER.value
    if _CABLE_RE.search(t):
        return ProductType.CABLE.value
    if _POWER_BANK_RE.search(t):
        return ProductType.POWER_BANK.value
    if _PHONE_HOLDER_RE.search(t):
        return ProductType.PHONE_HOLDER.value
    if _REPLACEMENT_PART_RE.search(t):
        return ProductType.REPLACEMENT_PART.value

    # Negative Category Protection for Laptops:
    # A bag, backpack, sleeve, stand, table, cooler, skin, mouse, or charger with 'laptop' in title is an ACCESSORY.
    if _LAPTOP_NEGATIVE_RE.search(t):
        if re.search(r"\b(bag|bags|backpack|backpacks|sleeve|sleeves|briefcase|briefcases|tote|totes|carry\s*case)\b", t, re.I):
            return ProductType.LAPTOP_BAG.value
        if re.search(r"\b(stand|stands|riser|risers|table|tables|desk|desks|tray|trays)\b", t, re.I):
            return ProductType.LAPTOP_STAND.value
        if re.search(r"\b(cooler|coolers|cooling\s*pad|cooling\s*mat|fan)\b", t, re.I):
            return ProductType.LAPTOP_COOLER.value
        if re.search(r"\b(skin|skins|decal|decals|keyboard\s*cover|dock|docking\s*station)\b", t, re.I):
            return ProductType.LAPTOP_ACCESSORY.value
        if re.search(r"\b(mouse|mice|keyboard|keyboards|keypad|mouse\s*pad|mousepad)\b", t, re.I):
            return ProductType.PERIPHERAL.value
        return ProductType.OTHER_ACCESSORY.value

    # Negative Category Protection for Phones:
    if _PHONE_NEGATIVE_RE.search(t):
        if any(c in t for c in ("case", "cover", "pouch")):
            return ProductType.MOBILE_CASE.value
        if any(c in t for c in ("glass", "protector", "guard")):
            return ProductType.SCREEN_PROTECTOR.value
        return ProductType.OTHER_ACCESSORY.value

    # General Bags:
    if re.search(r"\b(backpack|backpacks|handbag|handbags|luggage|suitcase|duffle|rucksack)\b", t, re.I):
        return ProductType.BAG.value

    if _OTHER_ACCESSORY_RE.search(t):
        return ProductType.OTHER_ACCESSORY.value

    # Accessory price heuristic for ambiguous accessory terms
    if price is not None and price < 1000:
        if any(w in t for w in ("guard", "protector", "cover", "case", "ring", "film", "strap", "cable", "skin", "adapter", "stand")):
            return ProductType.OTHER_ACCESSORY.value

    # 2. Canonical device classification
    if _LAPTOP_RE.search(t):
        # A genuine laptop in India doesn't sell new for under Rs. 5000
        if price is not None and price < 5000:
            return ProductType.OTHER_ACCESSORY.value
        return ProductType.LAPTOP.value

    if _TABLET_RE.search(t):
        if price is not None and price < 2500:
            return ProductType.OTHER_ACCESSORY.value
        return ProductType.TABLET.value

    if _SMARTWATCH_RE.search(t):
        return ProductType.SMARTWATCH.value
    if _EARBUDS_RE.search(t):
        return ProductType.EARBUDS.value
    if _HEADPHONES_RE.search(t):
        return ProductType.HEADPHONES.value
    if _TV_RE.search(t):
        return ProductType.TV.value
    if _MONITOR_RE.search(t):
        return ProductType.MONITOR.value
    if _GAMING_CONSOLE_RE.search(t):
        return ProductType.GAMING_CONSOLE.value
    if _CAMERA_RE.search(t):
        return ProductType.CAMERA.value

    if _SMARTPHONE_RE.search(t):
        if price is not None and price < 1500:
            return ProductType.OTHER_ACCESSORY.value
        return ProductType.SMARTPHONE.value

    # 3. Canonical fashion classification
    if _T_SHIRT_RE.search(t):
        return ProductType.T_SHIRT.value
    if _HOODIE_RE.search(t):
        return ProductType.HOODIE.value
    if _JACKET_RE.search(t):
        return ProductType.JACKET.value
    if _KURTI_RE.search(t):
        return ProductType.KURTI.value
    if _SAREE_RE.search(t):
        return ProductType.SAREE.value
    if _DRESS_RE.search(t):
        return ProductType.DRESS.value
    if _JEANS_RE.search(t):
        return ProductType.JEANS.value
    if _TROUSERS_RE.search(t):
        return ProductType.TROUSERS.value
    if _TOP_RE.search(t):
        return ProductType.TOP.value
    if _SHORTS_RE.search(t):
        return ProductType.SHORTS.value
    if _SNEAKERS_RE.search(t):
        return ProductType.SNEAKERS.value
    if _SANDALS_RE.search(t):
        return ProductType.SANDALS.value
    if _SHOES_RE.search(t):
        return ProductType.SHOES.value
    if _SHIRT_RE.search(t):
        return ProductType.SHIRT.value

    return None


def classify_query_intent(query: str) -> Tuple[Optional[str], bool]:
    """
    Parse a search query to determine requested_product_type and whether accessories are allowed.
    Returns:
        (requested_product_type, accessory_allowed)
    """
    if not query:
        return None, False
    q = query.strip().lower()

    # 1. Did the user explicitly ask for an accessory or bag?
    if re.search(r"\b(?:laptop\s*(?:bags?|backpacks?|sleeves?|cases?|briefcases?|totes?)|backpacks?\s+for\s+laptops?|bags?\s+for\s+laptops?)\b", q):
        return ProductType.LAPTOP_BAG.value, True
    if re.search(r"\b(?:laptop\s*(?:stands?|risers?|tables?|desks?|trays?)|stands?\s+for\s+laptops?)\b", q):
        return ProductType.LAPTOP_STAND.value, True
    if re.search(r"\b(?:laptop\s*(?:coolers?|cooling\s*pads?))\b", q):
        return ProductType.LAPTOP_COOLER.value, True
    if _CAMERA_LENS_PROTECTOR_RE.search(q) or ("camera" in q and any(w in q for w in ("protector", "guard", "ring", "shield", "glass"))):
        return ProductType.CAMERA_LENS_PROTECTOR.value, True
    if _SCREEN_PROTECTOR_RE.search(q) or any(w in q for w in ("tempered glass", "screen protector", "screen guard")):
        return ProductType.SCREEN_PROTECTOR.value, True
    if _MOBILE_CASE_RE.search(q) or any(w in q for w in ("case", "cover", "back cover", "pouch")):
        return ProductType.MOBILE_CASE.value, True
    if _CHARGER_RE.search(q) or "charger" in q or "adapter" in q:
        return ProductType.CHARGER.value, True
    if _CABLE_RE.search(q) or "cable" in q:
        return ProductType.CABLE.value, True
    if _POWER_BANK_RE.search(q) or "power bank" in q:
        return ProductType.POWER_BANK.value, True
    if _PHONE_HOLDER_RE.search(q) or "holder" in q or "stand" in q or "mount" in q:
        return ProductType.PHONE_HOLDER.value, True

    # 2. Did the user ask for a device?
    if re.search(r"\b(mobile|phone|smartphone|cell\s*phone|cellphone|iphone)\b", q):
        return ProductType.SMARTPHONE.value, False
    if re.search(r"\b(laptop|notebook|ultrabook|macbook|chromebook)\b", q):
        return ProductType.LAPTOP.value, False
    if re.search(r"\b(tablet|ipad|tab)\b", q):
        return ProductType.TABLET.value, False
    if re.search(r"\b(smartwatch|smart\s*watch|fitness\s*band)\b", q):
        return ProductType.SMARTWATCH.value, False
    if re.search(r"\b(earbuds|tws|airpods)\b", q):
        return ProductType.EARBUDS.value, False
    if re.search(r"\b(headphones|headset|earphones)\b", q):
        return ProductType.HEADPHONES.value, False
    if re.search(r"\b(tv|television)\b", q):
        return ProductType.TV.value, False
    if re.search(r"\b(monitor)\b", q):
        return ProductType.MONITOR.value, False

    # 3. Did the user ask for fashion apparel or footwear?
    if _T_SHIRT_RE.search(q):
        return ProductType.T_SHIRT.value, False
    if _HOODIE_RE.search(q):
        return ProductType.HOODIE.value, False
    if _JACKET_RE.search(q):
        return ProductType.JACKET.value, False
    if _KURTI_RE.search(q):
        return ProductType.KURTI.value, False
    if _SAREE_RE.search(q):
        return ProductType.SAREE.value, False
    if _DRESS_RE.search(q):
        return ProductType.DRESS.value, False
    if _JEANS_RE.search(q):
        return ProductType.JEANS.value, False
    if _TROUSERS_RE.search(q):
        return ProductType.TROUSERS.value, False
    if _TOP_RE.search(q):
        return ProductType.TOP.value, False
    if _SHORTS_RE.search(q):
        return ProductType.SHORTS.value, False
    if _SNEAKERS_RE.search(q):
        return ProductType.SNEAKERS.value, False
    if _SANDALS_RE.search(q):
        return ProductType.SANDALS.value, False
    if _SHOES_RE.search(q):
        return ProductType.SHOES.value, False
    if _SHIRT_RE.search(q):
        return ProductType.SHIRT.value, False
    return None, False

