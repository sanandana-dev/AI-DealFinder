from __future__ import annotations

import logging
import re
from typing import Optional

from telegram import Update
from telegram.constants import ChatAction, ParseMode
from telegram.ext import ContextTypes

from .. import db
from ..services.unified_search import unified_search_service
from .formatting import (
    format_categories_list,
    format_category_deals,
    format_deal_card,
    format_help,
    format_no_results,
    format_search_summary,
    format_welcome,
)
from .keyboards import offer_keyboard

logger = logging.getLogger("dealfinder.bot.handlers")

TOP_N_RESULTS = 3

_NL_PREFIXES_RE = re.compile(
    r"^(?:please\s+)?(?:can\s+you\s+)?(?:find\s+(?:me\s+)?|search\s+(?:for\s+)?|best\s+price\s+(?:for\s+|on\s+)?|compare\s+(?:prices\s+for\s+)?|look\s+up\s+|deal\s+(?:for\s+|on\s+)?|where\s+(?:can\s+i\s+buy\s+|to\s+buy\s+)|price\s+of\s+)",
    re.IGNORECASE,
)


def _clean_natural_query(text: str) -> str:
    """Strip conversational phrasing so query reaches the search engine cleanly."""
    t = text.strip()
    # Strip leading /search or /deal if present in free text
    t = re.sub(r"^/(?:search|deal)\s*", "", t, flags=re.IGNORECASE)
    cleaned = _NL_PREFIXES_RE.sub("", t).strip()
    return cleaned if len(cleaned) >= 2 else t


def _track_user(update: Update) -> None:
    if update.effective_user:
        u = update.effective_user
        try:
            db.upsert_telegram_user(
                telegram_user_id=u.id,
                username=u.username,
                first_name=u.first_name,
                last_name=u.last_name,
            )
        except Exception as e:
            logger.debug("Could not record telegram user: %s", e)


async def start_handler(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    _track_user(update)
    if update.message:
        await update.message.reply_html(format_welcome())


async def help_handler(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    _track_user(update)
    if update.message:
        await update.message.reply_html(format_help())


async def _handle_query(update: Update, context: ContextTypes.DEFAULT_TYPE, raw_query: str) -> None:
    _track_user(update)
    if not update.message or not update.effective_chat:
        return

    query = _clean_natural_query(raw_query)
    if len(query) < 2:
        await update.message.reply_text(
            "Which product would you like me to search for? "
            "E.g., \"Samsung M17 5G\" or \"iPhone 16 128GB\"."
        )
        return

    await context.bot.send_chat_action(chat_id=update.effective_chat.id, action=ChatAction.TYPING)

    try:
        response = await unified_search_service.search_product(query)
    except Exception:
        logger.exception("Unified search failed for query=%r", query)
        await update.message.reply_text(
            "Something went wrong searching for that — please try again in a moment."
        )
        return

    cards = unified_search_service.format_telegram_comparison(response, max_products=TOP_N_RESULTS)

    for card_text, markup in cards:
        kwargs = {
            "text": card_text,
            "parse_mode": ParseMode.HTML,
            "disable_web_page_preview": True,
        }
        if markup is not None:
            kwargs["reply_markup"] = markup
        await update.message.reply_text(**kwargs)


async def search_command_handler(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    query = " ".join(context.args) if context.args else ""
    if not query:
        if update.message:
            await update.message.reply_text("Usage: /search <product name>, e.g. /search Samsung M17 5G")
        return
    await _handle_query(update, context, query)


async def deal_command_handler(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    query = " ".join(context.args) if context.args else ""
    if query:
        await _handle_query(update, context, query)
    else:
        await deals_handler(update, context)


async def free_text_handler(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not update.message or not update.message.text:
        return
    await _handle_query(update, context, update.message.text)


async def subscribe_handler(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    _track_user(update)
    if not update.effective_chat or not update.message:
        return
    chat_id = update.effective_chat.id
    db.add_subscriber(chat_id)
    await update.message.reply_text(
        "You're subscribed — I'll send a daily digest of the best verified deals here each morning."
    )


async def unsubscribe_handler(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    _track_user(update)
    if not update.effective_chat or not update.message:
        return
    chat_id = update.effective_chat.id
    db.remove_subscriber(chat_id)
    await update.message.reply_text("Unsubscribed from the daily digest. Send /subscribe any time to turn it back on.")


async def categories_handler(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    _track_user(update)
    if not update.message:
        return
    cats = db.get_all_categories()
    if not cats:
        from ..services.category_scanner import load_category_matrix
        try:
            matrix = load_category_matrix()
            for slug, info in matrix.items():
                db.upsert_category(slug, info.get("display_name", slug), info.get("icon", "🏷️"))
            cats = db.get_all_categories()
        except Exception:
            pass
    await update.message.reply_html(format_categories_list(cats))


async def deals_handler(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    _track_user(update)
    if not update.message:
        return
    rows = db.get_deals_paginated(1, 5, sort_by="deal_score_desc")
    await update.message.reply_html(format_category_deals("Trending Deals", [dict(r) for r in rows]))


async def hotdeals_handler(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    _track_user(update)
    if not update.message:
        return
    rows = db.get_deals_paginated(1, 5, min_discount=50.0, sort_by="discount_desc")
    await update.message.reply_html(format_category_deals("Hot Discounts (50%+ OFF)", [dict(r) for r in rows]))


