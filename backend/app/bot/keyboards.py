from typing import Optional

try:
    from telegram import InlineKeyboardButton, InlineKeyboardMarkup
    TELEGRAM_AVAILABLE = True
except (ImportError, ModuleNotFoundError):
    InlineKeyboardButton = None  # type: ignore
    InlineKeyboardMarkup = None  # type: ignore
    TELEGRAM_AVAILABLE = False

from ..models import VariantResult


def offer_keyboard(result: VariantResult, max_buttons: int = 4) -> Optional[InlineKeyboardMarkup]:
    """One button per store offer (best price first), capped so the
    keyboard never gets unwieldy on a phone screen."""
    if not TELEGRAM_AVAILABLE or InlineKeyboardMarkup is None or InlineKeyboardButton is None:
        return None

    rows = []
    for scored in result.all_offers[:max_buttons]:
        offer = scored.offer
        target_url = getattr(offer, "affiliate_url", None) or offer.url
        label = f"🛒 {offer.store_name} — ₹{offer.final_price:,.0f}"
        rows.append([InlineKeyboardButton(label, url=target_url)])
    return InlineKeyboardMarkup(rows)
