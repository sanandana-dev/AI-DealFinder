"""
AI Query Decomposition & Intent Extraction Module for DealFinder.

Extracts structured shopping intent, sanitized keywords, category classifications,
budget constraints (min/max), hardware technical specifications, and primary use cases
from natural language e-commerce search queries.
"""
from __future__ import annotations

import json
import logging
import os
import re
from typing import Any, Dict, List, Optional
from pydantic import BaseModel, Field

from ..common.taxonomy import detect_category_from_text, TAXONOMY
from ..normalize import (
    normalize_brand,
    normalize_gpu,
    normalize_ram,
    normalize_storage,
    normalize_screen,
)
from ..config import settings

logger = logging.getLogger("dealfinder.search.intent_parser")


class ParsedShoppingIntent(BaseModel):
    """
    Structured shopping intent extracted from a natural language user query.
    """
    clean_query: str
    category: Optional[str] = None
    budget_max: Optional[float] = None
    budget_min: Optional[float] = None
    key_specs: Dict[str, str] = Field(default_factory=dict)
    primary_use_case: Optional[str] = None


# ---------------------------------------------------------------------------
# Budget Extraction Regexes
# ---------------------------------------------------------------------------

# Between X and Y / X to Y / X - Y
_RANGE_BUDGET_RE = re.compile(
    r"\b(?:between\s+)?(?:rs\.?|inr|₹)?\s*(\d+(?:,\d+)*(?:\.\d+)?)\s*(k|lakh|lac)?\s*(?:and|to|-)\s*(?:rs\.?|inr|₹)?\s*(\d+(?:,\d+)*(?:\.\d+)?)\s*(k|lakh|lac)?\b",
    re.IGNORECASE,
)

# Under / Below / Less than / <= / within / sub / max / budget is / upto
_UNDER_BUDGET_RE = re.compile(
    r"\b(?:under|below|less\s+than|within|upto|up\s+to|budget\s+is|budget\s*[:=]|budget\s+of|budget|sub|max|around|approx|approx\.)\s*(?:rs\.?|inr|₹)?\s*(\d+(?:,\d+)*(?:\.\d+)?)\s*(k|lakh|lac)?\s*(?:rs\.?|inr|₹|rupees)?\b",
    re.IGNORECASE,
)

# Reverse budget expression: "25000 rs budget", "25k budget"
_REVERSE_BUDGET_RE = re.compile(
    r"\b(?:rs\.?|inr|₹)?\s*(\d+(?:,\d+)*(?:\.\d+)?)\s*(k|lakh|lac)?\s*(?:rs\.?|inr|₹|rupees)?\s+budget\b",
    re.IGNORECASE,
)

# Above / Over / Greater than / >= / from / min
_ABOVE_BUDGET_RE = re.compile(
    r"\b(?:above|over|greater\s+than|from|min|>=?)\s*(?:rs\.?|inr|₹)?\s*(\d+(?:,\d+)*(?:\.\d+)?)\s*(k|lakh|lac)?\s*(?:rs\.?|inr|₹|rupees)?\b",
    re.IGNORECASE,
)

# Units and suffixes that indicate an age, duration, dimension, or spec rather than price
_NON_BUDGET_UNITS = re.compile(
    r"^\s*(?:years?|yrs?|yr|y|months?|m|days?|hours?|hrs?|am|pm|cm|mm|inches?|inch|\"|old|standard|std|class|grade|gen|generation)\b",
    re.IGNORECASE,
)

# ---------------------------------------------------------------------------
# Key Specs Regexes
# ---------------------------------------------------------------------------
_GPU_RE = re.compile(r"\b(rtx\s*\d{4}(?:\s*ti)?|gtx\s*\d{4}(?:\s*ti)?|radeon\s*\w+|iris\s*xe|arc\s*a\d{3})\b", re.IGNORECASE)
_RAM_RE = re.compile(r"\b(\d{1,3})\s*gb\s*(?:ram)?\b", re.IGNORECASE)
_STORAGE_RE = re.compile(r"\b(\d{1,4})\s*(gb|tb)\s*(?:ssd|hdd|storage|rom)?\b", re.IGNORECASE)
_NETWORK_RE = re.compile(r"\b(5g|4g|lte|wi-?fi|bluetooth)\b", re.IGNORECASE)
_CPU_RE = re.compile(r"\b(i[3579]-?\d{4,5}[a-z]*|core\s*i[3579]|ryzen\s*[3579]|m[1234](?:\s*(?:pro|max|ultra))?)\b", re.IGNORECASE)

