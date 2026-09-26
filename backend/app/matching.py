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


def specs_conflict(a: NormalizedSpecs, b: NormalizedSpecs) -> Optional[str]:
    """Returns a human-readable reason if two spec sets are provably
    different variants. Returns None if they're compatible (including the
    case where one or both sides simply don't know a field)."""
    if a.brand and b.brand and a.brand.lower() != b.brand.lower():
        return f"brand mismatch: {a.brand} vs {b.brand}"
    for field in STRICT_FIELDS:
        av, bv = getattr(a, field, None), getattr(b, field, None)
        if field == "bundle":
            if (av or bv) and (str(av or "").lower() != str(bv or "").lower()):
                return f"bundle mismatch: {av} vs {bv}"
        elif av and bv and str(av).lower() != str(bv).lower():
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
        # Borderline: in a production system this triggers a semantic
        # embedding check (sentence-transformers cosine similarity). We
        # surface it as a lower-confidence fuzzy match rather than silently
        # promoting or rejecting it.
        return round(sim * 0.9, 2), "fuzzy_borderline"

    return 0.0, "no_match"


MATCH_THRESHOLD = 0.75


def group_offers_into_variants(
    offers: List[NormalizedOffer],
) -> List[List[NormalizedOffer]]:
    """Greedy clustering: an offer joins the first existing group it matches
    confidently with (and doesn't hard-conflict with any member of), else it
    starts a new group. Order-sensitive but deterministic for a given input
    order, and conservative — ties go to "new group", not "merge"."""
    groups: List[List[NormalizedOffer]] = []

    for offer in offers:
        placed = False
        for group in groups:
            conflict_found = False
            best_conf, best_method = 0.0, "no_match"
            for member in group:
                if specs_conflict(offer.specs, member.specs):
                    conflict_found = True
                    break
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
