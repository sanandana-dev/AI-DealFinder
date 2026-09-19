"""
Turns a VariantResult / ScoredOffer into Telegram HTML message text.

Kept free of any `telegram` imports so these are plain, fast unit tests —
formatting correctness shouldn't require a bot token or network access to
verify.
"""
from __future__ import annotations

from datetime import datetime, timezone
from html import escape

from ..models import DealVerdict, VariantResult

VERDICT_EMOJI = {
    DealVerdict.EXCELLENT_DEAL: "🔥",
    DealVerdict.GOOD_DEAL: "🟢",
    DealVerdict.FAIR_PRICE: "🟡",
    DealVerdict.NOT_A_GREAT_DEAL: "⚠️",
    DealVerdict.INSUFFICIENT_DATA: "ℹ️",
}

VERDICT_LABEL = {
    DealVerdict.EXCELLENT_DEAL: "Excellent deal",
    DealVerdict.GOOD_DEAL: "Good deal",
    DealVerdict.FAIR_PRICE: "Fair price",
    DealVerdict.NOT_A_GREAT_DEAL: "Not a great deal",
    DealVerdict.INSUFFICIENT_DATA: "Not enough data to judge",
}


def _fmt_inr(n: float) -> str:
    return f"₹{n:,.0f}"


def format_deal_card(result: VariantResult) -> str:
    """One Telegram HTML card for a single matched product. Telegram's
    supported HTML subset is small (b/i/a/code, no headers/tables), so this
    stays deliberately simple rather than trying to smuggle Markdown
    tables through."""
    best = result.best_offer
    offer = best.offer

    score_str = f"{best.deal_score:.0f}/100" if best.deal_score is not None else "History Warming"
    lines = [
        f"<b>{escape(result.canonical_title)}</b>",
        f"{VERDICT_EMOJI[best.verdict]} <b>{VERDICT_LABEL[best.verdict]}</b>  ·  {score_str}",
        "",
        f"💰 <b>{_fmt_inr(offer.final_price)}</b>" + (f"  <s>{_fmt_inr(offer.mrp)}</s>" if offer.mrp else ""),
        f"🏪 {escape(offer.store_name)} · {result.total_offers} store{'s' if result.total_offers != 1 else ''} compared",
        f"✅ {int(best.confidence.overall * 100)}% confidence",
    ]

    if best.fake_discount.is_fake_discount:
        lines.append(f"⚠️ <i>{escape(best.fake_discount.warning_message or 'Advertised discount looks misleading.')}</i>")

    lines.append("")
    lines.append(escape(best.explanation))

    return "\n".join(lines)


