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
    ("ai_ml", re.compile(r"\b(ai/ml|ai|ml|machine\s*learning|deep\s*learning|data\s*science|llm|llms)\b", re.I)),
    ("instagram_reels", re.compile(r"\b(insta|instagram|reels?|tiktok|shorts|youtube\s*shorts)\b", re.I)),
    ("video_creation", re.compile(r"\b(video\s*creation|making\s*(?:insta\s*)?videos?|video\s*making|vlog|vlogging|content\s*creation|recording|podcast|interview)\b", re.I)),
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


def extract_requirements(query: str, intent_dict: Optional[Dict[str, Any]] = None) -> ShoppingRequirements:
    """
    Extracts structured requirements from natural language shopping queries.
    Integrates AI intent dictionary when available from Qwen / AI Fallback pipeline.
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
    # Step A: Check if the user EXPLICITLY requested an accessory or bag
    product_type = "general"
    sub_category = parsed_intent.sub_category or parsed_intent.subcategory
    accessory_allowed = False
    excluded_product_types: List[str] = []

    _QUERY_LAPTOP_BAG_RE = re.compile(r"\b(?:laptop\s*(?:bags?|backpacks?|sleeves?|cases?|briefcases?|totes?)|backpacks?\s+for\s+laptops?|bags?\s+for\s+laptops?)\b", re.I)
    _QUERY_LAPTOP_STAND_RE = re.compile(r"\b(?:laptop\s*(?:stands?|risers?|tables?|desks?|trays?)|stands?\s+for\s+laptops?)\b", re.I)
    _QUERY_LAPTOP_COOLER_RE = re.compile(r"\b(?:laptop\s*(?:coolers?|cooling\s*pads?))\b", re.I)

    if _QUERY_LAPTOP_BAG_RE.search(lowered):
        product_type = "laptop_bag"
        accessory_allowed = True
    elif _QUERY_LAPTOP_STAND_RE.search(lowered):
        product_type = "laptop_stand"
        accessory_allowed = True
    elif _QUERY_LAPTOP_COOLER_RE.search(lowered):
        product_type = "laptop_cooler"
        accessory_allowed = True
    elif _QUERY_LENS_PROT_RE.search(lowered):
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
            "laptop_bag",
            "laptop_stand",
            "laptop_cooler",
            "laptop_accessory",
            "peripheral",
            "bag",
            "other_accessory",
        ]
        from ...taxonomy import _LAPTOP_NEGATIVE_RE
        if re.search(r"\b(mobile|phone|smartphone|iphone|galaxy|android|nord|redmi|realme|iqoo|poco|motorola|oneplus)\b", lowered):
            product_type = "smartphone"
            accessory_allowed = False
            excluded_product_types = all_accessories
        elif re.search(r"\b(laptop|notebook|ultrabook|macbook|pc|desktop)\b", lowered) and not _LAPTOP_NEGATIVE_RE.search(lowered):
            product_type = "laptop"
            accessory_allowed = False
            excluded_product_types = all_accessories
            if "gaming laptop" in lowered or "gaming notebook" in lowered:
                sub_category = "gaming_laptop"
            else:
                sub_category = "laptops"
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
        elif re.search(r"\b(mic|microphone|microphones|lavalier|collar\s*mic|wireless\s*mic|button\s*mic|condenser\s*mic)\b", lowered):
            product_type = "microphone"
            accessory_allowed = False
            sub_category = "microphones"

    # Explicit accessory filter check: only set if user explicitly requested/excluded accessories
    explicit_accessory_filter = None
    if re.search(r"\b(no\s*accessories|without\s*accessories|exclude\s*accessories|only\s*device)\b", lowered):
        explicit_accessory_filter = False
    elif re.search(r"\b(with\s*accessories|include\s*accessories|accessories\s*only|only\s*accessories)\b", lowered):
        explicit_accessory_filter = True

    # 3. Detect Primary Requirement & Use Cases
    # Search all use case patterns in text order of appearance
    use_case_patterns = [
        ("instagram_reels", re.compile(r"\b(insta|instagram|reels?|tiktok|shorts|youtube\s*shorts)\b", re.I)),
        ("video_creation", re.compile(r"\b(video\s*creation|making\s*(?:insta\s*)?videos?|video\s*making|vlog|vlogging|content\s*creation|recording|podcast|interview)\b", re.I)),
        ("camera", re.compile(r"\b(camera|photo|photography|portrait|(?:video(?![\s_-]*(?:editing|creation|making)))|clarity|megapixels?|mp|sensor)\b", re.I)),
        ("gaming", re.compile(r"\b(gaming|gamer|games|esports)\b", re.I)),
        ("battery", re.compile(r"\b(battery|battery\s*life|long\s*lasting|mah|backup)\b", re.I)),
        ("coding", re.compile(r"\b(coding|programming|developer|software|development)\b", re.I)),
        ("college", re.compile(r"\b(student|college|study|school|engineering)\b", re.I)),
        ("video_editing", re.compile(r"\b(video\s*editing|photo\s*editing|editing|creator|rendering)\b", re.I)),
        ("performance", re.compile(r"\b(speed|performance|fast|multitasking)\b", re.I)),
        ("travel", re.compile(r"\b(travel|portable|lightweight|slim)\b", re.I)),
        ("office", re.compile(r"\b(office|work|business|productivity)\b", re.I)),
    ]

    found_spans = []
    for uc_name, pat in use_case_patterns:
        m = pat.search(lowered)
        if m:
            found_spans.append((m.start(), uc_name))

    found_spans.sort(key=lambda x: x[0])
    use_cases = [uc for _, uc in found_spans]

    primary_requirement: Optional[str] = None
    requirements_dict: Dict[str, Any] = {}

    prio_match = re.search(
        r"\b(gaming|gamer|video\s*editing|coding|programming|camera|battery|performance|speed|budget)\s*(?:is\s*(?:my\s*)?(?:highest|top|#1|main|primary)\s*priority)\b",
        lowered,
    )
    if prio_match:
        matched_prio = prio_match.group(1).lower().strip()
        if "gaming" in matched_prio or "gamer" in matched_prio:
            primary_requirement = "gaming"
        elif "video" in matched_prio:
            primary_requirement = "video_editing"
        elif "coding" in matched_prio or "programming" in matched_prio:
            primary_requirement = "coding"
        elif "camera" in matched_prio:
            primary_requirement = "camera"
        elif "battery" in matched_prio:
            primary_requirement = "battery"
        elif "budget" in matched_prio:
            primary_requirement = "budget"
        else:
            primary_requirement = "performance"
        requirements_dict[primary_requirement] = {"priority": "critical"}
    elif len(use_cases) == 1:
        primary_requirement = use_cases[0]
        requirements_dict[primary_requirement] = {"priority": "high"}
    elif len(use_cases) > 1:
        # Multiple goals without explicit priority (e.g. "camera and gaming")
        # Give equal high priority without inventing an artificial ranking
        for uc in use_cases:
            requirements_dict[uc] = {"priority": "high"}

    if re.search(r"\b5g\b", lowered):
        requirements_dict["network"] = {"value": "5G", "priority": "high"}

    # 4. Required Specs
    required_specs = dict(parsed_base.key_specs)

    # Generic or dedicated GPU mentions
    if "gpu" not in required_specs and _GENERIC_GPU_KEYWORDS.search(lowered):
        required_specs["gpu"] = "dedicated"
    # Gaming use case requires dedicated GPU
    if "gaming" in use_cases and "gpu" not in required_specs:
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
    elif product_type in ("earbuds", "headphones", "microphone"):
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

    if product_type == "microphone":
        if brand_prefix:
            clean_terms.append(brand_prefix)
        clean_terms.append("wireless microphone for phone video reels")
    elif product_type == "smartphone":
        if brand_prefix and brand_prefix.lower() not in (parsed_base.clean_query or "").lower():
            clean_terms.append(brand_prefix)
        if parsed_base.clean_query and any(w in parsed_base.clean_query.lower() for w in ("iphone", "pixel", "galaxy", "nord", "redmi", "realme", "poco", "iqoo", "motorola", "oneplus", "s23", "s24", "15", "16")):
            clean_terms.append(parsed_base.clean_query)
        elif primary_requirement == "camera":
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
        if "gpu" in required_specs and required_specs["gpu"] != "dedicated":
            clean_terms.append(required_specs["gpu"])
        if "ram" in required_specs:
            clean_terms.append(required_specs["ram"])
        if "storage" in required_specs:
            clean_terms.append(str(required_specs["storage"]).replace(" ", ""))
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

    # Append key hardware specifications if helpful for targeted queries
    if product_type not in ("mobile_case", "camera_lens_protector", "screen_protector", "microphone"):
        if "gpu" in required_specs and required_specs["gpu"] != "dedicated":
            gpu_term = required_specs["gpu"]
            if gpu_term not in " ".join(clean_terms):
                clean_terms.append(gpu_term)
        if "ram" in required_specs and required_specs["ram"] not in " ".join(clean_terms):
            clean_terms.append(required_specs["ram"])
        if "storage" in required_specs and required_specs["storage"] not in " ".join(clean_terms):
            clean_terms.append(str(required_specs["storage"]).replace(" ", ""))

    # Determine effective budget ceiling for retail search queries
    b_max = parsed_base.budget_max or parsed_intent.max_price
    intent_keys = list(intent_dict.keys()) if intent_dict else None
    if intent_dict and isinstance(intent_dict, dict) and intent_dict.get("budget_max") is not None:
        b_max = intent_dict["budget_max"]
    
    if b_max and b_max > 0:
        budget_keyword = f"under {int(b_max)}"
        if not any(budget_keyword in t for t in clean_terms):
            clean_terms.append(budget_keyword)

    clean_query = " ".join(clean_terms).strip() or parsed_base.clean_query or raw_query

    # Remove repeated tokens while preserving order
    tokens = []
    seen = set()
    for tok in clean_query.split():
        norm_tok = tok.lower()
        if norm_tok not in seen:
            seen.add(norm_tok)
            tokens.append(tok)

    # Merge structured intent values if provided by Qwen / AI fallback chain
    intent_priority_order = []
    if intent_dict and isinstance(intent_dict, dict):
        if intent_dict.get("preferred_brands"):
            for pb in intent_dict["preferred_brands"]:
                if pb not in brand_prefs:
                    brand_prefs.append(pb)
        if intent_dict.get("budget_max") is not None:
            parsed_base.budget_max = intent_dict["budget_max"]
        if intent_dict.get("budget_min") is not None:
            parsed_base.budget_min = intent_dict["budget_min"]
        if intent_dict.get("category"):
            if intent_dict["category"].lower() in ("clothing", "apparel", "fashion"):
                category_str = "Fashion"
            else:
                category_str = intent_dict["category"]
            if not accessory_allowed:
                product_type = intent_dict["category"]
        if intent_dict.get("subcategory"):
            sub_category = intent_dict["subcategory"]
        if intent_dict.get("required_specs"):
            q_specs = intent_dict["required_specs"]
            if "ram_min_gb" in q_specs:
                required_specs["ram"] = f"{q_specs['ram_min_gb']}GB"
                parsed_intent.ram_min_gb = q_specs["ram_min_gb"]
            if "storage_min_gb" in q_specs:
                st = q_specs.get("storage_type", "SSD")
                required_specs["storage"] = f"{q_specs['storage_min_gb']}GB {st}"
                parsed_intent.storage_min_gb = q_specs["storage_min_gb"]
                parsed_intent.storage_type = st
            if "cpu" in q_specs:
                required_specs["cpu"] = str(q_specs["cpu"])
            if "gpu" in q_specs:
                required_specs["gpu"] = str(q_specs["gpu"])
        if intent_dict.get("use_cases"):
            for uc in intent_dict["use_cases"]:
                if uc not in use_cases:
                    use_cases.append(uc)
        if intent_dict.get("priority_order"):
            intent_priority_order = intent_dict["priority_order"]
            if intent_priority_order and isinstance(intent_priority_order, list):
                prio_first = str(intent_priority_order[0]).lower().strip()
                if "gaming" in prio_first:
                    primary_requirement = "gaming"
                elif "video" in prio_first:
                    primary_requirement = "video_editing"
                elif "coding" in prio_first:
                    primary_requirement = "coding"
                elif prio_first in ("camera", "battery", "performance", "budget"):
                    primary_requirement = prio_first
        if intent_dict.get("explicit_requirements"):
            preferences.extend(intent_dict["explicit_requirements"])

    if re.search(r"\b(budget\s*friendly|budget\s*pick|cheap|affordable|low\s*cost|value\s*for\s*money|economical)\b", lowered):
        if "value" not in preferences:
            preferences.append("value")
        if "budget_friendly" not in preferences:
            preferences.append("budget_friendly")

    clean_query = " ".join(tokens)

    final_use_cases = list(use_cases)
    if parsed_intent.use_case:
        for uc in parsed_intent.use_case:
            if uc not in final_use_cases:
                final_use_cases.append(uc)

    return ShoppingRequirements(
        intent="purchase",
        product_type=product_type,
        category=category_str,
        sub_category=sub_category,
        category_confidence=parsed_intent.category_confidence,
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
        ram_min_gb=parsed_intent.ram_min_gb,
        storage_min_gb=parsed_intent.storage_min_gb,
        storage_type=parsed_intent.storage_type,
        use_case=final_use_cases,
        priority_order=intent_priority_order,
        preferences=preferences,
        brand_preferences=brand_prefs,
        accessory_allowed=accessory_allowed,
        explicit_accessory_filter=explicit_accessory_filter,
        excluded_product_types=excluded_product_types,
        clean_search_query=clean_query or parsed_intent.clean_query or raw_query,
    )
