"""
Phase 6: Validation & Normalization Pipeline.

Every scraped/ingested offer passes through this gate before a
`PriceObservation` is persisted to PostgreSQL.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Optional
from urllib.parse import urlparse

from ..models import NormalizedSpecs, RawOffer
from ..normalize import is_valid_product_url, normalize_offer_specs
from ..taxonomy import classify_product_type, is_accessory


@dataclass
class ValidationDecision:
    accepted: bool
    needs_reverification: bool = False
    rejection_reason: Optional[str] = None
    cleaned_mrp: Optional[float] = None
    specs: Optional[NormalizedSpecs] = None
    detected_product_type: Optional[str] = None


def validate_and_normalize_offer(
    offer: RawOffer,
    *,
    expected_domain: Optional[str] = None,
    evidence_id: Optional[int] = None,
    require_evidence: bool = True,
    last_observed_price: Optional[float] = None,
    max_price_drop_pct: float = 45.0,
    max_price_spike_pct: float = 100.0,
    reject_accessories_for_category: Optional[str] = None,
) -> ValidationDecision:
    # 1. Required fields & URL domain check
    if not is_valid_product_url(offer.url):
        return ValidationDecision(accepted=False, rejection_reason="invalid_product_url")

    if expected_domain:
        host = urlparse(offer.url).netloc.lower().removeprefix("www.")
        exp = expected_domain.lower().removeprefix("www.")
        if host != exp and not host.endswith("." + exp):
            return ValidationDecision(accepted=False, rejection_reason=f"domain_mismatch:{host}")

    if not offer.source_title or not offer.source_title.strip():
        return ValidationDecision(accepted=False, rejection_reason="missing_title")

    price = getattr(offer, "final_price", None)
    if price is None:
        price = offer.raw_price
    if price is None or price <= 0:
        return ValidationDecision(accepted=False, rejection_reason="non_positive_price")

    if (offer.currency or "INR").upper() != "INR":
        return ValidationDecision(accepted=False, rejection_reason="unsupported_currency")

    if require_evidence and evidence_id is None:
        return ValidationDecision(accepted=False, rejection_reason="missing_evidence_ref")

    # 2. MRP sanity check: MRP >= price (else drop MRP, never fix price)
    cleaned_mrp = offer.mrp
    if cleaned_mrp is not None and cleaned_mrp < price:
        cleaned_mrp = None

    # 3. Accessory/category check
    detected_pt = classify_product_type(offer.source_title, price=price)
    if reject_accessories_for_category in ("smartphones", "laptops", "tvs", "audio"):
        if detected_pt and is_accessory(detected_pt):
            return ValidationDecision(accepted=False, rejection_reason=f"accessory_rejected:{detected_pt}")

    # 4. Conservative normalization (unknown stays None)
    specs = normalize_offer_specs(offer)

    # 5. Outlier price jump check vs last observation -> flag for re-verification
    if last_observed_price is not None and last_observed_price > 0:
        delta_pct = ((price - last_observed_price) / last_observed_price) * 100.0
        if delta_pct <= -max_price_drop_pct or delta_pct >= max_price_spike_pct:
            return ValidationDecision(
                accepted=False,
                needs_reverification=True,
                rejection_reason=f"outlier_price_change:{delta_pct:.1f}%",
                cleaned_mrp=cleaned_mrp,
                specs=specs,
                detected_product_type=detected_pt,
            )

    return ValidationDecision(
        accepted=True,
        needs_reverification=False,
        cleaned_mrp=cleaned_mrp,
        specs=specs,
        detected_product_type=detected_pt,
    )
