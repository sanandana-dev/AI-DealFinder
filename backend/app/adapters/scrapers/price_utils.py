"""
Turns messy price text scraped off a page into a float, or None if it can't
be confidently parsed. Per the product's core rule: an unparseable price
must never be guessed at — the caller should drop the field rather than
invent a number.
"""
from __future__ import annotations

import re
from typing import Optional

_CURRENCY_PRICE_RE = re.compile(r"(?:₹|rs\.?|inr)\s*([\d,]+(?:\.\d{1,2})?)", re.I)
_BARE_NUMBER_RE = re.compile(r"\b(\d[\d,]{2,})(?:\.\d{1,2})?\b")
_DISCOUNT_RE = re.compile(r"(\d{1,3}(?:\.\d+)?)\s*%\s*(?:off|discount)?", re.I)


def parse_price(text: Optional[str]) -> Optional[float]:
    if not text:
        return None
    text = text.replace("\xa0", " ").strip()
    if any(bad in text.lower() for bad in ("sold out", "unavailable", "out of stock")):
        return None

    # (a) Explicit currency-marked amount (₹/Rs/INR)
    m = _CURRENCY_PRICE_RE.search(text)
    if m:
        digits = m.group(1).replace(",", "")
        try:
            val = float(digits)
            return val if val > 0 else None
        except ValueError:
            return None

    # (b) Bare number ONLY if the entire stripped text is a number
    # (e.g. keeps parse_price("59,999") == 59999.0, rejects "894° Boat Rockerz")
    stripped = text.replace(",", "").strip()
    if re.fullmatch(r"\d+(?:\.\d{1,2})?", stripped):
        try:
            val = float(stripped)
            return val if val > 0 else None
        except ValueError:
            return None

    return None


def parse_discount_pct(text: Optional[str]) -> Optional[float]:
    if not text:
        return None
    m = _DISCOUNT_RE.search(text)
    if not m:
        return None
    try:
        return float(m.group(1))
    except ValueError:
        return None
