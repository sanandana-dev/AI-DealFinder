"""
Natural Language Requirement Extractor for Ask DealFinder.
Deconstructs conversational shopping requests into structured budgets, categories,
hardware specifications, use cases, and clean scraper queries.
"""
from __future__ import annotations

import re
from typing import Dict, List, Optional, Tuple

from ...search.intent_parser import parse_shopping_query_rule_based
from .models import ShoppingRequirements

# Additional conversational use-case patterns
_ADDITIONAL_USE_CASES = [
    ("gaming", re.compile(r"\b(gaming|gamer|games|esports)\b", re.I)),
    ("coding", re.compile(r"\b(coding|programming|developer|software|code)\b", re.I)),
    ("ai_ml", re.compile(r"\b(ai/ml|ai|ml|machine\s*learning|deep\s*learning|data\s*science)\b", re.I)),
    ("camera", re.compile(r"\b(camera|photo|photography|portrait|video)\b", re.I)),
    ("battery", re.compile(r"\b(battery|battery\s*life|long\s*lasting)\b", re.I)),
    ("display", re.compile(r"\b(display|screen|oled|amoled|120hz|refresh\s*rate)\b", re.I)),
    ("editing", re.compile(r"\b(video\s*editing|photo\s*editing|rendering|creator)\b", re.I)),
    ("student", re.compile(r"\b(student|college|study|school)\b", re.I)),
    ("office", re.compile(r"\b(office|work|productivity|business)\b", re.I)),
    ("lightweight", re.compile(r"\b(lightweight|slim|portable|thin)\b", re.I)),
]

_GENERIC_GPU_KEYWORDS = re.compile(r"\b(dedicated\s*gpu|dedicated\s*graphics|discrete\s*gpu|gpu|graphics\s*card)\b", re.I)


def extract_requirements(query: str) -> ShoppingRequirements:
    """
    Extracts structured requirements from natural language shopping queries.
    """
    raw_query = (query or "").strip()
    parsed_base = parse_shopping_query_rule_based(raw_query)

    lowered = raw_query.lower()

    # 1. Use cases
    use_cases = []
    if parsed_base.primary_use_case:
        use_cases.append(parsed_base.primary_use_case)

    for uc_name, uc_re in _ADDITIONAL_USE_CASES:
        if uc_re.search(lowered) and uc_name not in use_cases:
            use_cases.append(uc_name)

    # 2. Required Specs
    required_specs = dict(parsed_base.key_specs)

    # Generic or dedicated GPU mentions
    if "gpu" not in required_specs and _GENERIC_GPU_KEYWORDS.search(lowered):
        required_specs["gpu"] = "dedicated"

    # Camera / Battery / 5G features as specs
    if "camera" in use_cases and "camera" not in required_specs:
        required_specs["camera"] = "good"
    if "battery" in use_cases and "battery" not in required_specs:
        required_specs["battery"] = "long_life"

    # 3. Preferences list
    preferences = []
    for spec_k, spec_v in required_specs.items():
        preferences.append(f"{spec_k}:{spec_v}")
    for uc in use_cases:
        if uc not in preferences:
            preferences.append(uc)

    # 4. Synthesize clean search query for retailer scrapers
    clean_terms = []
    # Include primary use case or category
    if "gaming" in use_cases and parsed_base.category in ("Laptops & PCs", "Laptops", None):
        clean_terms.append("gaming laptop")
    elif parsed_base.clean_query:
        clean_terms.append(parsed_base.clean_query)
    elif parsed_base.category:
        clean_terms.append(parsed_base.category)

    # Append key hardware specifications if helpful for store query
    if "gpu" in required_specs and required_specs["gpu"] != "dedicated":
        clean_terms.append(required_specs["gpu"])
    if "ram" in required_specs and required_specs["ram"] not in " ".join(clean_terms):
        clean_terms.append(required_specs["ram"])

    # Fallback to base clean_query if empty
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

    category_str = parsed_base.category or "Electronics"
    if "laptop" in lowered and "laptop" not in category_str.lower():
        category_str = "laptop"
    elif ("phone" in lowered or "mobile" in lowered) and "mobile" not in category_str.lower():
        category_str = "smartphone"

    return ShoppingRequirements(
        category=category_str,
        budget_max=parsed_base.budget_max,
        budget_min=parsed_base.budget_min,
        currency="INR",
        required_specs=required_specs,
        use_case=use_cases,
        preferences=preferences,
        clean_search_query=clean_query,
    )
