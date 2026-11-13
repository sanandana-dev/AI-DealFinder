"""
Deterministic mandatory-requirement parsing and evaluation.

This module is the single source of truth for deciding whether a product's
specifications satisfy a user's *mandatory* requirements (RAM, storage, CPU,
GPU, display, refresh rate, OS, budget, ...).

Design rules (non-negotiable):
  * Pure, deterministic, side-effect free. No LLM, no network, no randomness.
  * Three-valued outcomes per field:
        VIOLATED   - requirement exists, product spec is known, spec < requirement
        PASS       - requirement exists, product spec is known, spec >= requirement
        UNVERIFIED - requirement exists, product spec is missing/unknown
  * Missing data is NEVER treated as a pass (no false positives).
  * Unknown data is NEVER treated as a failure (no false negatives).
  * Specs are read only from the exact product/variant record supplied -
    sibling SKUs and parent-family attributes are never consulted.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any, Dict, Iterable, List, Optional

STATUS_PASS = "PASS"
STATUS_VIOLATED = "VIOLATED"
STATUS_UNVERIFIED = "UNVERIFIED"

OVERALL_VERIFIED = "VERIFIED"
OVERALL_PARTIALLY_VERIFIED = "PARTIALLY_VERIFIED"
OVERALL_UNVERIFIED = "UNVERIFIED"
OVERALL_INSUFFICIENT_DATA = "INSUFFICIENT_DATA"

COMPLIANCE_PASS = "PASS"
COMPLIANCE_FAIL = "FAIL"
COMPLIANCE_INSUFFICIENT_DATA = "INSUFFICIENT_DATA"
COMPLIANCE_NO_REQUIREMENTS = "NO_REQUIREMENTS"

_SIZE_RE = re.compile(r"(\d+(?:\.\d+)?)\s*(tb|gb|mb|kb|t|g|m|b)?", re.I)
_RAM_RE = re.compile(r"(\d+(?:\.\d+)?)\s*gb", re.I)
_HZ_RE = re.compile(r"(\d+(?:\.\d+)?)\s*(hz|kz|khz|mhz|ghz)", re.I)
_INCH_RE = re.compile(r"(\d+(?:\.\d+)?)\s*(?:\"|inch|in\b)", re.I)

_UNIT_TO_GB = {
    "tb": 1024.0,
    "t": 1024.0,
    "gb": 1.0,
    "g": 1.0,
    "mb": 1.0 / 1024.0,
    "kb": 1.0 / (1024.0 * 1024.0),
    "b": 1.0 / (1024.0 * 1024.0 * 1024.0),
    "m": 1.0 / 1024.0,
}

# Known RAM capacities so a bare "8GB" token in a title is not mistaken for storage.
_KNOWN_RAM_GB = {2, 3, 4, 6, 8, 12, 16, 24, 32, 48, 64, 96, 128}

_STORAGE_HINT = re.compile(
    r"\b(ssd|hdd|nvme|emmc|rom|storage|hard\s*disk|drive)\b", re.I
)
_RAM_HINT = re.compile(r"\b(ram|lpddr\d*|ddr\d*|memory)\b", re.I)


def parse_size_gb(value: Any) -> Optional[float]:
    """Parse a storage-ish value ("512GB SSD", "1 TB", 512, "512") into GB."""
    if value is None:
        return None
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return float(value)
    text = str(value).strip()
    if not text:
        return None
    m = _SIZE_RE.search(text)
    if not m:
        return None
    try:
        num = float(m.group(1))
    except (TypeError, ValueError):
        return None
    unit = (m.group(2) or "").lower()
    if unit in _UNIT_TO_GB:
        return num * _UNIT_TO_GB[unit]
    return num


def parse_ram_gb(value: Any) -> Optional[float]:
    """Parse a RAM value ("16GB", "16 GB DDR5", 16) into GB."""
    if value is None:
        return None
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return float(value)
    text = str(value).strip()
    if not text:
        return None
    m = _RAM_RE.search(text)
    if m:
        try:
            return float(m.group(1))
        except (TypeError, ValueError):
            return None
    m2 = re.search(r"(\d+(?:\.\d+)?)", text)
    if m2:
        try:
            return float(m2.group(1))
        except (TypeError, ValueError):
            return None
    return None


def parse_refresh_hz(value: Any) -> Optional[float]:
    """Parse a refresh rate ("144Hz", "144 hz", 144) into Hz."""
    if value is None:
        return None
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return float(value)
    m = _HZ_RE.search(str(value))
    if not m:
        return None
    try:
        num = float(m.group(1))
    except (TypeError, ValueError):
        return None
    unit = (m.group(2) or "").lower()
    if unit in ("khz", "kz"):
        return num * 1000.0
    if unit == "mhz":
        return num * 1_000_000.0
    if unit == "ghz":
        return num * 1_000_000_000.0
    return num


def parse_inches(value: Any) -> Optional[float]:
    """Parse a display size ("15.6\"", "15.6 inch", 15.6) into inches."""
    if value is None:
        return None
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return float(value)
    m = _INCH_RE.search(str(value))
    if m:
        try:
            return float(m.group(1))
        except (TypeError, ValueError):
            return None
    try:
        return float(str(value).strip())
    except (TypeError, ValueError):
        return None


def extract_ram_from_text(text: str) -> Optional[float]:
    """Best-effort RAM extraction from free text (title + spec blob)."""
    if not text:
        return None
    lowered = text.lower()
    for m in re.finditer(r"(\d+)\s*gb\s*(?:lpddr\d*|ddr\d*|ram|memory)", lowered):
        return float(m.group(1))
    for m in re.finditer(r"(?:ram|memory)\s*(?:of\s*)?(\d+)\s*gb", lowered):
        return float(m.group(1))
    candidates: List[float] = []
    for m in re.finditer(r"\b(\d+)\s*gb\b", lowered):
        after = lowered[m.end():m.end() + 20]
        if _STORAGE_HINT.match(after.strip()) or re.match(
            r"^\s*(?:ssd|hdd|storage|rom|emmc|nvme|card)\b", after
        ):
            continue
        val = float(m.group(1))
        if val in _KNOWN_RAM_GB:
            # Prefer a token that is explicitly RAM-flavoured; otherwise keep as candidate.
            prefix = lowered[max(0, m.start() - 12):m.start()]
            if _RAM_HINT.search(prefix):
                return val
            candidates.append(val)
    if candidates:
        return max(candidates)
    return None


def extract_storage_from_text(text: str) -> Optional[float]:
    """Best-effort storage capacity extraction (GB) from free text."""
    if not text:
        return None
    lowered = text.lower()
    best: Optional[float] = None
    for m in re.finditer(r"(\d+(?:\.\d+)?)\s*(tb|gb)\s*(?:ssd|hdd|nvme|emmc|storage|rom|drive)?", lowered):
        unit = m.group(2).lower()
        after = lowered[m.end():m.end() + 16]
        before = lowered[max(0, m.start() - 16):m.start()]
        if _RAM_HINT.search(after) or _RAM_HINT.search(before):
            continue
        try:
            num = float(m.group(1))
        except (TypeError, ValueError):
            continue
        gb = num * (1024.0 if unit == "tb" else 1.0)
        if best is None or gb > best:
            best = gb
    return best


@dataclass
class FieldEvaluation:
    field: str
    requirement: Any
    found: Any
    status: str
    detail: str = ""

    def as_dict(self) -> Dict[str, Any]:
        return {
            "field": self.field,
            "requirement": self.requirement,
            "found": self.found,
            "status": self.status,
            "detail": self.detail,
        }


@dataclass
class RequirementEvaluation:
    fields: List[FieldEvaluation] = field(default_factory=list)
    violations: List[str] = field(default_factory=list)
    unverified: List[str] = field(default_factory=list)
    overall_status: str = OVERALL_INSUFFICIENT_DATA
    compliance_status: str = COMPLIANCE_NO_REQUIREMENTS
    eligible: bool = True

    @property
    def ineligible_for_recommendation(self) -> bool:
        return not self.eligible

    def as_dict(self) -> Dict[str, Any]:
        return {
            "fields": [f.as_dict() for f in self.fields],
            "violations": list(self.violations),
            "unverified": list(self.unverified),
            "overall_status": self.overall_status,
            "compliance_status": self.compliance_status,
            "eligible": self.eligible,
            "ineligible_for_recommendation": not self.eligible,
        }


def _norm_key(key: str) -> str:
    return re.sub(r"[^a-z0-9]+", "_", str(key).strip().lower()).strip("_")


# Canonical requirement aliases -> internal field name
_FIELD_ALIASES = {
    "ram": "ram_min_gb",
    "ram_min": "ram_min_gb",
    "ram_min_gb": "ram_min_gb",
    "memory": "ram_min_gb",
    "storage": "storage_min_gb",
    "storage_min": "storage_min_gb",
    "storage_min_gb": "storage_min_gb",
    "ssd": "storage_min_gb",
    "hdd": "storage_min_gb",
    "disk": "storage_min_gb",
    "gpu": "gpu",
    "graphics": "gpu",
    "cpu": "cpu",
    "processor": "cpu",
    "display": "screen_size_min_in",
    "screen": "screen_size_min_in",
    "screen_size": "screen_size_min_in",
    "screen_size_min_in": "screen_size_min_in",
    "refresh_rate": "refresh_rate_min_hz",
    "refresh_rate_min_hz": "refresh_rate_min_hz",
    "hz": "refresh_rate_min_hz",
    "os": "os",
    "operating_system": "os",
    "max_budget": "max_budget",
    "budget": "max_budget",
    "max_price": "max_budget",
    "min_budget": "min_budget",
    "min_price": "min_budget",
    "brand": "brand",
    "storage_type": "storage_type",
}


# Requirement values that only assert "some dedicated GPU exists".
_DEDICATED_GPU_TOKENS = {
    "dedicated", "discrete", "dedicated_gpu", "dedicated_graphics",
    "discrete_gpu", "dedicated_gpu_graphics", "graphics_card", "separate_gpu",
}


def normalize_requirements(
    requirements: Optional[Dict[str, Any]] = None,
    *,
    ram_min_gb: Any = None,
    storage_min_gb: Any = None,
    storage_type: Any = None,
    gpu: Any = None,
    cpu: Any = None,
    screen_size_min_in: Any = None,
    refresh_rate_min_hz: Any = None,
    os: Any = None,
    max_budget: Any = None,
    min_budget: Any = None,
    brand: Any = None,
) -> Dict[str, Any]:
    """Flatten heterogeneous requirement inputs into a canonical dict."""
    out: Dict[str, Any] = {}
    if requirements:
        for raw_key, raw_val in requirements.items():
            if raw_val is None or raw_val == "":
                continue
            canonical = _FIELD_ALIASES.get(_norm_key(raw_key))
            if canonical:
                out[canonical] = raw_val
    direct = {
        "ram_min_gb": ram_min_gb,
        "storage_min_gb": storage_min_gb,
        "storage_type": storage_type,
        "gpu": gpu,
        "cpu": cpu,
        "screen_size_min_in": screen_size_min_in,
        "refresh_rate_min_hz": refresh_rate_min_hz,
        "os": os,
        "max_budget": max_budget,
        "min_budget": min_budget,
        "brand": brand,
    }
    for k, v in direct.items():
        if v is None or v == "":
            continue
        out[k] = v

    # Normalize numeric minimums
    if "ram_min_gb" in out:
        parsed = parse_ram_gb(out["ram_min_gb"])
        if parsed is not None:
            out["ram_min_gb"] = parsed
        else:
            del out["ram_min_gb"]
    if "storage_min_gb" in out:
        parsed = parse_size_gb(out["storage_min_gb"])
        if parsed is not None:
            out["storage_min_gb"] = parsed
        else:
            del out["storage_min_gb"]
    if "refresh_rate_min_hz" in out:
        parsed = parse_refresh_hz(out["refresh_rate_min_hz"])
        if parsed is not None:
            out["refresh_rate_min_hz"] = parsed
        else:
            del out["refresh_rate_min_hz"]
    if "screen_size_min_in" in out:
        parsed = parse_inches(out["screen_size_min_in"])
        if parsed is not None:
            out["screen_size_min_in"] = parsed
        else:
            del out["screen_size_min_in"]
    if "max_budget" in out:
        try:
            out["max_budget"] = float(out["max_budget"])
        except (TypeError, ValueError):
            del out["max_budget"]
    if "min_budget" in out:
        try:
            out["min_budget"] = float(out["min_budget"])
        except (TypeError, ValueError):
            del out["min_budget"]
    if "brand" in out:
        out["brand"] = str(out["brand"]).strip()
    if "storage_type" in out:
        out["storage_type"] = str(out["storage_type"]).strip().upper()
    if "gpu" in out:
        out["gpu"] = str(out["gpu"]).strip()
    if "cpu" in out:
        out["cpu"] = str(out["cpu"]).strip()
    if "os" in out:
        out["os"] = str(out["os"]).strip()
    return out


def _discover_product_specs(
    spec_map: Optional[Dict[str, Any]],
    text: str,
) -> Dict[str, Any]:
    """
    Resolve the *known* specification values for a single product record.

    Only the supplied mapping/text is consulted. Sibling SKUs and parent
    families are never read (variant isolation).
    """
    found: Dict[str, Any] = {}
    spec_map = {str(k): v for k, v in (spec_map or {}).items() if v is not None}

    def _lookup(*names: str) -> Optional[Any]:
        for name in names:
            for k, v in spec_map.items():
                if _norm_key(k) == _norm_key(name):
                    if str(v).strip():
                        return v
        return None

    ram = _lookup("ram", "memory")
    if ram is not None:
        parsed = parse_ram_gb(ram)
        if parsed is not None:
            found["ram_min_gb"] = parsed
            found["ram_raw"] = ram

    storage = _lookup("storage", "ssd", "hdd", "disk", "rom")
    if storage is not None:
        parsed = parse_size_gb(storage)
        if parsed is not None:
            found["storage_min_gb"] = parsed
            found["storage_raw"] = storage
            found["storage_type"] = "SSD" if "ssd" in str(storage).lower() else (
                "HDD" if "hdd" in str(storage).lower() else None
            )

    gpu = _lookup("gpu", "graphics", "graphics_card")
    if gpu is not None:
        found["gpu"] = str(gpu).strip()

    cpu = _lookup("cpu", "processor")
    if cpu is not None:
        found["cpu"] = str(cpu).strip()

    screen = _lookup("screen_size", "display", "screen")
    if screen is not None:
        parsed = parse_inches(screen)
        if parsed is not None:
            found["screen_size_min_in"] = parsed
            found["screen_raw"] = screen

    hz = _lookup("refresh_rate", "refresh_rate_hz", "screen_refresh_rate")
    if hz is not None:
        parsed = parse_refresh_hz(hz)
        if parsed is not None:
            found["refresh_rate_min_hz"] = parsed
            found["refresh_raw"] = hz

    os_val = _lookup("os", "operating_system")
    if os_val is not None:
        found["os"] = str(os_val).strip()

    # Free-text fallback for values not present in the structured map.
    if "ram_min_gb" not in found:
        parsed = extract_ram_from_text(text)
        if parsed is not None:
            found["ram_min_gb"] = parsed
            found["ram_raw"] = f"parsed from text ({parsed:g}GB)"
    if "storage_min_gb" not in found:
        parsed = extract_storage_from_text(text)
        if parsed is not None:
            found["storage_min_gb"] = parsed
            found["storage_raw"] = f"parsed from text ({parsed:g}GB)"
    if "gpu" not in found:
        m = re.search(r"\b((?:rtx|gtx|rx|radeon|iris|uhd|vega)\s*\d{3,4}[a-z]*)\b", text, re.I)
        if m:
            found["gpu"] = m.group(1).upper()
    if "screen_size_min_in" not in found:
        m = re.search(r"\b(\d{2}(?:\.\d)?)\s*(?:\"|inch)", text, re.I)
        if m:
            try:
                found["screen_size_min_in"] = float(m.group(1))
            except (TypeError, ValueError):
                pass
    return found


def _compare_min(field_name: str, requirement: Any, found: Any) -> str:
    if found is None:
        return STATUS_UNVERIFIED
    try:
        req_f = float(requirement)
        found_f = float(found)
    except (TypeError, ValueError):
        return STATUS_UNVERIFIED
    return STATUS_PASS if found_f + 1e-9 >= req_f else STATUS_VIOLATED


def _tokens_match(required: str, actual: str) -> bool:
    r = str(required).strip().lower()
    a = str(actual).strip().lower()
    if not r or not a:
        return True
    if r == a:
        return True
    return r in a or a in r


def evaluate_product_requirements(
    requirements: Optional[Dict[str, Any]],
    product_specs: Optional[Dict[str, Any]] = None,
    product_text: str = "",
    price: Optional[float] = None,
) -> RequirementEvaluation:
    """
    Evaluate one product's specifications against mandatory requirements.

    `product_specs` must be the spec map of the *exact* variant being judged.
    `product_text` is used only as a fallback for values absent from the map.
    """
    reqs = normalize_requirements(requirements)
    result = RequirementEvaluation()

    if not reqs:
        result.overall_status = OVERALL_INSUFFICIENT_DATA
        result.compliance_status = COMPLIANCE_NO_REQUIREMENTS
        result.eligible = True
        return result

    specs = _discover_product_specs(product_specs, product_text or "")
    text_lower = (product_text or "").lower()
    verified_count = 0

    def _add(name: str, requirement: Any, found: Any, detail_pass: str = "",
             detail_fail: str = "", detail_unverified: str = "") -> None:
        nonlocal verified_count
        status = _compare_min(name, requirement, found) if name in (
            "ram_min_gb", "storage_min_gb", "refresh_rate_min_hz",
            "screen_size_min_in", "min_budget",
        ) else None
        if status is None:
            # token / semantic comparison
            if found is None and name != "max_budget":
                status = STATUS_UNVERIFIED
            elif name == "max_budget":
                try:
                    status = STATUS_PASS if float(found) <= float(requirement) + 1e-9 else STATUS_VIOLATED
                except (TypeError, ValueError):
                    status = STATUS_UNVERIFIED
            elif name == "min_budget":
                status = STATUS_PASS if float(found) >= float(requirement) else STATUS_VIOLATED
            elif name == "storage_type":
                status = STATUS_PASS if str(requirement).upper() in str(found).upper() else STATUS_VIOLATED
            elif name in ("gpu", "cpu"):
                status = STATUS_PASS if _tokens_match(str(requirement), str(found)) else STATUS_VIOLATED
            elif name == "os":
                status = STATUS_PASS if str(requirement).lower() in str(found).lower() else STATUS_VIOLATED
            elif name == "brand":
                status = STATUS_PASS if str(requirement).lower() in str(found).lower() else STATUS_VIOLATED
            else:
                status = STATUS_PASS if _tokens_match(str(requirement), str(found)) else STATUS_VIOLATED

        if status == STATUS_PASS:
            verified_count += 1
            detail = detail_pass or f"Verified: found {found!s}, requires {requirement!s}"
        elif status == STATUS_VIOLATED:
            verified_count += 1
            detail = detail_fail or (
                f"VIOLATED: required {requirement!s}, found {found!s}"
            )
            result.violations.append(name)
        else:
            detail = detail_unverified or (
                f"Spec not present in verified retailer data for this SKU "
                f"(required {requirement!s})."
            )
            result.unverified.append(name)
        result.fields.append(
            FieldEvaluation(field=name, requirement=requirement, found=found,
                            status=status, detail=detail)
        )

    if "ram_min_gb" in reqs:
        _add("ram_min_gb", reqs["ram_min_gb"], specs.get("ram_min_gb"))
    if "storage_min_gb" in reqs:
        _add("storage_min_gb", reqs["storage_min_gb"], specs.get("storage_min_gb"))
    if "storage_type" in reqs:
        st = specs.get("storage_type")
        if st is None and specs.get("storage_raw"):
            st = "SSD" if "ssd" in str(specs["storage_raw"]).lower() else (
                "HDD" if "hdd" in str(specs["storage_raw"]).lower() else None
            )
        if st is None and text_lower:
            if reqs["storage_type"].upper() == "SSD" and "ssd" in text_lower:
                st = "SSD"
            elif reqs["storage_type"].upper() == "HDD" and "hdd" in text_lower:
                st = "HDD"
        _add("storage_type", reqs["storage_type"], st)
    if "refresh_rate_min_hz" in reqs:
        _add("refresh_rate_min_hz", reqs["refresh_rate_min_hz"],
             specs.get("refresh_rate_min_hz"))
    if "screen_size_min_in" in reqs:
        _add("screen_size_min_in", reqs["screen_size_min_in"],
             specs.get("screen_size_min_in"))
    if "gpu" in reqs:
        gpu_req = str(reqs["gpu"])
        if _norm_key(gpu_req) in _DEDICATED_GPU_TOKENS:
            found_gpu = specs.get("gpu")
            if not found_gpu and text_lower:
                m = re.search(
                    r"\b(?:rtx|gtx|rx|radeon|quadro|firepro)\b", text_lower)
                if m:
                    found_gpu = m.group(0)
            if found_gpu and found_gpu.upper() == "INTEGRATED":
                result.fields.append(FieldEvaluation(
                    field="gpu", requirement=gpu_req, found=found_gpu,
                    status=STATUS_VIOLATED,
                    detail=f"Integrated graphics found, dedicated GPU required",
                ))
                result.violations.append("gpu")
            elif found_gpu:
                result.fields.append(FieldEvaluation(
                    field="gpu", requirement=gpu_req, found=found_gpu,
                    status=STATUS_PASS,
                    detail=f"Dedicated GPU present: {found_gpu}",
                ))
                verified_count += 1
            else:
                result.fields.append(FieldEvaluation(
                    field="gpu", requirement=gpu_req, found=None,
                    status=STATUS_UNVERIFIED,
                    detail="Dedicated GPU not confirmed in verified retailer data.",
                ))
                result.unverified.append("gpu")
        else:
            _add("gpu", reqs["gpu"], specs.get("gpu"))
    if "cpu" in reqs:
        _add("cpu", reqs["cpu"], specs.get("cpu"))
    if "os" in reqs:
        _add("os", reqs["os"], specs.get("os"))
    if "brand" in reqs:
        found_brand = None
        for key in ("brand", "Brand"):
            if product_specs and product_specs.get(key):
                found_brand = str(product_specs[key])
                break
        if found_brand is None:
            m = re.search(r"\b(acer|dell|hp|lenovo|asus|msi|apple|samsung|"
                          r"oneplus|xiaomi|realme|vivo|oppo|iball|acer)\b", text_lower)
            if m:
                found_brand = m.group(1)
        _add("brand", reqs["brand"], found_brand)
    if "max_budget" in reqs:
        if price is None:
            result.fields.append(FieldEvaluation(
                field="max_budget", requirement=reqs["max_budget"], found=None,
                status=STATUS_UNVERIFIED,
                detail="Price unavailable for this variant; budget not evaluated.",
            ))
            result.unverified.append("max_budget")
        else:
            _add("max_budget", reqs["max_budget"], float(price),
                 detail_pass=f"Price ₹{price:,.0f} within budget ₹{reqs['max_budget']:,.0f}",
                 detail_fail=f"Price ₹{price:,.0f} exceeds budget ₹{reqs['max_budget']:,.0f}")
    if "min_budget" in reqs:
        if price is None:
            result.fields.append(FieldEvaluation(
                field="min_budget", requirement=reqs["min_budget"], found=None,
                status=STATUS_UNVERIFIED,
                detail="Price unavailable for this variant; floor not evaluated.",
            ))
            result.unverified.append("min_budget")
        else:
            _add("min_budget", reqs["min_budget"], float(price),
                 detail_pass=f"Price ₹{price:,.0f} at or above floor",
                 detail_fail=f"Price ₹{price:,.0f} below floor ₹{reqs['min_budget']:,.0f}")

    total = len(result.fields)
    if total == 0:
        result.overall_status = OVERALL_INSUFFICIENT_DATA
        result.compliance_status = COMPLIANCE_NO_REQUIREMENTS
    elif verified_count == 0:
        result.overall_status = OVERALL_UNVERIFIED
        result.compliance_status = COMPLIANCE_INSUFFICIENT_DATA
    elif verified_count < total:
        result.overall_status = OVERALL_PARTIALLY_VERIFIED
    else:
        result.overall_status = OVERALL_VERIFIED

    # Compliance is derived strictly from the violations found.
    if result.violations:
        result.compliance_status = COMPLIANCE_FAIL
    elif verified_count == 0:
        result.compliance_status = COMPLIANCE_INSUFFICIENT_DATA
    elif result.unverified:
        result.compliance_status = COMPLIANCE_INSUFFICIENT_DATA
    else:
        result.compliance_status = COMPLIANCE_PASS

    result.eligible = not result.violations
    return result


def extract_mandatory_requirements_from_query(query: str) -> Dict[str, Any]:
    """
    Deterministic fallback used when no structured requirement object is
    supplied. Never called for arithmetic that an LLM could perform - this is
    a plain regex parser for the common shapes.
    """
    q = (query or "").strip()
    lowered = q.lower()
    out: Dict[str, Any] = {}
    m = re.search(r"(\d+)\s*gb\s*(?:of\s*)?ram", lowered)
    if m:
        out["ram_min_gb"] = float(m.group(1))
    m = re.search(r"ram\s*(?:of\s*)?(\d+)\s*gb", lowered)
    if m:
        out.setdefault("ram_min_gb", float(m.group(1)))
    m = re.search(r"(\d+)\s*(tb|gb)\s*(?:ssd|nvme|storage|emmc)", lowered)
    if m:
        val = float(m.group(1))
        out["storage_min_gb"] = val * (1024.0 if m.group(2) == "tb" else 1.0)
    m = re.search(r"(?:under|below|within|max(?:imum)?|upto|up to)\s*(?:rs\.?|inr|₹)?\s*([\d,]+)\s*(k)?", lowered)
    if m:
        val = float(m.group(1).replace(",", ""))
        if m.group(2):
            val *= 1000
        out["max_budget"] = val
    m = re.search(r"(\d+(?:\.\d+)?)\s*(?:\"|inch)", lowered)
    if m:
        out["screen_size_min_in"] = float(m.group(1))
    m = re.search(r"(\d+)\s*hz", lowered)
    if m:
        out["refresh_rate_min_hz"] = float(m.group(1))
    if "ssd" in lowered:
        out.setdefault("storage_type", "SSD")
    return out


from enum import Enum


class RequirementVerdict(str, Enum):
    VERIFIED_MATCH = "VERIFIED_MATCH"
    VERIFIED_MISMATCH = "VERIFIED_MISMATCH"
    NOT_VERIFIED = "NOT_VERIFIED"
    NOT_APPLICABLE = "NOT_APPLICABLE"


class OfferEligibility(str, Enum):
    QUALIFIED = "QUALIFIED"
    UNVERIFIED = "UNVERIFIED"
    EXCLUDED = "EXCLUDED"


@dataclass
class RequirementCheck:
    field: str
    op: str
    required: Any
    actual: Any
    verdict: str  # VERIFIED_MATCH | VERIFIED_MISMATCH | NOT_VERIFIED | NOT_APPLICABLE
    evidence: str = ""
    source: str = ""  # structured | raw_specs | title_labeled | title_inferred


_ACCESSORY_GATE_WORDS = {
    "case", "cover", "charger", "protector", "guard", "skin", "strap",
    "stand", "cable", "adapter", "sleeve", "pouch", "holder"
}


def check_offer_relevance(
    offer_title: Any,
    query: Any,
    intent_model_terms: Optional[List[str]] = None,
    accessory_allowed: bool = False,
) -> Tuple[bool, Optional[str]]:
    """
    Relevance gate (S2.3):
    (a) Drop offers that contain accessory terms when query does not.
    (b) Drop offers that lack any digit-bearing model token from query.
    """
    if isinstance(offer_title, str):
        title_str = offer_title
    elif hasattr(offer_title, "source_title"):
        title_str = getattr(offer_title, "source_title", "")
    elif hasattr(offer_title, "title") and not callable(getattr(offer_title, "title")):
        title_str = getattr(offer_title, "title", "")
    else:
        title_str = str(offer_title or "")

    if isinstance(query, str):
        q_str = query
    elif hasattr(query, "raw_query"):
        q_str = getattr(query, "raw_query", "")
        if intent_model_terms is None:
            intent_model_terms = getattr(query, "model_terms", None)
        if not accessory_allowed:
            accessory_allowed = getattr(query, "accessory_allowed", False)
    else:
        q_str = str(query or "")

    q_low = q_str.lower()
    title_low = title_str.lower()

    # (a) Accessory terms check
    query_has_accessory = any(re.search(rf"\b{w}\b", q_low) for w in _ACCESSORY_GATE_WORDS)
    if not query_has_accessory and not accessory_allowed:
        for w in _ACCESSORY_GATE_WORDS:
            if re.search(rf"\b{w}\b", title_low):
                is_bundled = bool(
                    re.search(rf"\b(?:with|w/|incl|including|includes|bundled with|plus|\+)\b[^.,;()]*\b{w}\b", title_low)
                    or re.search(rf"\b{w}\b[^.,;()]*\b(?:included|in the box|inside)\b", title_low)
                    or re.search(rf"\b(?:without|no)\s+{w}\b", title_low)
                )
                if not is_bundled:
                    return False, f"accessory term detected: '{w}'"

    # (b) Lack of digit-bearing model token from query
    model_terms = intent_model_terms or []
    digit_model_tokens = [
        t.lower() for t in model_terms
        if any(c.isdigit() for c in t)
        and not re.match(r"^\d{5,}$", t)
        and not re.search(r"^\d+(?:gb|tb|mb|hz|k|inch|ton|w|mah|mp)$", t.lower())
    ]
    if digit_model_tokens:
        has_any_token = any(tok in title_low for tok in digit_model_tokens)
        if not has_any_token:
            return False, f"lacks required model token from query: {digit_model_tokens}"

    return True, None


def check_offer_requirements(offer: Any, intent: Any) -> Tuple[OfferEligibility, List[RequirementCheck], List[str]]:
    """
    Tri-state mandatory requirement checking (S2.3).
    Returns (eligibility, checks, unverified_fields).
    """
    checks: List[RequirementCheck] = []
    unverified_fields: List[str] = []

    # 1. Relevance gate first
    is_rel, rel_reason = check_offer_relevance(
        offer_title=offer.source_title,
        query=intent.raw_query,
        intent_model_terms=intent.model_terms,
        accessory_allowed=getattr(intent, "accessory_allowed", False),
    )
    if not is_rel:
        check = RequirementCheck(
            field="relevance",
            op="eq",
            required="relevant",
            actual=rel_reason,
            verdict=RequirementVerdict.VERIFIED_MISMATCH.value,
            evidence=str(rel_reason),
            source="title",
        )
        return OfferEligibility.EXCLUDED, [check], []

    # 2. Budget cap (max_price)
    if intent.max_price is not None:
        price = offer.final_price or offer.price
        if price is None or price <= 0:
            checks.append(RequirementCheck(
                field="budget",
                op="lte",
                required=intent.max_price,
                actual=None,
                verdict=RequirementVerdict.NOT_VERIFIED.value,
                evidence="Price not available",
                source="price",
            ))
            unverified_fields.append("budget")
        elif price <= intent.max_price:
            checks.append(RequirementCheck(
                field="budget",
                op="lte",
                required=intent.max_price,
                actual=price,
                verdict=RequirementVerdict.VERIFIED_MATCH.value,
                evidence=f"Price ₹{price:,.0f} within budget ₹{intent.max_price:,.0f}",
                source="price",
            ))
        else:
            checks.append(RequirementCheck(
                field="budget",
                op="lte",
                required=intent.max_price,
                actual=price,
                verdict=RequirementVerdict.VERIFIED_MISMATCH.value,
                evidence=f"Price ₹{price:,.0f} exceeds budget ₹{intent.max_price:,.0f}",
                source="price",
            ))

    # 3. Min price
    if intent.min_price is not None:
        price = offer.final_price or offer.price
        if price is None or price <= 0:
            checks.append(RequirementCheck(
                field="min_budget",
                op="gte",
                required=intent.min_price,
                actual=None,
                verdict=RequirementVerdict.NOT_VERIFIED.value,
                evidence="Price not available",
                source="price",
            ))
            unverified_fields.append("min_budget")
        elif price >= intent.min_price:
            checks.append(RequirementCheck(
                field="min_budget",
                op="gte",
                required=intent.min_price,
                actual=price,
                verdict=RequirementVerdict.VERIFIED_MATCH.value,
                evidence=f"Price ₹{price:,.0f} >= min budget ₹{intent.min_price:,.0f}",
                source="price",
            ))
        else:
            checks.append(RequirementCheck(
                field="min_budget",
                op="gte",
                required=intent.min_price,
                actual=price,
                verdict=RequirementVerdict.VERIFIED_MISMATCH.value,
                evidence=f"Price ₹{price:,.0f} below min budget ₹{intent.min_price:,.0f}",
                source="price",
            ))

    # 4. Excluded brands
    if getattr(intent, "excluded_brands", None):
        if offer.specs.brand and any(b.lower() == offer.specs.brand.lower() for b in intent.excluded_brands):
            checks.append(RequirementCheck(
                field="brand",
                op="not_in",
                required=f"not in {intent.excluded_brands}",
                actual=offer.specs.brand,
                verdict=RequirementVerdict.VERIFIED_MISMATCH.value,
                evidence=f"Brand {offer.specs.brand} is in excluded brands",
                source="brand",
            ))

    # 5. Spec requirements (RAM, Storage, GPU, Screen size, Brand, etc.)
    is_fashion = getattr(intent, "category", "") in ("fashion", "shoes", "boys shirts", "clothing")
    for req in getattr(intent, "requirements", []):
        if is_fashion and req.field in ("ram", "storage", "gpu", "cpu", "screen_size"):
            checks.append(RequirementCheck(
                field=req.field,
                op=req.op,
                required=req.value_canonical,
                actual=None,
                verdict=RequirementVerdict.NOT_APPLICABLE.value,
                evidence="Field not applicable for category",
                source="specs",
            ))
            continue

        if req.field == "ram":
            req_gb = float(req.value_canonical)
            actual_str = offer.specs.ram
            source = offer.specs.spec_sources.get("ram", "")
            if not actual_str or source == "title_inferred":
                checks.append(RequirementCheck(
                    field="ram",
                    op=req.op,
                    required=req_gb,
                    actual=actual_str,
                    verdict=RequirementVerdict.NOT_VERIFIED.value,
                    evidence="RAM spec not verified in retailer data",
                    source=source or "unknown",
                ))
                unverified_fields.append("ram")
            else:
                actual_gb = float(re.sub(r"[^\d\.]", "", actual_str))
                match = (actual_gb >= req_gb) if req.op == "gte" else ((actual_gb <= req_gb) if req.op == "lte" else (actual_gb == req_gb))
                verdict = RequirementVerdict.VERIFIED_MATCH.value if match else RequirementVerdict.VERIFIED_MISMATCH.value
                checks.append(RequirementCheck(
                    field="ram",
                    op=req.op,
                    required=req_gb,
                    actual=actual_gb,
                    verdict=verdict,
                    evidence=f"Found {actual_gb}GB, requires {req.op} {req_gb}GB",
                    source=source,
                ))

        elif req.field == "storage":
            req_gb = float(req.value_canonical)
            actual_str = offer.specs.storage
            source = offer.specs.spec_sources.get("storage", "")
            if not actual_str or source == "title_inferred":
                checks.append(RequirementCheck(
                    field="storage",
                    op=req.op,
                    required=req_gb,
                    actual=actual_str,
                    verdict=RequirementVerdict.NOT_VERIFIED.value,
                    evidence="Storage spec not verified in retailer data",
                    source=source or "unknown",
                ))
                unverified_fields.append("storage")
            else:
                unit = "TB" if "tb" in actual_str.lower() else "GB"
                raw_num = float(re.sub(r"[^\d\.]", "", actual_str))
                actual_gb = raw_num * (1024.0 if unit == "TB" else 1.0)
                match = (actual_gb >= req_gb) if req.op == "gte" else ((actual_gb <= req_gb) if req.op == "lte" else (actual_gb == req_gb))
                verdict = RequirementVerdict.VERIFIED_MATCH.value if match else RequirementVerdict.VERIFIED_MISMATCH.value
                checks.append(RequirementCheck(
                    field="storage",
                    op=req.op,
                    required=req_gb,
                    actual=actual_gb,
                    verdict=verdict,
                    evidence=f"Found {actual_gb}GB, requires {req.op} {req_gb}GB",
                    source=source,
                ))

        elif req.field == "gpu":
            req_gpu = str(req.value_canonical).strip().upper()
            actual_gpu = str(offer.specs.gpu or "").strip().upper()
            if not actual_gpu:
                checks.append(RequirementCheck(
                    field="gpu",
                    op="eq",
                    required=req_gpu,
                    actual=None,
                    verdict=RequirementVerdict.NOT_VERIFIED.value,
                    evidence="GPU not verified in retailer data",
                    source="specs",
                ))
                unverified_fields.append("gpu")
            elif req_gpu in actual_gpu or actual_gpu in req_gpu:
                checks.append(RequirementCheck(
                    field="gpu",
                    op="eq",
                    required=req_gpu,
                    actual=actual_gpu,
                    verdict=RequirementVerdict.VERIFIED_MATCH.value,
                    evidence=f"GPU matches: {actual_gpu}",
                    source=offer.specs.spec_sources.get("gpu", "title_labeled"),
                ))
            else:
                checks.append(RequirementCheck(
                    field="gpu",
                    op="eq",
                    required=req_gpu,
                    actual=actual_gpu,
                    verdict=RequirementVerdict.VERIFIED_MISMATCH.value,
                    evidence=f"GPU mismatch: found {actual_gpu}, requires {req_gpu}",
                    source=offer.specs.spec_sources.get("gpu", "title_labeled"),
                ))

        elif req.field == "cpu":
            req_cpu = str(req.value_canonical).strip().lower()
            actual_cpu = str(offer.specs.cpu or "").strip().lower()
            if not actual_cpu:
                checks.append(RequirementCheck(
                    field="cpu",
                    op="eq",
                    required=str(req.value_canonical),
                    actual=None,
                    verdict=RequirementVerdict.NOT_VERIFIED.value,
                    evidence="CPU not verified in retailer data",
                    source="specs",
                ))
                unverified_fields.append("cpu")
            elif req_cpu in actual_cpu or actual_cpu in req_cpu:
                checks.append(RequirementCheck(
                    field="cpu",
                    op="eq",
                    required=str(req.value_canonical),
                    actual=offer.specs.cpu,
                    verdict=RequirementVerdict.VERIFIED_MATCH.value,
                    evidence=f"CPU matches: {offer.specs.cpu}",
                    source=offer.specs.spec_sources.get("cpu", "title_labeled"),
                ))
            else:
                checks.append(RequirementCheck(
                    field="cpu",
                    op="eq",
                    required=str(req.value_canonical),
                    actual=offer.specs.cpu,
                    verdict=RequirementVerdict.VERIFIED_MISMATCH.value,
                    evidence=f"CPU mismatch: found {offer.specs.cpu}, requires {req.value_canonical}",
                    source=offer.specs.spec_sources.get("cpu", "title_labeled"),
                ))

        elif req.field == "screen_size":
            try:
                req_screen = float(re.sub(r"[^\d\.]", "", str(req.value_canonical)))
            except (ValueError, TypeError):
                req_screen = 0.0
            actual_str = offer.specs.screen_size
            if not actual_str:
                checks.append(RequirementCheck(
                    field="screen_size",
                    op=req.op,
                    required=req_screen,
                    actual=None,
                    verdict=RequirementVerdict.NOT_VERIFIED.value,
                    evidence="Screen size not verified in retailer data",
                    source="specs",
                ))
                unverified_fields.append("screen_size")
            else:
                actual_screen = float(re.sub(r"[^\d\.]", "", actual_str))
                match = (actual_screen >= req_screen - 0.1) if req.op == "gte" else (abs(actual_screen - req_screen) < 0.3)
                verdict = RequirementVerdict.VERIFIED_MATCH.value if match else RequirementVerdict.VERIFIED_MISMATCH.value
                checks.append(RequirementCheck(
                    field="screen_size",
                    op=req.op,
                    required=req_screen,
                    actual=actual_screen,
                    verdict=verdict,
                    evidence=f"Found {actual_screen}\", requires {req_screen}\"",
                    source=offer.specs.spec_sources.get("screen_size", "title_labeled"),
                ))

        elif req.field == "brand":
            req_brand = str(req.value_canonical).strip().lower()
            actual_brand = str(offer.specs.brand or "").strip().lower()
            if not actual_brand:
                checks.append(RequirementCheck(
                    field="brand",
                    op="eq",
                    required=req_brand,
                    actual=None,
                    verdict=RequirementVerdict.NOT_VERIFIED.value,
                    evidence="Brand not verified in retailer data",
                    source="specs",
                ))
                unverified_fields.append("brand")
            elif actual_brand == req_brand:
                checks.append(RequirementCheck(
                    field="brand",
                    op="eq",
                    required=req_brand,
                    actual=offer.specs.brand,
                    verdict=RequirementVerdict.VERIFIED_MATCH.value,
                    evidence=f"Brand matches: {offer.specs.brand}",
                    source="brand",
                ))
            else:
                checks.append(RequirementCheck(
                    field="brand",
                    op="eq",
                    required=req_brand,
                    actual=offer.specs.brand,
                    verdict=RequirementVerdict.VERIFIED_MISMATCH.value,
                    evidence=f"Brand mismatch: found {offer.specs.brand}, requires {req.value_canonical}",
                    source="brand",
                ))

    # Evaluate eligibility:
    # Any VERIFIED_MISMATCH => EXCLUDED
    # Else if any mandatory NOT_VERIFIED => UNVERIFIED
    # Else => QUALIFIED
    if any(c.verdict == RequirementVerdict.VERIFIED_MISMATCH.value for c in checks):
        return OfferEligibility.EXCLUDED, checks, unverified_fields
    elif any(c.verdict == RequirementVerdict.NOT_VERIFIED.value for c in checks):
        return OfferEligibility.UNVERIFIED, checks, unverified_fields
    else:
        return OfferEligibility.QUALIFIED, checks, unverified_fields

