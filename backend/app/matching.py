"""
Groups NormalizedOffers from different stores into the same product variant
— but only when we're actually confident they're the same thing.

Philosophy: false merges (calling a 128GB and a 256GB "the same product") are
far worse than false splits (showing two cards for what's actually one
product). So every step here is a guardrail-first, deterministic-first
design; fuzzy/semantic matching is only a last resort and never overrides a
hard attribute conflict.
"""
from __future__ import annotations

from typing import Dict, List, Optional, Tuple

from rapidfuzz import fuzz

from .models import NormalizedOffer, NormalizedSpecs

STRICT_FIELDS = ("storage", "ram", "color", "gpu", "screen_size", "cpu", "generation", "bundle", "product_type")


VARIANT_SUFFIX_TOKENS = {
    "pro", "max", "plus", "ultra", "mini", "lite", "fe", "se", "air",
    "neo", "turbo", "gt", "5g", "4g", "+",
}

ELECTRONICS_CATEGORIES = {
    "electronics", "laptops", "laptop", "mobiles", "smartphones",
    "smartphone", "smartphones/mobile phones", "tablets", "audio",
    "headphones", "earbuds", "gaming_laptop", "monitors", "tv",
    "television", "smartwatches", "computers", "pc_components",
}


def specs_conflict(a: NormalizedSpecs, b: NormalizedSpecs) -> Optional[str]:
    """Returns a human-readable reason if two spec sets are provably
    different variants. Returns None if they're compatible (including the
    case where one or both sides simply don't know a field)."""
    if a.brand and b.brand and a.brand.lower() != b.brand.lower():
        return f"brand mismatch: {a.brand} vs {b.brand}"

    # (a) Hard-conflict on variant-suffix tokens
    if a.model and b.model:
        tokens_a = set(re.findall(r"[a-z0-9\+]+", a.model.lower()))
        tokens_b = set(re.findall(r"[a-z0-9\+]+", b.model.lower()))
        sym_diff = tokens_a.symmetric_difference(tokens_b)
        suffix_diff = sym_diff & VARIANT_SUFFIX_TOKENS
        if suffix_diff:
            return f"variant suffix mismatch: {', '.join(sorted(suffix_diff))}"

        # (b) Strict subset model token check prevents merge
        if (tokens_a < tokens_b or tokens_b < tokens_a) and (tokens_a != tokens_b):
            return "model token subset conflict"

    # (c) Strict fields check including screen_size and cpu
    for field in STRICT_FIELDS:
        if field == "bundle":
            a_b = (getattr(a, "bundle", None) or "").lower().strip()
            b_b = (getattr(b, "bundle", None) or "").lower().strip()
            if (a_b or b_b) and a_b != b_b:
                return f"bundle mismatch: {getattr(a, 'bundle', None)} vs {getattr(b, 'bundle', None)}"
            continue
        av, bv = getattr(a, field, None), getattr(b, field, None)
        if not av or not bv:
            continue
        elif field == "screen_size":
            try:
                s_a = float(re.sub(r"[^\d\.]", "", str(av)))
                s_b = float(re.sub(r"[^\d\.]", "", str(bv)))
                if abs(s_a - s_b) >= 0.3:
                    return f"screen_size mismatch: {av} vs {bv}"
            except (ValueError, TypeError):
                if str(av).lower() != str(bv).lower():
                    return f"screen_size mismatch: {av} vs {bv}"
        elif field == "cpu":
            if str(av).lower().strip() != str(bv).lower().strip():
                return f"cpu mismatch: {av} vs {bv}"
        elif str(av).lower() != str(bv).lower():
            return f"{field} mismatch: {av} vs {bv}"
    return None


def clean_title_for_fuzzy(specs: NormalizedSpecs, fallback_title: str) -> str:
    if specs.model:
        return specs.model
    return fallback_title.lower()


