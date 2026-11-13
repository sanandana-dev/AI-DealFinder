"""
Spec Extractor Service:
Extracts normalized product specifications from:
1. Structured catalog columns and JSON specifications (high confidence: 0.95).
2. Title & attribute regex pattern extraction (medium confidence: 0.65).
3. JSON-LD schema / metadata if available.

Adheres strictly to the Zero Hallucination Policy: missing attributes are NEVER invented.
"""

from __future__ import annotations

import json
import logging
import re
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional

from app import db

logger = logging.getLogger("dealfinder.spec_extractor")

# Regex compilation for fast matching
RE_BATTERY = re.compile(r"(\d{3,5})\s*mah\b", re.IGNORECASE)
RE_REFRESH_RATE = re.compile(r"\b(60|90|120|144|165|240|360)\s*hz\b", re.IGNORECASE)
RE_CAMERA_MP = re.compile(r"(\d{1,3})\s*mp\b", re.IGNORECASE)
RE_FRONT_CAM = re.compile(r"(\d{1,2})\s*mp\s*(?:front|selfie)\b", re.IGNORECASE)
RE_CHARGING_W = re.compile(r"(\d{2,3})\s*w(?:\s*(?:fast|supervooc|superdart|flash|dash|turbo|warp|pd))?\s*(?:charging|charger)?\b", re.IGNORECASE)
RE_SCREEN_INCHES = re.compile(r"(\d{1,2}(?:\.\d{1,2})?)\s*(?:inch(?:es)?|\"|″|'-inch)\b", re.IGNORECASE)
RE_5G = re.compile(r"\b5g\b", re.IGNORECASE)
RE_ANC = re.compile(r"\b(?:anc|active\s+noise\s+cancell(?:ation|ing))\b", re.IGNORECASE)
RE_ENERGY_STARS = re.compile(r"\b([1-5])\s*star\b", re.IGNORECASE)
RE_RAM_GB = re.compile(r"\b(\d{1,2})\s*gb\s*ram\b", re.IGNORECASE)
RE_STORAGE_GB = re.compile(r"\b(\d{2,4})\s*gb\s*(?:rom|storage|ssd|internal)?\b", re.IGNORECASE)
RE_STORAGE_TB = re.compile(r"\b([1-4])\s*tb\s*(?:ssd|hdd|storage|rom)?\b", re.IGNORECASE)
RE_DISPLAY_TYPE = re.compile(r"\b(amoled|super\s*amoled|dynamic\s*amoled|oled|liquid\s*retina|ips\s*lcd|ips|qled)\b", re.IGNORECASE)

RE_PROCESSOR = re.compile(
    r"\b("
    r"snapdragon\s*(?:\d+[\w\+]*(?:\s*gen\s*\d+)?)|"
    r"dimensity\s*\d+[\w\+]*|"
    r"apple\s*(?:a\d+(?:\s*pro|\s*bionic)?|m[1-4](?:\s*pro|\s*max|\s*ultra)?)|"
    r"intel\s*(?:core\s*)?(?:i[3579]|ultra\s*[579])(?:[-\s]*\w+)?|"
    r"amd\s*ryzen\s*[3579](?:[-\s]*\w+)?|"
    r"google\s*tensor(?:\s*g\d+)?"
    r")\b",
    re.IGNORECASE,
)