# ---------------------------------------------------------------------------
# Use Cases
# ---------------------------------------------------------------------------
_USE_CASE_MAP = [
    ("gaming", re.compile(r"\b(gaming|gamer|esports|games)\b", re.IGNORECASE)),
    ("coding", re.compile(r"\b(coding|programming|developer|software|development)\b", re.IGNORECASE)),
    ("battery_life", re.compile(r"\b(battery\s*life|battery|long\s*battery)\b", re.IGNORECASE)),
    ("student", re.compile(r"\b(student|college|study|school)\b", re.IGNORECASE)),
    ("editing", re.compile(r"\b(video\s*editing|photo\s*editing|editing|creator|rendering)\b", re.IGNORECASE)),
    ("office", re.compile(r"\b(office|work|business|productivity)\b", re.IGNORECASE)),
    ("travel", re.compile(r"\b(travel|portable|lightweight|slim)\b", re.IGNORECASE)),
]


def _parse_amount(num_str: str, unit: Optional[str]) -> float:
    """Parse numeric amount with optional k / lakh multipliers."""
    val = float(num_str.replace(",", "").strip())
    if unit:
        u = unit.lower().strip()
        if u == "k":
            val *= 1000.0
        elif u in ("lakh", "lac"):
            val *= 100000.0
    return val


def detect_taxonomy_category(text: str) -> Optional[str]:
    """
    Detect product category from text, prioritizing specific subcategory names
    (e.g., 'Laptops & PCs', 'Mobiles', 'Audio') then primary category names.
    """
    lowered = text.lower()

    # Direct keyword-to-subcategory mapping for precise classification
    if re.search(r"\b(laptop|macbook|ultrabook|notebook|pc|desktop)\b", lowered):
        return "Laptops & PCs"
    if re.search(r"\b(phone|mobile|smartphone|iphone|galaxy)\b", lowered):
        return "Mobiles"
    if re.search(r"\b(headphone|earphone|earbuds|wh-?1000\w*|wf-?1000\w*|airpods\w*|soundbar|speaker)\b", lowered):
        return "Audio"
    if re.search(r"\b(tv|television|monitor|oled|qled)\b", lowered):
        return "TVs & Displays"
    if re.search(r"\b(tablet|ipad|tab)\b", lowered):
        return "Tablets"
    if re.search(r"\b(smartwatch|watch|fitness tracker)\b", lowered):
        return "Smartwatches"
    if re.search(r"\b(console|playstation|ps5|ps4|xbox|nintendo)\b", lowered):
        return "Gaming"

    # Search taxonomy subcategories
    for cat_slug, cat_data in TAXONOMY.items():
        for sub in cat_data.get("subcategories", []):
            if sub["name"].lower() in lowered or sub["slug"] in lowered:
                return sub["name"]
            for kw in sub.get("keywords", []):
                if re.search(rf"\b{re.escape(kw)}s?\b", lowered):
                    return sub["name"]

    # Fallback to primary category name
    primary = detect_category_from_text(text)
    if primary and primary in TAXONOMY:
        return TAXONOMY[primary]["name"]

    return None