def match_score(a: NormalizedOffer, b: NormalizedOffer) -> Tuple[float, str]:
    """Returns (confidence 0-1, method) for whether `a` and `b` are the same
    variant. Never called if specs_conflict() already found a hard mismatch."""
    # Deterministic: shared GTIN/EAN or exact SKU
    if a.gtin_ean and b.gtin_ean and a.gtin_ean == b.gtin_ean:
        return 1.0, "deterministic_gtin"

    if a.sku and b.sku and a.sku.lower() == b.sku.lower() and a.store_id == b.store_id:
        return 1.0, "deterministic_sku"

    # Exact attribute agreement on every known strict field + brand + model token
    a_known = {f: getattr(a.specs, f) for f in STRICT_FIELDS if getattr(a.specs, f)}
    b_known = {f: getattr(b.specs, f) for f in STRICT_FIELDS if getattr(b.specs, f)}
    shared_known = set(a_known) & set(b_known)

    title_a = clean_title_for_fuzzy(a.specs, a.source_title).replace("-", " ")
    title_b = clean_title_for_fuzzy(b.specs, b.source_title).replace("-", " ")
    sort_sim = fuzz.token_sort_ratio(title_a, title_b) / 100.0
    set_sim = fuzz.token_set_ratio(title_a, title_b) / 100.0
    sim = max(sort_sim, set_sim)

    if (
        a.specs.brand and b.specs.brand and a.specs.brand.lower() == b.specs.brand.lower()
        and len(shared_known) >= 2
        and sim >= 0.85
    ):
        return 0.95, "exact_attribute_match"

    if sim >= 0.88:
        return round(sim, 2), "fuzzy_token_sort"

    if sim >= 0.75:
        return round(sim * 0.9, 2), "fuzzy_borderline"

    return 0.0, "no_match"


MATCH_THRESHOLD = 0.75


def group_offers_into_variants(
    offers: List[NormalizedOffer],
    category: Optional[str] = None,
) -> List[List[NormalizedOffer]]:
    """Greedy clustering: an offer joins the first existing group it matches
    confidently with (and doesn't hard-conflict with any member of), else it
    starts a new group. Deterministic by sorting input offers by (store_id, url) (S2.4)."""
    # (d) Deterministic input sorting
    sorted_offers = sorted(offers, key=lambda o: (o.store_id or "", o.url or ""))
    groups: List[List[NormalizedOffer]] = []

    is_non_electronics = bool(
        category and category.lower() not in ELECTRONICS_CATEGORIES
    )

    for offer in sorted_offers:
        placed = False
        for group in groups:
            conflict_found = False
            best_conf, best_method = 0.0, "no_match"
            for member in group:
                if specs_conflict(offer.specs, member.specs):
                    conflict_found = True
                    break

                # (e) Non-electronics categories: merge ONLY on GTIN/SKU or exact normalized title equality
                if is_non_electronics:
                    gtin_match = bool(offer.gtin_ean and member.gtin_ean and offer.gtin_ean == member.gtin_ean)
                    sku_match = bool(offer.sku and member.sku and offer.sku.lower() == member.sku.lower() and offer.store_id == member.store_id)
                    title_match = bool(
                        re.sub(r"\s+", " ", offer.source_title.lower().strip())
                        == re.sub(r"\s+", " ", member.source_title.lower().strip())
                    )
                    if gtin_match or sku_match or title_match:
                        best_conf = 1.0
                        best_method = "deterministic_gtin" if gtin_match else ("deterministic_sku" if sku_match else "exact_title_equality")
                    else:
                        conflict_found = True
                        break
                    continue

                conf, method = match_score(offer, member)
                best_conf = max(best_conf, conf)
                if conf == best_conf:
                    best_method = method

            if conflict_found:
                continue
            if best_conf >= MATCH_THRESHOLD:
                offer.match_confidence = best_conf
                offer.match_method = best_method
                group.append(offer)
                placed = True
                break
        if not placed:
            offer.match_confidence = 1.0
            offer.match_method = "new_variant"
            groups.append([offer])

    return groups


def canonical_title(specs: NormalizedSpecs, fallback: str) -> str:
    parts = []
    if specs.brand:
        parts.append(specs.brand)
    if specs.model:
        parts.append(specs.model.replace("-", " ").title())
    detail = []
    if specs.cpu:
        detail.append(specs.cpu)
    if specs.storage:
        detail.append(specs.storage)
    if specs.ram:
        detail.append(f"{specs.ram} RAM")
    if specs.color_raw:
        detail.append(specs.color_raw)
    elif specs.color:
        detail.append(specs.color.title())
    if specs.gpu:
        detail.append(specs.gpu)
    if specs.screen_size:
        detail.append(specs.screen_size)
    title = " ".join(parts) if parts else fallback
    if detail:
        title += " (" + ", ".join(detail) + ")"
    return title


