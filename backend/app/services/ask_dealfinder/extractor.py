"""
Natural Language Requirement Extractor for Ask DealFinder.
Deconstructs conversational shopping requests into structured budgets, product types,
categories, hardware specifications, user requirements, use cases, and clean scraper queries.
Prevents accessory leakage for primary device queries while supporting explicit accessory searches.
"""
from __future__ import annotations

import re
from typing import Any, Dict, List, Optional, Tuple

from ...query_parser import parse_query
from ...search.intent_parser import parse_shopping_query_rule_based
from .models import ShoppingRequirements

# Additional conversational use-case patterns
_ADDITIONAL_USE_CASES = [
    ("gaming", re.compile(r"\b(gaming|gamer|games|esports)\b", re.I)),
    ("coding", re.compile(r"\b(coding|programming|developer|software|code)\b", re.I)),
    ("ai_ml", re.compile(r"\b(ai/ml|ai|ml|machine\s*learning|deep\s*learning|data\s*science)\b", re.I)),
    ("camera", re.compile(r"\b(camera|photo|photography|portrait|video|clarity|megapixels?|mp|sensor)\b", re.I)),
    ("battery", re.compile(r"\b(battery|battery\s*life|long\s*lasting|mah|backup)\b", re.I)),
    ("display", re.compile(r"\b(display|screen|oled|amoled|120hz|refresh\s*rate)\b", re.I)),
    ("editing", re.compile(r"\b(video\s*editing|photo\s*editing|rendering|creator)\b", re.I)),
    ("student", re.compile(r"\b(student|college|study|school)\b", re.I)),
    ("office", re.compile(r"\b(office|work|productivity|business)\b", re.I)),
    ("lightweight", re.compile(r"\b(lightweight|slim|portable|thin)\b", re.I)),
]

_GENERIC_GPU_KEYWORDS = re.compile(r"\b(dedicated\s*gpu|dedicated\s*graphics|discrete\s*gpu|gpu|graphics\s*card)\b", re.I)

_KNOWN_BRANDS = [
    "Apple", "Lenovo", "HP", "Dell", "Asus", "Acer", "MSI", "Samsung",
    "Sony", "Xiaomi", "Redmi", "Realme", "OnePlus", "Motorola", "Google",
    "LG", "Boat", "Noise", "JBL", "Zebronics", "Boult", "Fire-Boltt",
    "Infinix", "Honor", "Poco", "iQOO", "Nothing", "Vivo", "Oppo",
]

# Explicit accessory detection regexes for user queries
_QUERY_CASE_RE = re.compile(r"\b(case|cover|back\s*cover|pouch|sleeve)\b", re.I)
_QUERY_SCREEN_PROT_RE = re.compile(r"\b(tempered\s*glass|screen\s*protector|screen\s*guard|matte\s*guard)\b", re.I)
_QUERY_LENS_PROT_RE = re.compile(r"\b(lens\s*protector|camera\s*protector|lens\s*guard|ring\s*guard|camera\s*ring)\b", re.I)
_QUERY_CHARGER_RE = re.compile(r"\b(charger|adapter|charging\s*brick|power\s*adapter)\b", re.I)
_QUERY_CABLE_RE = re.compile(r"\b(cable|wire|cord|type[- ]?c\s*cable|lightning\s*cable)\b", re.I)
_QUERY_POWER_BANK_RE = re.compile(r"\b(power\s*bank|portable\s*charger)\b", re.I)
_QUERY_HOLDER_RE = re.compile(r"\b(holder|mount|stand|car\s*mount|phone\s*stand)\b", re.I)