def parse_shopping_query_rule_based(raw_query: str) -> ParsedShoppingIntent:
    """
    Deterministic rule-based query parser that extracts:
    - Clean search terms for scrapers (strips budget phrases)
    - Budget minimum and maximum
    - Technical specifications (GPU, RAM, storage, CPU, 5G)
    - Product category
    - Primary use case
    """
    query = raw_query.strip()
    clean = query

    budget_min: Optional[float] = None
    budget_max: Optional[float] = None

    # 1. Check Range Budget (e.g., "between 40k and 60k", "40000 - 60000")
    for m_range in _RANGE_BUDGET_RE.finditer(clean):
        tail = clean[m_range.end():]
        if _NON_BUDGET_UNITS.match(tail):
            continue  # Age or dimension, not budget
        full_match = m_range.group(0).lower()
        has_currency = any(c in full_match for c in ("rs", "inr", "₹", "k", "lakh", "lac", "between"))
        try:
            val1 = float(m_range.group(1).replace(",", ""))
            val2 = float(m_range.group(3).replace(",", ""))
        except (ValueError, TypeError):
            continue
        # If no currency marker, reject small numbers (< 100) or things without price context
        if not has_currency and (val1 < 100 or val2 < 100):
            continue
        budget_min = _parse_amount(m_range.group(1), m_range.group(2))
        budget_max = _parse_amount(m_range.group(3), m_range.group(4))
        clean = clean[:m_range.start()] + " " + clean[m_range.end():]
        break

    # 2. Check Under / Max Budget (e.g., "under 60000", "under 60k", "budget is 25000 rs")
    for m_under in _UNDER_BUDGET_RE.finditer(clean):
        tail = clean[m_under.end():]
        if _NON_BUDGET_UNITS.match(tail):
            continue  # e.g., "under 10 years" is age, not budget!
        full_match = m_under.group(0).lower()
        has_currency = any(c in full_match for c in ("rs", "inr", "₹", "k", "lakh", "lac", "rupees", "budget"))
        try:
            val = float(m_under.group(1).replace(",", ""))
        except (ValueError, TypeError):
            continue
        if not has_currency and val < 100:
            continue
        budget_max = _parse_amount(m_under.group(1), m_under.group(2))
        clean = clean[:m_under.start()] + " " + clean[m_under.end():]
        break

    # 2b. Check Reverse Budget (e.g., "25000 rs budget", "25k budget")
    m_rev = _REVERSE_BUDGET_RE.search(clean)
    if m_rev and budget_max is None:
        budget_max = _parse_amount(m_rev.group(1), m_rev.group(2))
        clean = clean[:m_rev.start()] + " " + clean[m_rev.end():]

    # 3. Check Above / Min Budget (e.g., "above 20000", "above 20k")
    for m_above in _ABOVE_BUDGET_RE.finditer(clean):
        tail = clean[m_above.end():]
        if _NON_BUDGET_UNITS.match(tail):
            continue
        full_match = m_above.group(0).lower()
        has_currency = any(c in full_match for c in ("rs", "inr", "₹", "k", "lakh", "lac", "rupees", "budget", "min", "above", "over"))
        try:
            val = float(m_above.group(1).replace(",", ""))
        except (ValueError, TypeError):
            continue
        if not has_currency and val < 100:
            continue
        budget_min = _parse_amount(m_above.group(1), m_above.group(2))
        clean = clean[:m_above.start()] + " " + clean[m_above.end():]
        break

    # Sanitize clean query
    clean = re.sub(r"\s+", " ", clean).strip()
    # Strip lingering trailing prepositions if budget was at the end
    clean = re.sub(r"\s+(?:for|with|in|under|below|between|from|around|my|is)$", "", clean, flags=re.IGNORECASE).strip()

    # If all tokens were stripped, preserve original query
    if not clean:
        clean = query

    # 4. Extract Category
    category = detect_taxonomy_category(raw_query)

    # 5. Extract Key Specs
    key_specs: Dict[str, str] = {}

    m_gpu = _GPU_RE.search(raw_query)
    if m_gpu:
        normalized_gpu = re.sub(r"\s+", " ", m_gpu.group(1).upper()).strip()
        key_specs["gpu"] = normalized_gpu

    # Explicit RAM (e.g., "16GB RAM" or "16 GB RAM")
    m_ram_explicit = re.search(r"\b(\d{1,3})\s*gb\s*ram\b", raw_query, re.IGNORECASE)
    # Explicit Storage (e.g., "512GB SSD", "1TB HDD", "256GB ROM")
    m_storage_explicit = re.search(r"\b(\d{1,4})\s*(gb|tb)\s*(?:ssd|hdd|storage|rom)\b", raw_query, re.IGNORECASE)
    m_tb = re.search(r"\b(\d{1,2})\s*tb\b", raw_query, re.IGNORECASE)

    ram_val = None
    storage_val = None

    if m_ram_explicit:
        ram_val = f"{m_ram_explicit.group(1)}GB"
    if m_storage_explicit:
        storage_val = f"{m_storage_explicit.group(1)}{m_storage_explicit.group(2).upper()}"
    elif m_tb:
        storage_val = f"{m_tb.group(1)}TB"

    # Find all capacity mentions to handle cases like "16GB 512GB"
    all_capacities = []
    for m in re.finditer(r"\b(\d{1,4})\s*(gb|tb)\b", raw_query, re.IGNORECASE):
        if m_ram_explicit and m.start() >= m_ram_explicit.start() and m.end() <= m_ram_explicit.end():
            continue
        if m_storage_explicit and m.start() >= m_storage_explicit.start() and m.end() <= m_storage_explicit.end():
            continue
        val_int = int(m.group(1))
        unit = m.group(2).upper()
        all_capacities.append((val_int, unit))

    for val_int, unit in all_capacities:
        if unit == "TB" and not storage_val:
            storage_val = f"{val_int}TB"
        elif unit == "GB":
            if not ram_val and val_int in (4, 6, 8, 12, 16, 24, 32, 64):
                ram_val = f"{val_int}GB"
            elif not storage_val and (val_int in (128, 256, 512, 1024, 2048) or val_int > 64):
                storage_val = f"{val_int}GB"
            elif not ram_val:
                ram_val = f"{val_int}GB"
            elif not storage_val:
                storage_val = f"{val_int}GB"

    if ram_val:
        key_specs["ram"] = ram_val
    if storage_val:
        key_specs["storage"] = storage_val

    m_net = _NETWORK_RE.search(raw_query)
    if m_net:
        key_specs["network"] = m_net.group(1).upper()

    m_cpu = _CPU_RE.search(raw_query)
    if m_cpu:
        key_specs["cpu"] = m_cpu.group(1).title()

    # 6. Extract Primary Use Case
    primary_use_case: Optional[str] = None
    for use_case_name, use_case_re in _USE_CASE_MAP:
        if use_case_re.search(raw_query):
            primary_use_case = use_case_name
            break

    return ParsedShoppingIntent(
        clean_query=clean,
        category=category,
        budget_max=budget_max,
        budget_min=budget_min,
        key_specs=key_specs,
        primary_use_case=primary_use_case,
    )