import logging
import re
from .intel_config import (
    ACCESSORY_KEYWORDS,
    ACCESSORY_MAX_PRICE_RATIO,
    ACCESSORY_MIN_PRICE_RATIO,
    MATCH_SAME_THRESHOLD,
    MATCH_SIMILAR_THRESHOLD,
)

logger = logging.getLogger("dealfinder.matching")

_ACCESSORY_WORD_RE = re.compile(
    r"\b(" + "|".join(re.escape(w) for w in ACCESSORY_KEYWORDS) + r")\b",
    re.IGNORECASE,
)


def accessory_guard_check(
    source_title: str,
    candidate_title: str,
    source_price: Optional[float] = None,
    candidate_price: Optional[float] = None,
) -> Tuple[bool, Optional[str]]:
    """
    Guards against accessories (cases, screen guards, cables) matching actual devices.
    Returns (passes_guard: bool, rejection_reason: Optional[str]).
    """
    src_lower = source_title.lower()
    cand_lower = candidate_title.lower()

    cand_matches = set(_ACCESSORY_WORD_RE.findall(cand_lower))
    src_matches = set(_ACCESSORY_WORD_RE.findall(src_lower))

    # Reject if candidate has accessory words that source does not have
    diff = cand_matches - src_matches
    if diff:
        reason = f"accessory keyword detected in candidate: {', '.join(diff)}"
        logger.debug("[MATCH] Rejection: %s (cand='%s', src='%s')", reason, candidate_title, source_title)
        return False, reason

    # Price ratio bounds check
    if source_price and candidate_price and source_price > 0 and candidate_price > 0:
        ratio = candidate_price / source_price
        if ratio < ACCESSORY_MIN_PRICE_RATIO:
            reason = f"price ratio too low ({ratio:.2f} < {ACCESSORY_MIN_PRICE_RATIO:.2f}), likely accessory"
            logger.debug("[MATCH] Rejection: %s (cand=%.2f, src=%.2f)", reason, candidate_price, source_price)
            return False, reason
        if ratio > ACCESSORY_MAX_PRICE_RATIO:
            reason = f"price ratio too high ({ratio:.2f} > {ACCESSORY_MAX_PRICE_RATIO:.2f}), likely different tier or bundle"
            logger.debug("[MATCH] Rejection: %s (cand=%.2f, src=%.2f)", reason, candidate_price, source_price)
            return False, reason

    return True, None


def classify_match(
    source_offer: NormalizedOffer,
    candidate_offer: NormalizedOffer,
) -> Tuple[str, float, Optional[str]]:
    """
    Classifies candidate offer against source offer:
    Returns (match_class: 'SAME' | 'SIMILAR' | 'NONE', confidence: float, reason_or_method: Optional[str]).
    """
    # 1. Specs conflict hard veto
    conflict = specs_conflict(source_offer.specs, candidate_offer.specs)
    if conflict:
        return "NONE", 0.0, conflict

    # 2. Accessory guard
    passes_guard, guard_reason = accessory_guard_check(
        source_title=source_offer.source_title,
        candidate_title=candidate_offer.source_title,
        source_price=source_offer.final_price,
        candidate_price=candidate_offer.final_price,
    )
    if not passes_guard:
        return "NONE", 0.0, guard_reason

    # 3. Deterministic GTIN or Native ID match
    if (
        source_offer.gtin_ean
        and candidate_offer.gtin_ean
        and source_offer.gtin_ean == candidate_offer.gtin_ean
    ):
        return "SAME", 1.0, "deterministic_gtin"

    if (
        source_offer.sku
        and candidate_offer.sku
        and source_offer.sku.lower() == candidate_offer.sku.lower()
        and source_offer.store_id == candidate_offer.store_id
    ):
        return "SAME", 1.0, "deterministic_sku"

    # 4. Match score
    conf, method = match_score(source_offer, candidate_offer)

    if conf >= MATCH_SAME_THRESHOLD:
        return "SAME", conf, method
    elif conf >= MATCH_SIMILAR_THRESHOLD:
        return "SIMILAR", conf, method
    else:
        return "NONE", conf, "below_similarity_threshold"
