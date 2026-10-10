"""
Strict Qwen3-8B Intent Extraction Engine for DealFinder.

Enforces strict separation of:
- category (actual physical product type, e.g. laptop, smartphone)
- subcategory (explicit product subtype only, e.g. gaming laptop, ultrabook, or null)
- budget (budget_min=null unless range/minimum explicitly stated; never 0)
- required_specs (strictly explicitly requested specs; no invented CPU/GPU/etc.)
- use_cases (separate array of use cases, e.g. gaming, coding, college)
- priority_order (empty array unless user explicitly establishes relative priority)
- preferred_brands & excluded_brands

Provides deterministic Qwen generation call:
    outputs = model.generate(
        **inputs,
        max_new_tokens=500,
        do_sample=False
    )
(with NO temperature parameter passed).

Followed by a robust validation and sanitization layer that validates,
repairs, and guarantees 100% adherence to the exact JSON schema.
"""
from __future__ import annotations

import json
import logging
import re
from typing import Any, Dict, List, Optional, Tuple, Union

logger = logging.getLogger("dealfinder.ai.qwen_intent")

# Exact schema template
EXACT_INTENT_SCHEMA: Dict[str, Any] = {
    "category": None,
    "subcategory": None,
    "budget_min": None,
    "budget_max": None,
    "currency": "INR",
    "required_specs": {},
    "use_cases": [],
    "preferred_brands": [],
    "excluded_brands": [],
    "priority_order": [],
    "explicit_requirements": [],
    "missing_information": [],
}

QWEN_INTENT_SYSTEM_PROMPT = """You are DealFinder's strict e-commerce intent extraction engine.
Analyze the user's shopping query and extract their intent into a STRICT JSON object.

RULES:
1. CATEGORY:
- category must describe the actual product type (e.g. "laptop", "smartphone", "television", "refrigerator", "headphones", "shoes").
- NEVER use a use case as category. "gaming" or "coding" is NEVER a category.

2. SUBCATEGORY:
- subcategory must describe an actual product subtype ONLY when explicitly stated (e.g. "gaming laptop", "ultrabook", "gaming monitor").
- Do NOT put "Engineering & Coding", "Gaming", "Video Editing", etc. into subcategory.
- If no real product subtype is explicitly stated, return null.

3. BUDGET:
- If user only gives a maximum budget (e.g. "under ₹60,000", "below 50000", "budget ₹70,000"):
  budget_min = null
  budget_max = stated maximum (e.g. 60000)
- NEVER convert an unspecified minimum budget into 0.
- If user specifies a range (e.g. "between ₹45,000 and ₹60,000"):
  budget_min = 45000
  budget_max = 60000

4. REQUIRED SPECS:
- Only extract specifications explicitly stated by the user.
- For example: "16GB RAM and 512GB SSD" must become:
  "required_specs": {
    "ram_min_gb": 16,
    "storage_min_gb": 512,
    "storage_type": "SSD"
  }
- DO NOT infer CPU, GPU, display resolution, refresh rate, battery life, operating system, brand, weight, screen size, or dedicated graphics unless the user explicitly states them.

5. USE CASES:
- Keep use cases separate from product category and subcategory.
- Example: "I need a laptop for engineering college and coding, but I also want gaming and video editing"
  must produce:
  "category": "laptop"
  "subcategory": null
  "use_cases": ["engineering", "coding", "gaming", "video_editing"]

6. PRIORITY ORDER:
- Only populate priority_order if the user explicitly establishes priorities.
- Example: "Gaming is more important than coding" or "mainly for gaming. Coding is secondary"
  then:
  "priority_order": ["gaming", "coding"]
- If no priority is explicitly stated:
  "priority_order": []

7. BRANDS:
- preferred_brands: brands the user explicitly wants (e.g. "HP laptop" -> ["HP"]).
- excluded_brands: brands the user explicitly rejects (e.g. "I don't want HP or Dell" -> ["HP", "Dell"]).

8. MISSING INFORMATION:
- Only include information that is genuinely required for the request but missing.
- Do not invent missing information.

9. OUTPUT FORMAT:
- Return ONLY valid JSON.
- No markdown, no ```json formatting, no explanation, no comments.

Use this exact JSON schema:
{
  "category": null,
  "subcategory": null,
  "budget_min": null,
  "budget_max": null,
  "currency": "INR",
  "required_specs": {},
  "use_cases": [],
  "preferred_brands": [],
  "excluded_brands": [],
  "priority_order": [],
  "explicit_requirements": [],
  "missing_information": []
}"""

_KNOWN_BRANDS = [
    "Apple", "HP", "Dell", "Lenovo", "Asus", "Acer", "MSI", "Samsung",
    "Sony", "LG", "Xiaomi", "Redmi", "Realme", "OnePlus", "Motorola",
    "Google", "Poco", "iQOO", "Vivo", "Oppo", "Nothing", "Boat", "Noise"
]

_USE_CASE_KEYWORDS = {
    "gaming": ["gaming", "gamer", "games", "esports"],
    "coding": ["coding", "programming", "developer", "software", "development"],
    "engineering": ["engineering", "engineer"],
    "college": ["college", "student", "study", "university", "school"],
    "video_editing": ["video editing", "video-editing", "rendering", "editing videos"],
    "photo_editing": ["photo editing", "photography", "lightroom", "photoshop"],
    "office": ["office", "work", "business", "productivity", "excel"],
    "ai_ml": ["ai", "ml", "machine learning", "deep learning"],
}

_KNOWN_CATEGORIES = {
    "laptop": ["laptop", "laptops", "notebook", "notebooks", "macbook"],
    "smartphone": ["smartphone", "smartphones", "phone", "phones", "mobile", "mobiles"],
    "television": ["television", "tv", "tvs", "smart tv"],
    "refrigerator": ["refrigerator", "fridge"],
    "headphones": ["headphones", "headphone", "headset", "earphones", "earbuds", "tws"],
    "shoes": ["shoes", "shoe", "sneakers", "footwear"],
    "tablet": ["tablet", "tablets", "ipad"],
    "smartwatch": ["smartwatch", "smart watch", "fitness tracker"],
    "monitor": ["monitor", "monitors", "display", "screen"],
    "clothing": ["clothing", "apparel", "wear", "clothes", "shirt", "shirts", "t-shirt", "tshirt", "tshirts", "jeans", "pants", "dress"],
}