async def _parse_with_llm(raw_query: str) -> Optional[ParsedShoppingIntent]:
    """
    Optional LLM-assisted query extractor branch.
    Uses verified ultra-fast Groq or OpenRouter free models for query understanding (zero OpenAI).
    """
    if os.environ.get("AI_INTENT_EXTRACTION_ENABLED", "true").lower() not in ("true", "1", "yes"):
        return None

    groq_key = os.environ.get("GROQ_API_KEY", "").strip()
    openrouter_key = os.environ.get("OPENROUTER_API_KEY", "").strip()
    gemini_key = os.environ.get("GEMINI_API_KEY", "").strip()

    if not (groq_key or openrouter_key or gemini_key):
        return None

    try:
        import httpx
        system_prompt = (
            "You are an e-commerce query parser. Given a user shopping query, return a JSON object with:\n"
            "clean_query: sanitized product search keywords for store scrapers without conversational budget words\n"
            "category: detected category name (e.g. 'Laptops & PCs', 'Mobiles', 'Audio')\n"
            "budget_max: float or null\n"
            "budget_min: float or null\n"
            "key_specs: object of technical requirements (e.g. {'gpu': 'RTX 4060'})\n"
            "primary_use_case: string or null ('gaming', 'coding', 'student', etc.)"
        )
        endpoint = None
        headers = {}
        model_name = ""

        if groq_key:
            endpoint = "https://api.groq.com/openai/v1/chat/completions"
            headers = {"Authorization": f"Bearer {groq_key}"}
            model_name = "meta-llama/llama-4-scout-17b-16e-instruct"
        elif openrouter_key:
            endpoint = "https://openrouter.ai/api/v1/chat/completions"
            headers = {"Authorization": f"Bearer {openrouter_key}", "HTTP-Referer": "https://dealfinder.local"}
            model_name = "openrouter/free"
        elif gemini_key:
            endpoint = "https://generativelanguage.googleapis.com/v1beta/openai/chat/completions"
            headers = {"Authorization": f"Bearer {gemini_key}"}
            model_name = "gemini-2.5-flash"

        if endpoint:
            async with httpx.AsyncClient(timeout=2.0) as client:
                res = await client.post(
                    endpoint,
                    headers=headers,
                    json={
                        "model": model_name,
                        "messages": [
                            {"role": "system", "content": system_prompt},
                            {"role": "user", "content": raw_query},
                        ],
                        "response_format": {"type": "json_object"},
                        "temperature": 0.0,
                    },
                )
                if res.status_code == 200:
                    data = res.json()["choices"][0]["message"]["content"]
                    parsed = json.loads(data)
                    return ParsedShoppingIntent(
                        clean_query=parsed.get("clean_query") or raw_query,
                        category=parsed.get("category"),
                        budget_max=parsed.get("budget_max"),
                        budget_min=parsed.get("budget_min"),
                        key_specs=parsed.get("key_specs") or {},
                        primary_use_case=parsed.get("primary_use_case"),
                    )
    except Exception as e:
        logger.debug("[IntentParser] LLM extraction fallback to rule-based: %s", e)

    return None


async def parse_shopping_query(raw_query: str) -> ParsedShoppingIntent:
    """
    Main entry point for shopping query decomposition.
    Attempts LLM-assisted extraction if configured; falls back reliably
    and instantly to deterministic regex rules.
    """
    if not raw_query or not raw_query.strip():
        return ParsedShoppingIntent(clean_query="")

    # 1. Attempt LLM if enabled & configured
    llm_result = await _parse_with_llm(raw_query)
    if llm_result is not None:
        return llm_result

    # 2. Deterministic rule-based extraction (0ms latency, 100% reliable)
    return parse_shopping_query_rule_based(raw_query)
