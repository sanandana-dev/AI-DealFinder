"""
Phase 8: Bank & Credit-Card Offers Service.

- Computes effective price ONLY when terms are deterministic (flat or percent
  with optional min_transaction and max_discount_cap, and not expired).
- Non-deterministic offers show raw terms text without a computed price.
- Automatically expires offers past `valid_to` or stale observation window.
- Never mixed into price_observations or verified-discount calculations.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Optional

from sqlalchemy import update
from sqlalchemy.ext.asyncio import AsyncSession

from ..pg_models import BankOffer


@dataclass(frozen=True)
class EffectiveOfferResult:
    applicable: bool
    effective_price: Optional[float]
    saving: float
    conditional_label: str
    terms_text: str


def compute_effective_price(
    price: float,
    offer: BankOffer,
    *,
    now: Optional[datetime] = None,
) -> EffectiveOfferResult:
    t = now or datetime.now(timezone.utc)

    if not offer.is_active:
        return EffectiveOfferResult(False, None, 0.0, "Offer inactive", offer.terms_text)

    if offer.valid_to is not None:
        vt = offer.valid_to if offer.valid_to.tzinfo else offer.valid_to.replace(tzinfo=timezone.utc)
        if t > vt:
            return EffectiveOfferResult(False, None, 0.0, "Offer expired", offer.terms_text)

    if offer.valid_from is not None:
        vf = offer.valid_from if offer.valid_from.tzinfo else offer.valid_from.replace(tzinfo=timezone.utc)
        if t < vf:
            return EffectiveOfferResult(False, None, 0.0, "Offer not yet active", offer.terms_text)

    if not offer.is_deterministic or offer.discount_type not in ("flat", "percent"):
        return EffectiveOfferResult(
            applicable=True,
            effective_price=None,
            saving=0.0,
            conditional_label="Conditional offer — verify terms at checkout",
            terms_text=offer.terms_text,
        )

    if offer.min_transaction is not None and price < offer.min_transaction:
        return EffectiveOfferResult(
            applicable=False,
            effective_price=None,
            saving=0.0,
            conditional_label=f"Requires minimum order ₹{offer.min_transaction:,.0f}",
            terms_text=offer.terms_text,
        )

    if offer.discount_type == "percent":
        raw_saving = price * (offer.discount_value / 100.0)
    else:
        raw_saving = offer.discount_value

    if offer.max_discount_cap is not None:
        raw_saving = min(raw_saving, offer.max_discount_cap)

    saving = round(max(0.0, min(price, raw_saving)), 2)
    eff = round(max(0.0, price - saving), 2)
    return EffectiveOfferResult(
        applicable=True,
        effective_price=eff,
        saving=saving,
        conditional_label=f"Conditional: {offer.bank} {offer.card_type} offer",
        terms_text=offer.terms_text,
    )


async def expire_stale_bank_offers(
    session: AsyncSession,
    *,
    stale_after_hours: int = 72,
    now: Optional[datetime] = None,
) -> int:
    t = now or datetime.now(timezone.utc)
    stale_cutoff = t - timedelta(hours=stale_after_hours)

    res1 = await session.execute(
        update(BankOffer)
        .where(BankOffer.is_active.is_(True), BankOffer.valid_to.is_not(None), BankOffer.valid_to < t)
        .values(is_active=False)
    )
    res2 = await session.execute(
        update(BankOffer)
        .where(BankOffer.is_active.is_(True), BankOffer.observed_at < stale_cutoff)
        .values(is_active=False)
    )
    await session.commit()
    return (res1.rowcount or 0) + (res2.rowcount or 0)