_KNOWN_SUBCATEGORIES = {
    "gaming laptop": ["gaming laptop", "gaming notebook"],
    "ultrabook": ["ultrabook", "ultra-book", "thin and light laptop"],
    "gaming monitor": ["gaming monitor"],
    "smartphone": ["smartphone"],
    "shirts": ["shirt", "shirts", "t-shirt", "tshirt", "tshirts"],
}


def build_qwen_intent_prompt(query: str) -> str:
    """Builds a formatted prompt string for Qwen."""
    return f"{QWEN_INTENT_SYSTEM_PROMPT}\n\nUser Query: {query}\nJSON Output:"


def build_qwen_intent_messages(query: str) -> List[Dict[str, str]]:
    """Builds standard chat messages for Qwen /chat API."""
    return [
        {"role": "system", "content": QWEN_INTENT_SYSTEM_PROMPT},
        {"role": "user", "content": query},
    ]


def generate_intent_with_qwen(model: Any, tokenizer: Any, query: str, device: Any = None) -> str:
    """
    Executes deterministic intent extraction using a HuggingFace Qwen model.

    Enforces:
    - do_sample=False
    - max_new_tokens=500
    - NO temperature parameter passed
    """
    messages = build_qwen_intent_messages(query)
    if hasattr(tokenizer, "apply_chat_template"):
        prompt_text = tokenizer.apply_chat_template(messages, tokenize=False, add_generation_prompt=True)
    else:
        prompt_text = build_qwen_intent_prompt(query)

    inputs = tokenizer(prompt_text, return_tensors="pt")
    if device is not None:
        inputs = {k: v.to(device) for k, v in inputs.items()}
    elif hasattr(model, "device"):
        inputs = {k: v.to(model.device) for k, v in inputs.items()}

    outputs = model.generate(
        **inputs,
        max_new_tokens=500,
        do_sample=False,
    )

    input_len = inputs["input_ids"].shape[1]
    generated_tokens = outputs[0][input_len:]
    raw_output = tokenizer.decode(generated_tokens, skip_special_tokens=True).strip()
    return raw_output


def safe_parse_json(text: str) -> Optional[Dict[str, Any]]:
    """Safely extracts and parses JSON from raw LLM text."""
    if not text or not isinstance(text, str):
        return None

    cleaned = text.strip()

    # 1. Strip markdown ```json ... ``` wrappers
    if "```" in cleaned:
        code_block = re.search(r"```(?:json)?\s*([\s\S]*?)\s*```", cleaned, re.I)
        if code_block:
            cleaned = code_block.group(1).strip()

    # 2. Direct json.loads
    try:
        data = json.loads(cleaned)
        if isinstance(data, dict):
            return data
    except Exception:
        pass

    # 3. Locate outer braces { ... }
    brace_match = re.search(r"(\{[\s\S]*\})", cleaned)
    if brace_match:
        cand = brace_match.group(1).strip()
        # Clean trailing commas before closing braces/brackets
        cand = re.sub(r",\s*([\}\]])", r"\1", cand)
        try:
            data = json.loads(cand)
            if isinstance(data, dict):
                return data
        except Exception:
            pass

    return None


def _extract_amounts_from_query(query: str) -> List[Tuple[float, int, int]]:
    """
    Extracts all rupee currency amounts with their character span in the query.
    Returns list of (amount_float, start_idx, end_idx).
    """
    amounts = []
    # Pattern matching ₹60,000 / 60,000 / 60000 / 60k / 60 lakh
    pattern = re.compile(
        r"(?:rs\.?|inr|₹)?\s*(\d+(?:,\d+)*(?:\.\d+)?)\s*(k|lakh|lac)?\s*(?:rs\.?|inr|₹|rupees)?\b",
        re.I,
    )
    for m in pattern.finditer(query):
        raw_num = m.group(1).replace(",", "")
        unit = (m.group(2) or "").lower()
        try:
            val = float(raw_num)
            if unit == "k":
                val *= 1000.0
            elif unit in ("lakh", "lac"):
                val *= 100000.0

            # Filter out numbers that represent RAM/Storage or age (e.g. 16, 512, 9-10)
            following_text = query[m.end():m.end() + 20].lower()
            preceding_text = query[max(0, m.start() - 15):m.start()].lower()
            if re.search(r"\b(?:aged?|age|size)\s*$", preceding_text):
                continue
            if re.match(r"^\s*(?:to\s*\d+\s*)?(?:years?|yrs?|yr|months?|days?|gb|tb|mb|am|pm|cm|mm|inch|\")", following_text):
                continue
            if val < 500.0 and "₹" not in m.group(0) and "rs" not in m.group(0).lower():
                continue

            amounts.append((val, m.start(), m.end()))
        except ValueError:
            continue
    return amounts


_MAX_BUDGET_WORD_RE = re.compile(
    r"(under|below|within|upto|up to|budget|max(?:imum)?|less than|not more than|limit)",
    re.I,
)
_GPU_TOKEN_RE = re.compile(r"\b(?:rtx|gtx|rx|radeon|ryzen|quadro|firepro)\b", re.I)


def _pick_max_budget_amount(
    amounts: List[Tuple[float, int, int]], lowered_query: str
) -> Optional[float]:
    """Choose the amount that explicitly reads as a maximum budget.

    Prefers an amount whose preceding window contains a budget keyword and is
    not adjacent to a GPU/model token. Returns the first amount on ambiguity.
    """
    best: Optional[float] = None
    best_anchor = -1
    for val, start, end in amounts:
        prefix = lowered_query[max(0, start - 40):start]
        matches = list(_MAX_BUDGET_WORD_RE.finditer(prefix))
        if not matches:
            continue
        anchor = matches[-1]
        between = lowered_query[anchor.end():start]
        if _GPU_TOKEN_RE.search(between):
            continue
        if anchor.start() > best_anchor:
            best_anchor = anchor.start()
            best = val
    return best if best is not None else amounts[0][0]