def extract_requirements(query: str) -> ShoppingRequirements:
    """
    Extracts structured requirements from natural language shopping queries.
    """
    raw_query = (query or "").strip()
    parsed_base = parse_shopping_query_rule_based(raw_query)
    parsed_intent = parse_query(raw_query)

    lowered = raw_query.lower()

    # 1. Detect Brand Preferences
    brand_prefs = []
    for b in _KNOWN_BRANDS:
        if re.search(rf"\b{re.escape(b)}\b", raw_query, re.I):
            brand_prefs.append(b)

    # 2. Detect Product Type & Accessory Intent
    # Step A: Check if the user EXPLICITLY requested an accessory
    product_type = "general"
    accessory_allowed = False
    excluded_product_types: List[str] = []

    if _QUERY_LENS_PROT_RE.search(lowered):
        product_type = "camera_lens_protector"
        accessory_allowed = True
    elif _QUERY_SCREEN_PROT_RE.search(lowered):
        product_type = "screen_protector"
        accessory_allowed = True
    elif _QUERY_CASE_RE.search(lowered):
        product_type = "mobile_case"
        accessory_allowed = True
    elif _QUERY_CHARGER_RE.search(lowered):
        product_type = "charger"
        accessory_allowed = True
    elif _QUERY_CABLE_RE.search(lowered):
        product_type = "cable"
        accessory_allowed = True
    elif _QUERY_POWER_BANK_RE.search(lowered):
        product_type = "power_bank"
        accessory_allowed = True
    elif _QUERY_HOLDER_RE.search(lowered):
        product_type = "phone_holder"
        accessory_allowed = True

    # Step B: If not an explicit accessory, check primary device types
    if not accessory_allowed:
        all_accessories = [
            "camera_lens_protector",
            "screen_protector",
            "mobile_case",
            "mobile_cover",
            "charger",
            "cable",
            "power_bank",
            "phone_holder",
            "replacement_part",
            "other_accessory",
        ]
        if re.search(r"\b(mobile|phone|smartphone|iphone|galaxy|android|nord|redmi|realme|iqoo|poco|motorola|oneplus)\b", lowered):
            product_type = "smartphone"
            accessory_allowed = False
            excluded_product_types = all_accessories
        elif re.search(r"\b(laptop|notebook|ultrabook|macbook|pc|desktop)\b", lowered):
            product_type = "laptop"
            accessory_allowed = False
            excluded_product_types = all_accessories
        elif re.search(r"\b(tablet|ipad|tab)\b", lowered):
            product_type = "tablet"
            accessory_allowed = False
            excluded_product_types = all_accessories
        elif re.search(r"\b(smartwatch|watch|fitness tracker)\b", lowered):
            product_type = "smartwatch"
            accessory_allowed = False
            excluded_product_types = all_accessories
        elif re.search(r"\b(earbuds|tws|airpods|earphone|earphones)\b", lowered):
            product_type = "earbuds"
            accessory_allowed = False
            excluded_product_types = all_accessories
        elif re.search(r"\b(headphone|headphones|headset)\b", lowered):
            product_type = "headphones"
            accessory_allowed = False
            excluded_product_types = all_accessories
        elif re.search(r"\b(tv|television)\b", lowered):
            product_type = "tv"
            accessory_allowed = False
            excluded_product_types = all_accessories
        elif re.search(r"\b(monitor)\b", lowered):
            product_type = "monitor"
            accessory_allowed = False
            excluded_product_types = all_accessories

    # 3. Detect Primary Requirement & Use Cases
    use_cases = []
    if parsed_base.primary_use_case:
        use_cases.append(parsed_base.primary_use_case)

    for uc_name, uc_re in _ADDITIONAL_USE_CASES:
        if uc_re.search(lowered) and uc_name not in use_cases:
            use_cases.append(uc_name)

    primary_requirement: Optional[str] = None
    requirements_dict: Dict[str, Any] = {}

    if re.search(r"\b(camera|photo|photography|portrait|video|clarity|megapixels?|mp|sensor)\b", lowered):
        primary_requirement = "camera"
        requirements_dict["camera"] = {"priority": "critical"}
    elif re.search(r"\b(gaming|gamer|games|esports)\b", lowered):
        primary_requirement = "gaming"
        requirements_dict["gaming"] = {"priority": "critical"}
    elif re.search(r"\b(battery|battery\s*life|long\s*lasting|mah|backup)\b", lowered):
        primary_requirement = "battery"
        requirements_dict["battery"] = {"priority": "critical"}
    elif re.search(r"\b(coding|programming|developer|software)\b", lowered):
        primary_requirement = "coding"
        requirements_dict["coding"] = {"priority": "critical"}
    elif re.search(r"\b(speed|performance|fast|processor|ram)\b", lowered):
        primary_requirement = "performance"
        requirements_dict["performance"] = {"priority": "critical"}
    elif re.search(r"\b(cheap|budget|affordable|low\s*price|lowest\s*price)\b", lowered):
        primary_requirement = "budget"
        requirements_dict["budget"] = {"priority": "critical"}
    elif use_cases:
        primary_requirement = use_cases[0]
        requirements_dict[primary_requirement] = {"priority": "high"}

    if re.search(r"\b5g\b", lowered):
        requirements_dict["network"] = {"value": "5G", "priority": "high"}

    # 4. Required Specs
    required_specs = dict(parsed_base.key_specs)

    # Generic or dedicated GPU mentions
    if "gpu" not in required_specs and _GENERIC_GPU_KEYWORDS.search(lowered):
        required_specs["gpu"] = "dedicated"

    # Camera / Battery features as specs
    if "camera" in use_cases and "camera" not in required_specs:
        required_specs["camera"] = "good"
    if "battery" in use_cases and "battery" not in required_specs:
        required_specs["battery"] = "long_life"

    # 5. Preferences list
    preferences = []
    for spec_k, spec_v in required_specs.items():
        preferences.append(f"{spec_k}:{spec_v}")
    for uc in use_cases:
        if uc not in preferences:
            preferences.append(uc)

    # 6. Category mapping
    category_str = parsed_base.category or "Electronics"
    if product_type == "smartphone":
        category_str = "Mobiles"
    elif product_type == "laptop":
        category_str = "Laptops & PCs"
    elif product_type == "tablet":
        category_str = "Tablets"
    elif product_type in ("earbuds", "headphones"):
        category_str = "Audio"
    elif product_type in ("smartwatch"):
        category_str = "Smartwatches"
    elif product_type in ("tv", "monitor"):
        category_str = "TVs & Displays"
    elif (parsed_base.category and parsed_base.category.lower() == "fashion") or parsed_intent.category == "fashion":
        category_str = "Fashion"
        if product_type == "general" and parsed_intent.requested_product_type:
            product_type = parsed_intent.requested_product_type
    elif accessory_allowed:
        category_str = "Accessories"

    # 7. Synthesize Clean Search Query for Retailer Scrapers
    # Removes conversational filler words ("I want to buy", "my budget is", etc.)
    # and crafts high-precision keywords for retailer search engines
    clean_terms = []
    brand_prefix = brand_prefs[0] if brand_prefs else ""

    if product_type == "smartphone":
        if brand_prefix:
            clean_terms.append(brand_prefix)
        if primary_requirement == "camera":
            clean_terms.append("camera phone smartphone")
        elif primary_requirement == "gaming":
            clean_terms.append("gaming phone smartphone")
        elif primary_requirement == "battery":
            clean_terms.append("battery phone smartphone")
        else:
            clean_terms.append("smartphone 5G")
    elif product_type == "laptop":
        if brand_prefix:
            clean_terms.append(brand_prefix)
        if "gaming" in use_cases or primary_requirement == "gaming":
            clean_terms.append("gaming laptop")
        else:
            clean_terms.append("laptop")
    elif product_type == "mobile_case":
        target = brand_prefix or parsed_base.clean_query or "phone"
        clean_terms.append(f"{target} case cover")
    elif product_type == "camera_lens_protector":
        target = parsed_base.clean_query or "camera"
        clean_terms.append(f"{target} camera lens protector")
    elif product_type == "screen_protector":
        target = brand_prefix or parsed_base.clean_query or "phone"
        clean_terms.append(f"{target} tempered glass")
    elif category_str == "Fashion" or parsed_intent.category == "fashion":
        f_parts = []
        if parsed_intent.gender:
            f_parts.append(parsed_intent.gender)
        if parsed_intent.fit:
            f_parts.append(parsed_intent.fit)
        if parsed_intent.color:
            f_parts.append(parsed_intent.color)
        if parsed_intent.style:
            f_parts.append(parsed_intent.style)
        if product_type != "general":
            f_parts.append(product_type.replace("_", " "))
        elif parsed_base.clean_query:
            f_parts.append(parsed_base.clean_query)
        if f_parts:
            clean_terms.append(" ".join(f_parts))
        elif parsed_base.clean_query:
            clean_terms.append(parsed_base.clean_query)
    else:
        # Fallback to sanitized clean query
        if parsed_base.clean_query:
            clean_terms.append(parsed_base.clean_query)
        elif category_str:
            clean_terms.append(category_str)

    # Append key hardware specifications if helpful
    if "gpu" in required_specs and required_specs["gpu"] != "dedicated":
        clean_terms.append(required_specs["gpu"])
    if "ram" in required_specs and required_specs["ram"] not in " ".join(clean_terms):
        clean_terms.append(required_specs["ram"])

    clean_query = " ".join(clean_terms).strip() or parsed_base.clean_query or raw_query

    # Remove repeated tokens
    tokens = []
    seen = set()
    for tok in clean_query.split():
        norm_tok = tok.lower()
        if norm_tok not in seen:
            seen.add(norm_tok)
            tokens.append(tok)
    clean_query = " ".join(tokens)

    return ShoppingRequirements(
        intent="purchase",
        product_type=product_type,
        category=category_str,
        gender=parsed_intent.gender,
        fit=parsed_intent.fit,
        style=parsed_intent.style,
        color=parsed_intent.color,
        budget_max=parsed_base.budget_max or parsed_intent.max_price,
        budget_min=parsed_base.budget_min or parsed_intent.min_price,
        currency="INR",
        primary_requirement=primary_requirement,
        requirements=requirements_dict,
        required_specs=required_specs,
        use_case=use_cases,
        preferences=preferences,
        brand_preferences=brand_prefs,
        accessory_allowed=accessory_allowed,
        excluded_product_types=excluded_product_types,
        clean_search_query=clean_query,
    )