def extract_specs_from_product(product: Dict[str, Any]) -> List[Dict[str, Any]]:
    """
    Extracts all detectable specs from a product record (dict).
    Returns a list of spec dictionaries ready for insertion or scoring:
    [{"key": ..., "value": ..., "unit": ..., "confidence": ..., "source": ...}]
    """
    product_id = str(product.get("product_id") or product.get("variant_key") or "unknown")
    title = str(product.get("title") or product.get("canonical_title") or "")
    specs_dict: Dict[str, Dict[str, Any]] = {}

    # 1. Parse raw specifications JSON column if present
    raw_specs = product.get("specifications")
    if isinstance(raw_specs, str) and raw_specs.strip():
        try:
            parsed = json.loads(raw_specs)
            if isinstance(parsed, dict):
                for k, v in parsed.items():
                    if v is not None and str(v).strip():
                        norm_k = k.lower().strip().replace(" ", "_")
                        specs_dict[norm_k] = {
                            "product_id": product_id,
                            "spec_key": norm_k,
                            "spec_value": str(v).strip(),
                            "unit": None,
                            "confidence": 0.95,
                            "source": "catalog_specifications",
                        }
        except Exception:
            pass

    # 2. Ingest relational columns (high confidence: 0.95)
    column_mappings = [
        ("brand", product.get("brand"), None),
        ("model", product.get("model_number") or product.get("model"), None),
        ("storage", product.get("storage"), "GB"),
        ("ram", product.get("ram"), "GB"),
        ("color", product.get("color"), None),
        ("gpu", product.get("gpu"), None),
        ("cpu", product.get("cpu"), None),
        ("screen_size_inches", product.get("screen_size"), "inches"),
    ]

    for key, val, default_unit in column_mappings:
        if val is not None and str(val).strip() and str(val).strip().lower() != "none":
            sval = str(val).strip()
            # Normalize numeric units if embedded (e.g. '128GB' -> 128)
            num_match = re.search(r"^(\d+(?:\.\d+)?)\s*(?:gb|tb|inches|inch)?$", sval, re.IGNORECASE)
            unit = default_unit
            if num_match:
                sval = num_match.group(1)
            specs_dict[key] = {
                "product_id": product_id,
                "spec_key": key,
                "spec_value": sval,
                "unit": unit,
                "confidence": 0.95,
                "source": "catalog_column",
            }

    # 3. Regex title & text extraction (medium confidence: 0.65)
    # Only fill if not already provided with higher confidence
    search_corpus = f"{title} {product.get('description', '')}"

    # RAM
    if "ram" not in specs_dict:
        m = RE_RAM_GB.search(search_corpus)
        if m:
            specs_dict["ram"] = {
                "product_id": product_id,
                "spec_key": "ram",
                "spec_value": m.group(1),
                "unit": "GB",
                "confidence": 0.65,
                "source": "title_regex",
            }

    # Storage
    if "storage" not in specs_dict:
        m_tb = RE_STORAGE_TB.search(search_corpus)
        if m_tb:
            specs_dict["storage"] = {
                "product_id": product_id,
                "spec_key": "storage",
                "spec_value": str(int(m_tb.group(1)) * 1024),
                "unit": "GB",
                "confidence": 0.70,
                "source": "title_regex",
            }
        else:
            m_gb = RE_STORAGE_GB.search(search_corpus)
            if m_gb:
                specs_dict["storage"] = {
                    "product_id": product_id,
                    "spec_key": "storage",
                    "spec_value": m_gb.group(1),
                    "unit": "GB",
                    "confidence": 0.65,
                    "source": "title_regex",
                }

    # Battery mAh
    if "battery_mah" not in specs_dict:
        m = RE_BATTERY.search(search_corpus)
        if m:
            specs_dict["battery_mah"] = {
                "product_id": product_id,
                "spec_key": "battery_mah",
                "spec_value": m.group(1),
                "unit": "mAh",
                "confidence": 0.65,
                "source": "title_regex",
            }

    # Refresh Rate Hz
    if "refresh_rate_hz" not in specs_dict:
        m = RE_REFRESH_RATE.search(search_corpus)
        if m:
            specs_dict["refresh_rate_hz"] = {
                "product_id": product_id,
                "spec_key": "refresh_rate_hz",
                "spec_value": m.group(1),
                "unit": "Hz",
                "confidence": 0.65,
                "source": "title_regex",
            }

    # Camera MP
    if "camera_mp" not in specs_dict:
        m = RE_CAMERA_MP.search(search_corpus)
        if m:
            specs_dict["camera_mp"] = {
                "product_id": product_id,
                "spec_key": "camera_mp",
                "spec_value": m.group(1),
                "unit": "MP",
                "confidence": 0.65,
                "source": "title_regex",
            }

    # Front Camera MP
    if "front_camera_mp" not in specs_dict:
        m = RE_FRONT_CAM.search(search_corpus)
        if m:
            specs_dict["front_camera_mp"] = {
                "product_id": product_id,
                "spec_key": "front_camera_mp",
                "spec_value": m.group(1),
                "unit": "MP",
                "confidence": 0.70,
                "source": "title_regex",
            }

    # Fast Charging W
    if "fast_charging_w" not in specs_dict:
        m = RE_CHARGING_W.search(search_corpus)
        if m:
            specs_dict["fast_charging_w"] = {
                "product_id": product_id,
                "spec_key": "fast_charging_w",
                "spec_value": m.group(1),
                "unit": "W",
                "confidence": 0.65,
                "source": "title_regex",
            }

    # Screen Size Inches
    if "screen_size_inches" not in specs_dict:
        m = RE_SCREEN_INCHES.search(search_corpus)
        if m:
            specs_dict["screen_size_inches"] = {
                "product_id": product_id,
                "spec_key": "screen_size_inches",
                "spec_value": m.group(1),
                "unit": "inches",
                "confidence": 0.65,
                "source": "title_regex",
            }

    # 5G Support
    if "5g_support" not in specs_dict:
        if RE_5G.search(search_corpus):
            specs_dict["5g_support"] = {
                "product_id": product_id,
                "spec_key": "5g_support",
                "spec_value": "Yes",
                "unit": None,
                "confidence": 0.75,
                "source": "title_regex",
            }

    # Display Type
    if "display_type" not in specs_dict:
        m = RE_DISPLAY_TYPE.search(search_corpus)
        if m:
            specs_dict["display_type"] = {
                "product_id": product_id,
                "spec_key": "display_type",
                "spec_value": m.group(1).upper(),
                "unit": None,
                "confidence": 0.70,
                "source": "title_regex",
            }

    # ANC (Audio)
    if "anc" not in specs_dict:
        if RE_ANC.search(search_corpus):
            specs_dict["anc"] = {
                "product_id": product_id,
                "spec_key": "anc",
                "spec_value": "Yes",
                "unit": None,
                "confidence": 0.80,
                "source": "title_regex",
            }

    # Energy Rating Stars (Appliances)
    if "energy_rating_stars" not in specs_dict:
        m = RE_ENERGY_STARS.search(search_corpus)
        if m:
            specs_dict["energy_rating_stars"] = {
                "product_id": product_id,
                "spec_key": "energy_rating_stars",
                "spec_value": m.group(1),
                "unit": "Stars",
                "confidence": 0.70,
                "source": "title_regex",
            }

    # Processor
    if "processor" not in specs_dict and "cpu" not in specs_dict:
        m = RE_PROCESSOR.search(search_corpus)
        if m:
            specs_dict["processor"] = {
                "product_id": product_id,
                "spec_key": "processor",
                "spec_value": m.group(1).strip(),
                "unit": None,
                "confidence": 0.70,
                "source": "title_regex",
            }

    return list(specs_dict.values())