def _deterministic_extract_intent(query: str) -> Dict[str, Any]:
    """
    Deterministic rule-based intent extractor adhering strictly to the schema.
    Used for 0ms offline processing and as the baseline truth.
    """
    lowered = query.lower()
    intent = dict(EXACT_INTENT_SCHEMA)
    intent["required_specs"] = {}
    intent["use_cases"] = []
    intent["preferred_brands"] = []
    intent["excluded_brands"] = []
    intent["priority_order"] = []
    intent["explicit_requirements"] = []
    intent["missing_information"] = []

    # 1. CATEGORY & SUBCATEGORY
    detected_cat = None
    for cat, aliases in _KNOWN_CATEGORIES.items():
        for alias in aliases:
            if re.search(rf"\b{re.escape(alias)}\b", lowered):
                detected_cat = cat
                break
        if detected_cat:
            break
    intent["category"] = detected_cat

    detected_subcat = None
    if detected_cat == "laptop":
        if "gaming laptop" in lowered or "gaming notebook" in lowered:
            detected_subcat = "gaming laptop"
        elif "ultrabook" in lowered:
            detected_subcat = "ultrabook"
    elif detected_cat == "monitor" and "gaming monitor" in lowered:
        detected_subcat = "gaming monitor"
    elif detected_cat == "clothing":
        if any(s in lowered for s in ("shirt", "shirts", "t-shirt", "tshirt", "tshirts")):
            detected_subcat = "shirts"
    intent["subcategory"] = detected_subcat

    # 2. BUDGET (Strict range vs maximum only)
    # Check for range: "between ₹45,000 and ₹60,000" / "45k to 60k"
    range_match = re.search(
        r"\b(?:between\s+)?(?:rs\.?|inr|₹)\s*(\d+(?:,\d+)*)\s*(k|lakh)?\s*(?:and|to|-)\s*(?:rs\.?|inr|₹)?\s*(\d+(?:,\d+)*)\s*(k|lakh)?\b|"
        r"\bbetween\s+(\d+(?:,\d+)*)\s*(k|lakh)?\s*(?:and|to|-)\s*(\d+(?:,\d+)*)\s*(k|lakh)?\b",
        lowered,
    )
    if range_match:
        # Verify match is not an age range (e.g. "aged 9 to 10 years")
        m_start, m_end = range_match.span()
        following_range = lowered[m_end:m_end + 15]
        preceding_range = lowered[max(0, m_start - 15):m_start]
        if re.search(r"\b(?:aged?|age)\s*$", preceding_range) or re.search(r"^\s*(?:years?|yrs?|yr|months?|days?)\b", following_range):
            range_match = None

    if range_match:
        def _parse(n: Optional[str], u: Optional[str]) -> Optional[float]:
            if not n:
                return None
            v = float(n.replace(",", ""))
            if u == "k":
                v *= 1000
            elif u in ("lakh", "lac"):
                v *= 100000
            return v

        v1 = _parse(range_match.group(1) or range_match.group(5), range_match.group(2) or range_match.group(6))
        v2 = _parse(range_match.group(3) or range_match.group(7), range_match.group(4) or range_match.group(8))
        if v1 is not None and v2 is not None:
            intent["budget_min"] = min(v1, v2)
            intent["budget_max"] = max(v1, v2)
        else:
            intent["budget_min"] = None
            intent["budget_max"] = None
    else:
        # Check single maximum budget
        amounts = _extract_amounts_from_query(query)
        if amounts:
            intent["budget_min"] = None
            # Prefer an amount that follows an explicit budget keyword
            # ("under 60000") so GPU/model tokens like "RTX 4050" are never
            # mistaken for a price. Falls back to the first amount otherwise.
            intent["budget_max"] = _pick_max_budget_amount(amounts, lowered)
        else:
            intent["budget_min"] = None
            intent["budget_max"] = None

    # 3. REQUIRED SPECS (Only explicitly stated specs, no invented CPU/GPU)
    req_specs: Dict[str, Any] = {}
    ram_m = re.search(r"\b(\d{1,3})\s*gb\s*ram\b|\bwith\s*(\d{1,3})\s*gb\s*ram\b|\bat\s*least\s*(\d{1,3})\s*gb\s*ram\b", lowered)
    if ram_m:
        ram_val = int(ram_m.group(1) or ram_m.group(2) or ram_m.group(3))
        req_specs["ram_min_gb"] = ram_val
    else:
        # Check "16gb ram" or "16 gb" if followed or preceded by memory/RAM
        general_ram = re.search(r"\b(\d{1,3})\s*gb\b", lowered)
        if general_ram and "ram" in lowered:
            req_specs["ram_min_gb"] = int(general_ram.group(1))

    ssd_m = re.search(r"\b(\d{1,4})\s*(gb|tb)\s*ssd\b", lowered)
    if ssd_m:
        cap = int(ssd_m.group(1))
        unit = ssd_m.group(2).upper()
        if unit == "TB":
            cap *= 1024
        req_specs["storage_min_gb"] = cap
        req_specs["storage_type"] = "SSD"
    else:
        hdd_m = re.search(r"\b(\d{1,4})\s*(gb|tb)\s*hdd\b", lowered)
        if hdd_m:
            cap = int(hdd_m.group(1))
            unit = hdd_m.group(2).upper()
            if unit == "TB":
                cap *= 1024
            req_specs["storage_min_gb"] = cap
            req_specs["storage_type"] = "HDD"

    # Age extraction for clothing/apparel (e.g. "boys aged 9 to 10 years")
    age_m = re.search(r"\b(?:aged?|age)\s*(\d+\s*(?:to|-)\s*\d+)\s*(?:years?|yrs?)\b", lowered)
    if not age_m:
        age_m = re.search(r"\b(\d+\s*(?:to|-)\s*\d+)\s*(?:years?|yrs?)\s*old\b", lowered)
    if age_m:
        req_specs["age"] = f"{age_m.group(1).replace(' ', '')} years"

    intent["required_specs"] = req_specs

    # 4. USE CASES
    use_cases = []
    for uc, keywords in _USE_CASE_KEYWORDS.items():
        if any(re.search(rf"\b{re.escape(kw)}\b", lowered) for kw in keywords):
            use_cases.append(uc)
    intent["use_cases"] = use_cases

    # 5. PRIORITY ORDER (Only if explicitly stated)
    priority_order = []
    high_pri_m = re.search(r"\b([a-z_\s]+?)\s+is\s+(?:my\s+)?(?:highest|top|first)\s+priority\b", lowered)
    if high_pri_m:
        first_item = high_pri_m.group(1).strip().replace(" ", "_")
        priority_order.append(first_item)
        after_text = lowered[high_pri_m.end():]
        then_items = re.findall(r"\bthen\s+([a-z_\s]+?)(?:,|$|\.|\band\b)", after_text)
        for ti in then_items:
            ti_norm = ti.strip().replace(" ", "_")
            if ti_norm and ti_norm not in priority_order:
                priority_order.append(ti_norm)
    elif "mainly for gaming" in lowered and "coding is secondary" in lowered:
        priority_order = ["gaming", "coding"]
    elif "gaming is more important than coding" in lowered:
        priority_order = ["gaming", "coding"]
    elif "coding is more important than gaming" in lowered:
        priority_order = ["coding", "gaming"]
    else:
        # General pattern: "X is more important than Y", "mainly for X ... Y is secondary"
        p_comp = re.search(r"\b([a-z_]+)\s+is\s+more\s+important\s+than\s+([a-z_]+)\b", lowered)
        if p_comp:
            priority_order = [p_comp.group(1), p_comp.group(2)]
        else:
            p_main = re.search(r"\bmainly\s+for\s+([a-z_]+).*?([a-z_]+)\s+is\s+secondary\b", lowered)
            if p_main:
                priority_order = [p_main.group(1), p_main.group(2)]
    intent["priority_order"] = priority_order

    # 6. BRANDS (Preferred vs Excluded)
    # Check for excluded brands: "don't want HP or Dell", "no Dell", "not HP", "except Dell"
    excluded = []
    neg_block = re.search(r"\b(?:don't want|do not want|no|not|except|without)\s+([a-z0-9\s,or]+)\b", lowered)
    if neg_block:
        neg_text = neg_block.group(1)
        for b in _KNOWN_BRANDS:
            if re.search(rf"\b{re.escape(b.lower())}\b", neg_text):
                excluded.append(b)
    intent["excluded_brands"] = excluded

    # Preferred brands: explicitly stated brands not in excluded
    preferred = []
    for b in _KNOWN_BRANDS:
        if b not in excluded:
            # Positive pattern: "want an HP", "HP laptop", "by HP"
            if re.search(rf"\b{re.escape(b.lower())}\b", lowered):
                # Ensure it wasn't part of an excluded clause
                if not re.search(rf"\b(?:don't want|do not want|no|not|except|without)\s+[^.]*?\b{re.escape(b.lower())}\b", lowered):
                    preferred.append(b)
    intent["preferred_brands"] = preferred

    # Explicit requirements
    exp_reqs = []
    if req_specs.get("ram_min_gb"):
        exp_reqs.append(f"{req_specs['ram_min_gb']}GB RAM")
    if req_specs.get("storage_min_gb") and req_specs.get("storage_type"):
        exp_reqs.append(f"{req_specs['storage_min_gb']}GB {req_specs['storage_type']}")
    if intent["budget_max"]:
        exp_reqs.append(f"Under ₹{intent['budget_max']:,.0f}")
    if req_specs.get("age"):
        exp_reqs.append(f"Aged {req_specs['age']}")
    intent["explicit_requirements"] = exp_reqs

    return intent

    return intent