def _fmt_relative_time(dt: datetime) -> str:
    now = datetime.now(timezone.utc)
    diff = (now - dt).total_seconds()
    if diff < 60:
        return "Just now"
    minutes = int(diff // 60)
    if minutes < 60:
        return f"{minutes}m ago"
    hours = int(minutes // 60)
    if hours < 24:
        return f"{hours}h ago"
    return f"{int(hours // 24)}d ago"


def format_alert_card(
    result: VariantResult,
    affiliate_url: Optional[str] = None,
    has_affiliate_link: bool = False,
) -> str:
    """Format an automated broadcast deal alert matching the spec template."""
    from ..scoring import compute_verified_discount

    best = result.best_offer
    offer = best.offer

    # Price & discounts
    curr_str = _fmt_inr(offer.final_price)
    mrp_str = _fmt_inr(offer.mrp) if offer.mrp else "N/A"
    disp_pct = best.fake_discount.advertised_discount_pct
    disp_str = f"{disp_pct:.0f}%" if disp_pct > 0 else "N/A"

    ver_pct, ver_basis = compute_verified_discount(offer.final_price, best.history)
    if ver_pct is not None and ver_pct > 0:
        ver_str = f"{ver_pct:.0f}% ({escape(ver_basis)})"
    elif ver_pct == 0.0:
        ver_str = f"0% ({escape(ver_basis)})"
    else:
        ver_str = "Not enough data yet"

    # Price evidence
    ev_parts = []
    if best.history.avg_30d:
        ev_parts.append(f"30d avg {_fmt_inr(best.history.avg_30d)}")
    if best.history.low_90d:
        ev_parts.append(f"90d low {_fmt_inr(best.history.low_90d)}")
    ev_str = escape(", ".join(ev_parts)) if ev_parts else "First scan for this product"

    # Buy link
    if has_affiliate_link and affiliate_url:
        buy_link = f'<a href="{escape(affiliate_url)}">View on {escape(offer.store_name)}</a> (Affiliate Link)'
    else:
        buy_link = f'<a href="{escape(offer.url)}">View on {escape(offer.store_name)}</a> (Direct Link - No affiliate)'

    checked_time = _fmt_relative_time(offer.checked_at)
    brand_str = escape(offer.specs.brand or "Unknown")
    avail_str = escape(offer.availability.value.replace("_", " ").title())

    lines = [
        "🔥 <b>MASSIVE DEAL FOUND</b>",
        "",
        f"📦 <b>Product:</b> {escape(result.canonical_title)}",
        f"🏷️ <b>Brand:</b> {brand_str}",
        f"💰 <b>Current Price:</b> {curr_str}",
        f"❌ <b>Previous/MRP:</b> {mrp_str}",
        f"📉 <b>Displayed Discount:</b> {disp_str}",
        f"📊 <b>Verified Discount:</b> {ver_str}",
        f"🧠 <b>Deal Confidence:</b> {int(best.confidence.overall * 100)}/100",
        f"🏪 <b>Store:</b> {escape(offer.store_name)}",
        f"📦 <b>Availability:</b> {avail_str}",
        f"🎯 <b>Why this is a deal:</b> {escape(best.explanation)}",
        f"🔎 <b>Price evidence:</b> {ev_str}",
        f"🔗 <b>BUY NOW:</b> {buy_link}",
        f"🕐 <b>Checked:</b> {checked_time}",
    ]

    return "\n".join(lines)


def format_search_summary(query: str, matches: int, sources_checked: int, sources_successful: int) -> str:
    return (
        f"🔎 <b>{escape(query)}</b>\n"
        f"Checked {sources_successful}/{sources_checked} sources · {matches} verified match{'es' if matches != 1 else ''}"
    )


def format_no_results(query: str) -> str:
    return (
        f"Couldn't confidently match any product for \"{escape(query)}\". "
        f"Try being more specific (e.g. include storage/RAM, or a budget like \"under 50000\")."
    )


def format_welcome() -> str:
    return (
        "👋 <b>Welcome to DealFinder</b>\n\n"
        "Send me a product name and I'll compare real prices across stores and tell you "
        "whether it's actually a good deal — not just the cheapest number.\n\n"
        "Try things like:\n"
        "• <code>iPhone 16 128GB</code>\n"
        "• <code>gaming laptop RTX 4050 under 60000</code>\n"
        "• <code>/search wireless headphones under 3000</code>\n\n"
        "I'll also send you a daily digest of the best verified deals each morning "
        "if you're subscribed to alerts in this chat."
    )


def format_help() -> str:
    return (
        "<b>How to use DealFinder</b>\n\n"
        "• Just type a product name, or use <code>/search &lt;query&gt;</code>\n"
        "• <code>/categories</code> — browse deals by category\n"
        "• <code>/deals</code> — top verified deals right now\n"
        "• <code>/hotdeals</code> — deals with 50%+ discount\n"
        "• Add a budget like \"under 60000\" or \"under 5k\"\n"
        "• Add specs like storage/RAM/GPU for tighter matching\n\n"
        "I never invent prices, stock, or discounts — if I'm not confident about something, "
        "I'll say so instead of guessing."
    )


def format_buy_advice(prediction: "PricePrediction") -> str:
    icons = {
        "buy_now": "🟢 BUY NOW",
        "wait": "⏳ WAIT",
        "avoid": "🚫 AVOID",
        "insufficient_data": "ℹ️ INSUFFICIENT DATA",
    }
    verdict = icons.get(prediction.direction, "ℹ️ UNKNOWN")
    return (
        f"{verdict}\n"
        f"<i>{escape(prediction.reasoning)}</i>\n"
        f"<i>⚠️ {escape(prediction.disclaimer)}</i>"
    )


def format_categories_list(categories: list) -> str:
    lines = ["📂 <b>Available Product Categories:</b>\n"]
    for c in categories:
        d = dict(c) if hasattr(c, "keys") else c
        icon = d.get("icon", "🏷️")
        name = d.get("display_name", d.get("slug", ""))
        count = d.get("deal_count", 0)
        lines.append(f"{icon} <b>{escape(name)}</b> — {count} deals")
    return "\n".join(lines)


def format_category_deals(category_title: str, deals: list) -> str:
    if not deals:
        return f"No deals currently available in <b>{escape(category_title)}</b>. Check back soon!"
    lines = [f"🔥 <b>Top Deals in {escape(category_title)}:</b>\n"]
    for i, d in enumerate(deals[:5], start=1):
        item = dict(d) if hasattr(d, "keys") else d
        price = f"₹{item.get('current_price', 0):,.0f}"
        mrp = f"<s>₹{item.get('mrp', 0):,.0f}</s>" if item.get('mrp') else ""
        disc = f"({item.get('displayed_discount_pct', 0):.0f}% OFF)" if item.get('displayed_discount_pct') else ""
        title = escape(item.get('product_title', 'Product'))
        store = escape(item.get('store_name', 'Store'))
        url = item.get('affiliate_url') or item.get('url', '#')
        score = f"Score: {item.get('deal_score'):.0f}/100" if item.get('deal_score') is not None else "Score: History Warming"
        lines.append(f"{i}. <a href=\"{url}\"><b>{title}</b></a>")
        lines.append(f"   {price} {mrp} {disc} · {store} · {score}\n")
    return "\n".join(lines)