def extract_and_persist_specs(product: Dict[str, Any], persist: bool = True) -> Dict[str, Any]:
    """
    Extracts specs from a product record and optionally persists them into the SQLite product_specs table.
    Returns a normalized key-value dictionary of specs.
    """
    specs_list = extract_specs_from_product(product)
    product_id = str(product.get("product_id") or product.get("variant_key") or "unknown")

    if persist and specs_list:
        now_iso = datetime.now(timezone.utc).isoformat()
        for item in specs_list:
            try:
                db.upsert_product_spec(
                    product_id=product_id,
                    spec_key=item["spec_key"],
                    spec_value=str(item["spec_value"]),
                    unit=item.get("unit"),
                    source=item.get("source", "extracted"),
                    confidence=float(item.get("confidence", 0.8)),
                    extracted_at=now_iso,
                )
            except Exception as exc:
                logger.debug("[SPEC_EXTRACTOR] Error persisting spec %s: %s", item.get("spec_key"), exc)

    # Return key -> spec info
    return {item["spec_key"]: item for item in specs_list}


def get_product_specs_dict(product_id: str, fallback_product: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    """
    Retrieves stored specs for a product_id. If none exist and a fallback product record is provided,
    extracts, persists, and returns them immediately.
    """
    db_specs = db.get_product_specs(product_id)
    if db_specs:
        return {r["spec_key"]: r for r in db_specs}

    if fallback_product:
        return extract_and_persist_specs(fallback_product, persist=True)

    return {}