def validate_and_sanitize_intent(
    raw_data: Union[str, Dict[str, Any], None],
    user_query: str,
) -> Dict[str, Any]:
    """
    Validation and sanitization layer that strictly enforces all DealFinder intent rules.

    Validation rules:
    1. budget_min must be null if user didn't specify a minimum.
    2. budget_max must not be invented.
    3. category must be a product category (never a use case).
    4. subcategory must not contain use cases.
    5. required_specs must contain only explicitly requested specs (no invented CPU/GPU/etc.).
    6. use_cases must remain separate.
    7. priority_order must remain empty unless explicitly stated in user query.
    8. Reject/repair malformed JSON safely.
    9. Guarantee exact JSON schema return structure.
    """
    clean_q = (user_query or "").strip()
    lowered_q = clean_q.lower()

    # Rule 8: Parse or fallback safely
    parsed: Optional[Dict[str, Any]] = None
    if isinstance(raw_data, str):
        parsed = safe_parse_json(raw_data)
    elif isinstance(raw_data, dict):
        parsed = raw_data

    # If parsing failed or empty, use deterministic extraction
    baseline = _deterministic_extract_intent(clean_q)
    if not parsed:
        return baseline

    out = dict(EXACT_INTENT_SCHEMA)

    # 1. CATEGORY VALIDATION
    cat = parsed.get("category")
    if isinstance(cat, str):
        cat = cat.strip().lower()
        # Ensure category is not a use-case
        if cat in ("gaming", "coding", "college", "engineering", "video_editing", "office", "work"):
            cat = baseline["category"]
        else:
            # Normalize to known canonical category
            matched_canonical = None
            for canon_c, aliases in _KNOWN_CATEGORIES.items():
                if cat == canon_c or cat in aliases:
                    matched_canonical = canon_c
                    break
            cat = matched_canonical or cat
    else:
        cat = baseline["category"]
    out["category"] = cat

    # 2. SUBCATEGORY VALIDATION
    subcat = parsed.get("subcategory")
    if isinstance(subcat, str):
        subcat_clean = subcat.strip().lower()
        # Rule: Do NOT put "Engineering & Coding", "Gaming", "Video Editing", etc. into subcategory
        use_case_phrases = ["engineering", "coding", "video editing", "college", "student", "office"]
        if any(uc in subcat_clean for uc in use_case_phrases) and "gaming laptop" not in subcat_clean and "gaming monitor" not in subcat_clean:
            subcat = None
        elif subcat_clean in ("gaming", "engineering", "coding", "editing"):
            subcat = None
        elif subcat_clean in ("gaming laptop", "ultrabook", "gaming monitor", "smartphone", "shirts", "shirt"):
            subcat = "shirts" if "shirt" in subcat_clean else subcat_clean
        else:
            subcat = baseline["subcategory"]
    else:
        subcat = baseline["subcategory"]
    out["subcategory"] = subcat

    # 3. BUDGET VALIDATION
    # Rule: If user only gives maximum budget, budget_min = null; NEVER convert unspecified min into 0!
    has_range_or_min = bool(
        re.search(r"\b(between|from|above|over|more than|greater than|min|minimum)\b", lowered_q)
    )
    b_min = parsed.get("budget_min")
    if not has_range_or_min or b_min == 0 or b_min == "0":
        out["budget_min"] = None
    elif isinstance(b_min, (int, float)) and b_min > 0:
        out["budget_min"] = float(b_min)
    else:
        out["budget_min"] = baseline["budget_min"]

    # Rule: budget_max must not be invented!
    b_max = parsed.get("budget_max")
    query_amounts = _extract_amounts_from_query(clean_q)
    if not query_amounts:
        out["budget_max"] = None
    elif isinstance(b_max, (int, float)) and b_max > 0:
        # Check if b_max matches any stated amount in query (within rounding)
        stated_amounts = [amt for amt, _, _ in query_amounts]
        if any(abs(b_max - sa) < 1.0 for sa in stated_amounts):
            out["budget_max"] = float(b_max)
        else:
            out["budget_max"] = baseline["budget_max"]
    else:
        out["budget_max"] = baseline["budget_max"]

    out["currency"] = "INR"

    # 4. REQUIRED SPECS VALIDATION
    raw_specs = parsed.get("required_specs") or {}
    clean_specs: Dict[str, Any] = {}

    if isinstance(raw_specs, dict):
        for k, v in raw_specs.items():
            k_lower = k.lower()
            # RAM check
            if "ram" in k_lower:
                if re.search(r"\b\d+\s*gb\b", lowered_q) and "ram" in lowered_q:
                    clean_specs["ram_min_gb"] = int(v) if isinstance(v, (int, float)) else baseline["required_specs"].get("ram_min_gb")
            # Storage check
            elif "storage" in k_lower or "ssd" in k_lower or "hdd" in k_lower:
                if re.search(r"\b\d+\s*(?:gb|tb)\b", lowered_q) and any(w in lowered_q for w in ("ssd", "hdd", "storage", "rom")):
                    if "type" in k_lower:
                        clean_specs["storage_type"] = str(v).upper()
                    else:
                        clean_specs["storage_min_gb"] = int(v) if isinstance(v, (int, float)) else baseline["required_specs"].get("storage_min_gb")
            # CPU check
            elif "cpu" in k_lower or "processor" in k_lower:
                if re.search(r"\b(i[3579]|core|ryzen|m[1234])\b", lowered_q):
                    clean_specs["cpu"] = str(v)
            # GPU check
            elif "gpu" in k_lower or "graphics" in k_lower:
                if re.search(r"\b(rtx|gtx|radeon|dedicated\s*(?:gpu|graphics))\b", lowered_q):
                    clean_specs["gpu"] = str(v)
            # Age specification
            elif "age" in k_lower:
                clean_specs["age"] = str(v)

    if not clean_specs and baseline["required_specs"]:
        clean_specs = baseline["required_specs"]
    elif "storage_type" not in clean_specs and "storage_min_gb" in clean_specs and "ssd" in lowered_q:
        clean_specs["storage_type"] = "SSD"

    if "age" in baseline["required_specs"] and "age" not in clean_specs:
        clean_specs["age"] = baseline["required_specs"]["age"]

    out["required_specs"] = clean_specs

    # 5. USE CASES VALIDATION
    raw_uc = parsed.get("use_cases")
    clean_uc = []
    if isinstance(raw_uc, list):
        for uc in raw_uc:
            if isinstance(uc, str):
                u_norm = uc.strip().lower().replace(" ", "_").replace("-", "_")
                if u_norm in ("engineering_and_coding", "engineering_coding"):
                    clean_uc.extend(["engineering", "coding"])
                elif u_norm in ("college_and_coding", "college_coding"):
                    clean_uc.extend(["college", "coding"])
                elif u_norm in _USE_CASE_KEYWORDS:
                    clean_uc.append(u_norm)
                elif any(kw in u_norm for kw in ("game", "gaming")):
                    clean_uc.append("gaming")
                elif any(kw in u_norm for kw in ("code", "coding", "program")):
                    clean_uc.append("coding")
                elif any(kw in u_norm for kw in ("engineer", "engineering")):
                    clean_uc.append("engineering")
                elif any(kw in u_norm for kw in ("college", "student")):
                    clean_uc.append("college")
                elif any(kw in u_norm for kw in ("video", "edit")):
                    clean_uc.append("video_editing")
    merged_uc = list(dict.fromkeys(clean_uc + baseline["use_cases"]))
    out["use_cases"] = merged_uc

    # 6. PRIORITY ORDER VALIDATION
    has_explicit_priority = bool(
        re.search(r"\b(more\s+important|priority|prioritize|mainly\s+for|secondary|primary)\b", lowered_q)
    )
    raw_pri = parsed.get("priority_order")
    if not has_explicit_priority:
        out["priority_order"] = []
    elif isinstance(raw_pri, list) and raw_pri:
        out["priority_order"] = [
            str(p).strip().lower().replace(" ", "_").replace("-", "_")
            for p in raw_pri
            if str(p).strip()
        ]
    else:
        out["priority_order"] = baseline["priority_order"]

    # 7. BRANDS VALIDATION
    raw_pref = parsed.get("preferred_brands")
    if isinstance(raw_pref, list) and raw_pref:
        out["preferred_brands"] = [str(b).strip() for b in raw_pref if str(b).strip() and str(b).strip().lower() not in [eb.lower() for eb in baseline["excluded_brands"]]]
    else:
        out["preferred_brands"] = baseline["preferred_brands"]

    raw_excl = parsed.get("excluded_brands")
    if isinstance(raw_excl, list) and raw_excl:
        out["excluded_brands"] = [str(b).strip() for b in raw_excl if str(b).strip()]
    else:
        out["excluded_brands"] = baseline["excluded_brands"]

    # Explicit requirements & missing information
    explicit_reqs = list(parsed.get("explicit_requirements") or baseline["explicit_requirements"])
    for req in baseline["explicit_requirements"]:
        if ("aged" in req.lower() or "years" in req.lower()) and req not in explicit_reqs:
            explicit_reqs.append(req)

    out["explicit_requirements"] = explicit_reqs
    out["missing_information"] = parsed.get("missing_information") or baseline["missing_information"]

    return out


