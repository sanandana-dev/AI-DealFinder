"""
Unified Product Search Service for DealFinder / DealHunter.

Both Website (FastAPI GET /api/v1/search) and Telegram Bot call this EXACT service.
There is NO separate search pipeline for Telegram.

Pipeline flow:
  Query Understanding -> Multi-Store Search -> Raw Scraping ->
  Product Normalization -> Strict Variant Matching -> Price Comparison ->
  Deal Scoring & Verification -> Shared Canonical Response
"""
from __future__ import annotations

import logging
import time
from datetime import datetime, timezone
from html import escape
from typing import List, Optional, Tuple

from ..config import settings
from ..db_pg import get_async_session_factory
from ..models import SearchResponse, UnifiedProductItem, VariantResult
from ..orchestrator import run_search_with_fallback
from ..search.db_search import DbSearchService

logger = logging.getLogger("dealfinder.unified_search")


def _fmt_inr(n: Optional[float]) -> str:
    if n is None:
        return "N/A"
    return f"₹{n:,.0f}"


def _fmt_time_checked(iso_str: Optional[str]) -> str:
    if not iso_str:
        return datetime.now(timezone.utc).strftime("%I:%M %p UTC")
    try:
        dt = datetime.fromisoformat(iso_str)
        return dt.strftime("%I:%M %p UTC")
    except Exception:
        return str(iso_str)


class UnifiedProductSearchService:
    """The central unified search engine for all clients (Web & Telegram)."""

    def __init__(self) -> None:
        self.logger = logger
        self.db_search = DbSearchService()

    async def search_db_first(self, query: str) -> SearchResponse:
        """Read from PostgreSQL and enqueue a discovery task on miss (never scrapes inline)."""
        factory = get_async_session_factory()
        async with factory() as session:
            resp, _, _ = await self.db_search.search(session, query=query)
            return resp

    async def search_product(self, query: str, use_cache: bool = True) -> SearchResponse:
        """Executes the search pipeline across supported retailers with automatic fallback.

        Measures latency, enforces resilience, and populates both canonical Phase 3
        attributes and grouped variant models.
        """
        start_time = time.perf_counter()
        clean_query = query.strip()

        if not clean_query:
            return SearchResponse(
                query=query,
                status="no_results",
                search_time_ms=0,
                stores_compared=0,
                best_price=None,
                products=[],
                parsed_intent={"raw_query": query},
                sources_checked=0,
                sources_successful=0,
                total_matches=0,
                results=[],
                warnings=["Empty search query."],
            )

        self.logger.info("[UNIFIED_SEARCH] Executing query: %r (cache=%s)", clean_query, use_cache)

        try:
            response = await run_search_with_fallback(clean_query, use_cache=use_cache)
        except Exception as exc:
            self.logger.exception("[UNIFIED_SEARCH] Pipeline error for query %r: %s", clean_query, exc)
            elapsed_ms = int((time.perf_counter() - start_time) * 1000)
            return SearchResponse(
                query=query,
                status="partial",
                search_time_ms=elapsed_ms,
                stores_compared=0,
                best_price=None,
                products=[],
                parsed_intent={"raw_query": clean_query},
                sources_checked=0,
                sources_successful=0,
                source_errors=[str(exc)],
                total_matches=0,
                results=[],
                warnings=["Search encountered a transient issue. Please retry in a few moments."],
            )

        elapsed_ms = int((time.perf_counter() - start_time) * 1000)
        response.search_time_ms = elapsed_ms
        return response

    def format_telegram_comparison(
        self,
        response: SearchResponse,
        max_products: int = 3,
        max_stores_per_product: int = 4,
    ) -> List[Tuple[str, Optional[object]]]:
        """Formats the unified search result into Telegram-ready messages with inline keyboards.

        Follows Phase 10 & 12 specifications:
        Returns a list of (html_text, reply_markup) tuples, one per matched product.
        """
        from ..bot.keyboards import offer_keyboard

        if not response.results:
            msg = (
                f"Couldn't confidently match any product for <b>\"{escape(response.query)}\"</b>.\n\n"
                f"<i>Checked {response.sources_successful}/{response.sources_checked} store sources.</i>\n"
                f"Try specifying storage, brand, or model (e.g. <code>Samsung M17 5G 128GB</code>)."
            )
            return [(msg, None)]

        cards: List[Tuple[str, Optional[object]]] = []

        for vr in response.results[:max_products]:
            best = vr.best_offer
            product_title = vr.canonical_title
            all_offers = sorted(vr.all_offers, key=lambda so: so.offer.final_price)

            lines = [
                f"🔎 <b>{escape(product_title)}</b>",
                "",
                "🛒 <b>Price Comparison:</b>",
            ]

            emojis = ["1️⃣", "2️⃣", "3️⃣", "4️⃣", "5️⃣", "6️⃣"]
            for i, so in enumerate(all_offers[:max_stores_per_product]):
                o = so.offer
                badge = emojis[i] if i < len(emojis) else f"{i+1}️⃣"
                direct_url = getattr(o, "affiliate_url", None) or o.url
                lines.append(f"{badge} <b>{escape(o.store_name)}</b>")
                lines.append(f"   {_fmt_inr(o.final_price)}  ·  <a href=\"{escape(direct_url)}\">🔗 Buy</a>")

            lines.append("")
            lines.append("─────────────")

            best_price_str = _fmt_inr(all_offers[0].offer.final_price if all_offers else best.offer.final_price)
            lines.append(f"💰 <b>Best Price:</b> {best_price_str}")

            if best.fake_discount.advertised_discount_pct and best.fake_discount.advertised_discount_pct > 0:
                lines.append(f"📉 <b>Advertised Discount:</b> {best.fake_discount.advertised_discount_pct:.0f}%")

            unique_stores = len({so.offer.store_id for so in all_offers})
            lines.append(f"🏷️ <b>Stores Compared:</b> {unique_stores}")

            checked_time = _fmt_time_checked(best.offer.checked_at.isoformat() if hasattr(best.offer.checked_at, "isoformat") else str(best.offer.checked_at))
            lines.append(f"⏱ <b>Checked:</b> {checked_time}")

            if best.deal_score is not None and best.deal_score > 0:
                lines.append(f"⭐ <b>Deal Score:</b> {best.deal_score:.0f}/100")
            elif best.deal_score is None:
                lines.append("⭐ <b>Deal Score:</b> History Warming")

            markup = offer_keyboard(vr, max_buttons=max_stores_per_product)
            cards.append(("\n".join(lines), markup))

        return cards


# Global singleton instance
unified_search_service = UnifiedProductSearchService()