def validate_intent_schema(data: Any) -> bool:
    """
    Validates that parsed data adheres to the expected shopping intent JSON schema structure.
    Must be a dictionary containing at minimum 'category', 'budget_max', 'required_specs', 'use_cases'.
    """
    if not isinstance(data, dict):
        return False
    required_keys = {"category", "budget_max", "required_specs", "use_cases"}
    if not required_keys.issubset(data.keys()):
        return False
    if data["category"] is not None and not isinstance(data["category"], str):
        return False
    if not isinstance(data["required_specs"], dict):
        return False
    if not isinstance(data["use_cases"], list):
        return False
    return True


ai_logger = logging.getLogger("dealfinder.ai")


_INTENT_CACHE: Dict[str, Tuple[float, Dict[str, Any]]] = {}
_INTENT_CACHE_TTL_SECONDS = 900.0


async def extract_intent_with_fallback_chain(
    query: str,
    providers: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """
    Primary -> Fallback Chain for Intent Extraction:
    1. SelfHosted Qwen3-8B  <- PRIMARY
    2. NVIDIA              <- FALLBACK
    3. Groq                <- FALLBACK
    4. OpenRouter          <- FALLBACK
    5. OpenCode            <- FALLBACK
    6. Deterministic rules <- BASELINE

    Logs every step strictly per specification:
      [AI] Trying SelfHostedQwen (PRIMARY)
      [AI] SelfHostedQwen succeeded
      [AI] Using Qwen result
      [AI] No fallback required
      [AI] SelfHostedQwen failed: {reason}
      [AI] Falling back to NVIDIA
      ... etc.
    """
    import time
    clean_q = (query or "").strip()
    if not clean_q:
        return _deterministic_extract_intent(clean_q)

    # Safe Intent Cache lookup (only for standard production calls without custom test providers)
    cache_key = clean_q.lower()
    now = time.time()
    if providers is None and cache_key in _INTENT_CACHE:
        cached_ts, cached_intent = _INTENT_CACHE[cache_key]
        if now - cached_ts < _INTENT_CACHE_TTL_SECONDS:
            ai_logger.info("[PERF] Intent extraction: 0 ms (cache hit)")
            return dict(cached_intent)

    # ------------------------------------------------------------------ #
    # 1. SelfHosted Qwen3-8B (PRIMARY)                                   #
    # ------------------------------------------------------------------ #
    ai_logger.info("[AI] Trying SelfHostedQwen (PRIMARY)")
    qwen_provider = (providers or {}).get("self_hosted_qwen")
    if qwen_provider is None:
        try:
            from .providers.self_hosted_qwen_provider import SelfHostedQwenProvider
            qwen_provider = SelfHostedQwenProvider()
        except Exception as init_err:
            ai_logger.debug("[AI] Qwen provider init exception: %s", init_err)
            qwen_provider = None

    qwen_success = False
    if qwen_provider is None or not getattr(qwen_provider, "is_configured", lambda: False)():
        ai_logger.info("[AI] SelfHostedQwen failed: provider not configured / base_url empty")
        ai_logger.info("[AI] Falling back to NVIDIA")
    else:
        try:
            qwen_t0 = time.perf_counter()
            resp = await qwen_provider.generate(
                messages=[{"role": "user", "content": clean_q}],
                temperature=0.0,
            )
            qwen_latency_ms = int((time.perf_counter() - qwen_t0) * 1000)
            ai_logger.info(f"[PERF] Qwen intent extraction: {qwen_latency_ms} ms")
            raw_text = resp.content if resp else None
            if not raw_text or not raw_text.strip():
                raise ValueError("empty response")

            parsed = safe_parse_json(raw_text)
            if parsed is None:
                raise ValueError("malformed JSON in response")

            if not validate_intent_schema(parsed):
                raise ValueError("invalid intent schema")

            sanitized = validate_and_sanitize_intent(parsed, clean_q)
            ai_logger.info("[AI] SelfHostedQwen succeeded")
            ai_logger.info("[AI] Using Qwen result")
            ai_logger.info("[AI] No fallback required")
            _INTENT_CACHE[cache_key] = (now, sanitized)
            return sanitized
        except Exception as exc:
            reason = type(exc).__name__
            if hasattr(exc, "message") and exc.message:
                reason = exc.message
            elif str(exc):
                reason = str(exc)
            ai_logger.info("[AI] SelfHostedQwen failed: %s", reason)
            ai_logger.info("[AI] Falling back to NVIDIA")

    # ------------------------------------------------------------------ #
    # 2. NVIDIA (FALLBACK 1)                                             #
    # ------------------------------------------------------------------ #
    ai_logger.info("[AI] Trying NVIDIA")
    nvidia_provider = (providers or {}).get("nvidia")
    if nvidia_provider is None:
        try:
            from .provider_manager import provider_manager
            nvidia_provider = provider_manager.get_nvidia_provider()
        except Exception as init_err:
            ai_logger.debug("[AI] NVIDIA provider init exception: %s", init_err)
            nvidia_provider = None

    if nvidia_provider is None or not getattr(nvidia_provider, "is_configured", lambda: False)():
        ai_logger.info("[AI] NVIDIA failed: API key not configured")
        ai_logger.info("[AI] Falling back to Groq")
    else:
        try:
            resp = await nvidia_provider.generate(
                messages=build_qwen_intent_messages(clean_q),
                temperature=0.0,
                response_format="json",
            )
            raw_text = resp.content if resp else None
            if not raw_text or not raw_text.strip():
                raise ValueError("empty response")
            parsed = safe_parse_json(raw_text)
            if parsed is None:
                raise ValueError("malformed JSON in response")
            if not validate_intent_schema(parsed):
                raise ValueError("invalid intent schema")
            sanitized = validate_and_sanitize_intent(parsed, clean_q)
            ai_logger.info("[AI] NVIDIA succeeded")
            ai_logger.info("[AI] Using NVIDIA result")
            _INTENT_CACHE[cache_key] = (now, sanitized)
            return sanitized
        except Exception as exc:
            reason = type(exc).__name__
            if hasattr(exc, "message") and exc.message:
                reason = exc.message
            elif str(exc):
                reason = str(exc)
            ai_logger.info("[AI] NVIDIA failed: %s", reason)
            ai_logger.info("[AI] Falling back to Groq")

    # ------------------------------------------------------------------ #
    # 3. Groq (FALLBACK 2)                                               #
    # ------------------------------------------------------------------ #
    ai_logger.info("[AI] Trying Groq")
    groq_provider = (providers or {}).get("groq")
    if groq_provider is None:
        try:
            from .provider_manager import provider_manager
            groq_provider = provider_manager.get_groq_provider()
        except Exception as init_err:
            ai_logger.debug("[AI] Groq provider init exception: %s", init_err)
            groq_provider = None

    if groq_provider is None or not getattr(groq_provider, "is_configured", lambda: False)():
        ai_logger.info("[AI] Groq failed: API key not configured")
        ai_logger.info("[AI] Falling back to OpenRouter")
    else:
        try:
            resp = await groq_provider.generate(
                messages=build_qwen_intent_messages(clean_q),
                temperature=0.0,
                response_format="json",
            )
            raw_text = resp.content if resp else None
            if not raw_text or not raw_text.strip():
                raise ValueError("empty response")
            parsed = safe_parse_json(raw_text)
            if parsed is None:
                raise ValueError("malformed JSON in response")
            if not validate_intent_schema(parsed):
                raise ValueError("invalid intent schema")
            sanitized = validate_and_sanitize_intent(parsed, clean_q)
            ai_logger.info("[AI] Groq succeeded")
            ai_logger.info("[AI] Using Groq result")
            _INTENT_CACHE[cache_key] = (now, sanitized)
            return sanitized
        except Exception as exc:
            reason = type(exc).__name__
            if hasattr(exc, "message") and exc.message:
                reason = exc.message
            elif str(exc):
                reason = str(exc)
            ai_logger.info("[AI] Groq failed: %s", reason)
            ai_logger.info("[AI] Falling back to OpenRouter")

    # ------------------------------------------------------------------ #
    # 4. OpenRouter (FALLBACK 3)                                         #
    # ------------------------------------------------------------------ #
    ai_logger.info("[AI] Trying OpenRouter")
    openrouter_provider = (providers or {}).get("openrouter")
    if openrouter_provider is None:
        try:
            from .provider_manager import provider_manager
            openrouter_provider = provider_manager.get_openrouter_provider()
        except Exception as init_err:
            ai_logger.debug("[AI] OpenRouter provider init exception: %s", init_err)
            openrouter_provider = None

    if openrouter_provider is None or not getattr(openrouter_provider, "is_configured", lambda: False)():
        ai_logger.info("[AI] OpenRouter failed: API key not configured")
        ai_logger.info("[AI] Falling back to OpenCode")
    else:
        try:
            resp = await openrouter_provider.generate(
                messages=build_qwen_intent_messages(clean_q),
                temperature=0.0,
                response_format="json",
            )
            raw_text = resp.content if resp else None
            if not raw_text or not raw_text.strip():
                raise ValueError("empty response")
            parsed = safe_parse_json(raw_text)
            if parsed is None:
                raise ValueError("malformed JSON in response")
            if not validate_intent_schema(parsed):
                raise ValueError("invalid intent schema")
            sanitized = validate_and_sanitize_intent(parsed, clean_q)
            ai_logger.info("[AI] OpenRouter succeeded")
            ai_logger.info("[AI] Using OpenRouter result")
            _INTENT_CACHE[cache_key] = (now, sanitized)
            return sanitized
        except Exception as exc:
            reason = type(exc).__name__
            if hasattr(exc, "message") and exc.message:
                reason = exc.message
            elif str(exc):
                reason = str(exc)
            ai_logger.info("[AI] OpenRouter failed: %s", reason)
            ai_logger.info("[AI] Falling back to OpenCode")

    # ------------------------------------------------------------------ #
    # 5. OpenCode (FALLBACK 4)                                           #
    # ------------------------------------------------------------------ #
    ai_logger.info("[AI] Trying OpenCode")
    opencode_provider = (providers or {}).get("opencode")
    if opencode_provider is None:
        try:
            from .provider_manager import provider_manager
            opencode_provider = provider_manager.get_opencode_provider()
        except Exception as init_err:
            ai_logger.debug("[AI] OpenCode provider init exception: %s", init_err)
            opencode_provider = None

    if opencode_provider is None or not getattr(opencode_provider, "is_configured", lambda: False)():
        ai_logger.info("[AI] OpenCode failed: API key not configured")
        ai_logger.info("[AI] All AI providers failed, using deterministic rule-based extraction")
    else:
        try:
            resp = await opencode_provider.generate(
                messages=build_qwen_intent_messages(clean_q),
                temperature=0.0,
                response_format="json",
            )
            raw_text = resp.content if resp else None
            if not raw_text or not raw_text.strip():
                raise ValueError("empty response")
            parsed = safe_parse_json(raw_text)
            if parsed is None:
                raise ValueError("malformed JSON in response")
            if not validate_intent_schema(parsed):
                raise ValueError("invalid intent schema")
            sanitized = validate_and_sanitize_intent(parsed, clean_q)
            ai_logger.info("[AI] OpenCode succeeded")
            ai_logger.info("[AI] Using OpenCode result")
            _INTENT_CACHE[cache_key] = (now, sanitized)
            return sanitized
        except Exception as exc:
            reason = type(exc).__name__
            if hasattr(exc, "message") and exc.message:
                reason = exc.message
            elif str(exc):
                reason = str(exc)
            ai_logger.info("[AI] OpenCode failed: %s", reason)
            ai_logger.info("[AI] All AI providers failed, using deterministic rule-based extraction")

    # ------------------------------------------------------------------ #
    # 6. Deterministic Rule-Based Extraction (BASELINE)                  #
    # ------------------------------------------------------------------ #
    det_res = _deterministic_extract_intent(clean_q)
    _INTENT_CACHE[cache_key] = (now, det_res)
    return det_res


async def extract_intent_qwen_service(
    query: str,
    qwen_provider: Any = None,
) -> Dict[str, Any]:
    """
    Backwards-compatible wrapper delegating to extract_intent_with_fallback_chain.
    """
    providers = {"self_hosted_qwen": qwen_provider} if qwen_provider else None
    return await extract_intent_with_fallback_chain(query, providers=providers)


def build_qwen_followup_messages(
    conversation_state_dict: Dict[str, Any],
    follow_up_message: str,
) -> List[Dict[str, str]]:
    sys_prompt = (
        "You are DealFinder's multi-turn conversational shopping intent engine.\n"
        "Given the current conversation state and the user's follow-up message, extract ONLY the structured changes (delta) or classify the follow-up intent.\n\n"
        "RULES:\n"
        "1. If the message starts a completely independent search for a new category (e.g. laptop -> smartphone), return:\n"
        '   {"action": "NEW_SEARCH", "is_new_search": true, "delta": {}}\n'
        "2. If the user asks about product capabilities or workloads (e.g. 'can this run heavy ai models locally?', 'is this good for gaming?', 'can it edit 4k video?'):\n"
        '   {"action": "PRODUCT_CAPABILITY_QUESTION", "is_new_search": false, "delta": {}}\n'
        "3. If the user asks about product specifications or hardware (e.g. 'does it have a dedicated GPU?', 'how much RAM does this have?', 'what is the display refresh rate?'):\n"
        '   {"action": "PRODUCT_SPECIFICATION_QUESTION", "is_new_search": false, "delta": {}}\n'
        "4. If the user refers to or asks about an existing product (e.g. 'what about the second one?', 'is the first HP option good for gaming?'):\n"
        '   {"action": "PRODUCT_QUESTION", "is_new_search": false, "referenced_product_index": null, "delta": {}}\n'
        "5. If comparing products (e.g. 'compare first and second options'):\n"
        '   {"action": "COMPARISON", "is_new_search": false, "delta": {}}\n'
        "6. If asking for explanation (e.g. 'why did you recommend the first one?'):\n"
        '   {"action": "EXPLANATION", "is_new_search": false, "delta": {}}\n'
        "7. If asking for alternative (e.g. 'show me another one', 'give me an alternative'):\n"
        '   {"action": "ALTERNATIVE_REQUEST", "is_new_search": false, "delta": {}}\n'
        "8. If brand constraint changed (e.g. 'what about HP?', 'same requirements but HP'):\n"
        '   {"action": "BRAND_FILTER", "is_new_search": false, "delta": {"preferred_brands": ["HP"]}}\n'
        "9. If budget constraint changed (e.g. 'what if I increase my budget to ₹70,000?'):\n"
        '   {"action": "SPEC_UPDATE", "is_new_search": false, "delta": {"budget_max": 70000}}\n'
        "10. If priority changed (e.g. 'gaming is more important to me than coding'):\n"
        '   {"action": "PRIORITY_CHANGE", "is_new_search": false, "delta": {"priority_order": ["gaming"], "use_cases_add": ["gaming"]}}\n'
        "11. If asking for a cheaper option (e.g. 'show me a cheaper one'):\n"
        '   {"action": "CHEAPER_OPTION", "is_new_search": false, "delta": {}}\n'
        "12. Return ONLY valid JSON."
    )
    user_prompt = (
        f"Current Conversation State:\n{json.dumps(conversation_state_dict, indent=2)}\n\n"
        f"Follow-up Message: '{follow_up_message}'\n\n"
        f"Output JSON delta:"
    )
    return [
        {"role": "system", "content": sys_prompt},
        {"role": "user", "content": user_prompt},
    ]


async def extract_follow_up_delta_with_fallback_chain(
    conversation_state_dict: Dict[str, Any],
    follow_up_message: str,
    providers: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """
    Extracts structured delta for follow-up turns using the Qwen fallback chain:
    1. SelfHosted Qwen3-8B
    2. NVIDIA
    3. Groq
    4. OpenRouter
    5. OpenCode
    6. Deterministic baseline fallback
    """
    clean_msg = (follow_up_message or "").strip()
    messages = build_qwen_followup_messages(conversation_state_dict, clean_msg)

    # 1. SelfHosted Qwen3-8B
    qwen_provider = (providers or {}).get("self_hosted_qwen")
    if qwen_provider is None:
        try:
            from .providers.self_hosted_qwen_provider import SelfHostedQwenProvider
            qwen_provider = SelfHostedQwenProvider()
        except Exception:
            qwen_provider = None

    if qwen_provider and getattr(qwen_provider, "is_configured", lambda: False)():
        try:
            resp = await qwen_provider.generate(messages=messages, temperature=0.0)
            raw = resp.content if resp else None
            parsed = safe_parse_json(raw) if raw else None
            if parsed and isinstance(parsed, dict) and "action" in parsed:
                return parsed
        except Exception as exc:
            ai_logger.info("[AI] Follow-up Qwen failed: %s, falling back to NVIDIA", exc)

    # 2. NVIDIA
    nvidia_provider = (providers or {}).get("nvidia")
    if nvidia_provider is None:
        try:
            from .provider_manager import provider_manager
            nvidia_provider = provider_manager.get_nvidia_provider()
        except Exception:
            nvidia_provider = None

    if nvidia_provider and getattr(nvidia_provider, "is_configured", lambda: False)():
        try:
            resp = await nvidia_provider.generate(messages=messages, temperature=0.0, response_format="json")
            raw = resp.content if resp else None
            parsed = safe_parse_json(raw) if raw else None
            if parsed and isinstance(parsed, dict) and "action" in parsed:
                return parsed
        except Exception as exc:
            ai_logger.info("[AI] Follow-up NVIDIA failed: %s, falling back to Groq", exc)

    # 3. Groq
    groq_provider = (providers or {}).get("groq")
    if groq_provider is None:
        try:
            from .provider_manager import provider_manager
            groq_provider = provider_manager.get_groq_provider()
        except Exception:
            groq_provider = None

    if groq_provider and getattr(groq_provider, "is_configured", lambda: False)():
        try:
            resp = await groq_provider.generate(messages=messages, temperature=0.0, response_format="json")
            raw = resp.content if resp else None
            parsed = safe_parse_json(raw) if raw else None
            if parsed and isinstance(parsed, dict) and "action" in parsed:
                return parsed
        except Exception as exc:
            ai_logger.info("[AI] Follow-up Groq failed: %s, falling back to OpenRouter", exc)

    # 4. OpenRouter
    openrouter_provider = (providers or {}).get("openrouter")
    if openrouter_provider is None:
        try:
            from .provider_manager import provider_manager
            openrouter_provider = provider_manager.get_openrouter_provider()
        except Exception:
            openrouter_provider = None

    if openrouter_provider and getattr(openrouter_provider, "is_configured", lambda: False)():
        try:
            resp = await openrouter_provider.generate(messages=messages, temperature=0.0, response_format="json")
            raw = resp.content if resp else None
            parsed = safe_parse_json(raw) if raw else None
            if parsed and isinstance(parsed, dict) and "action" in parsed:
                return parsed
        except Exception as exc:
            ai_logger.info("[AI] Follow-up OpenRouter failed: %s, falling back to OpenCode", exc)

    # 5. OpenCode
    opencode_provider = (providers or {}).get("opencode")
    if opencode_provider is None:
        try:
            from .provider_manager import provider_manager
            opencode_provider = provider_manager.get_opencode_provider()
        except Exception:
            opencode_provider = None

    if opencode_provider and getattr(opencode_provider, "is_configured", lambda: False)():
        try:
            resp = await opencode_provider.generate(messages=messages, temperature=0.0, response_format="json")
            raw = resp.content if resp else None
            parsed = safe_parse_json(raw) if raw else None
            if parsed and isinstance(parsed, dict) and "action" in parsed:
                return parsed
        except Exception as exc:
            ai_logger.info("[AI] Follow-up OpenCode failed: %s, falling back to deterministic baseline", exc)

    # 6. Fallback to None (caller will execute rule-based classification)
    return {}
