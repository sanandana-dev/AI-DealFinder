from datetime import datetime, timezone

from app.bot.formatting import format_deal_card, format_no_results, format_search_summary
from app.models import (
    Availability,
    ConfidenceBreakdown,
    DealVerdict,
    ExtractionMethod,
    FakeDiscountFlag,
    HistoryStats,
    NormalizedOffer,
    NormalizedSpecs,
    ScoredOffer,
    VariantResult,
)


def make_result(is_fake=False, verdict=DealVerdict.EXCELLENT_DEAL, title="Apple iPhone 16 (128GB, Black)") -> VariantResult:
    offer = NormalizedOffer(
        offer_id="x", store_id="amazon_in", store_name="Amazon.in", url="https://amazon.in/dp/X",
        source_title=title, price=58999.0, mrp=79900.0, final_price=58999.0,
        availability=Availability.IN_STOCK, specs=NormalizedSpecs(brand="Apple"),
        extraction_method=ExtractionMethod.CSS_SELECTOR, match_confidence=0.95,
        checked_at=datetime.now(timezone.utc),
    )
    best = ScoredOffer(
        offer=offer,
        history=HistoryStats(days_of_data=90, avg_30d=63500, avg_90d=64000, low_90d=57999, high_90d=68000),
        fake_discount=FakeDiscountFlag(
            is_fake_discount=is_fake, advertised_discount_pct=26.0, real_discount_vs_30d_pct=7.1,
            warning_message="Advertised as 26% off but price is above the 30-day average." if is_fake else None,
        ),
        confidence=ConfidenceBreakdown(freshness_weight=1, extraction_weight=1, match_weight=0.95, source_status_weight=1, overall=0.95),
        deal_score=91.0,
        verdict=verdict,
        explanation="Current price is ₹58,999 on Amazon.in. This is 7.1% below the 30-day average.",
    )
    return VariantResult(
        variant_key="apple|iphone-16|128gb|none|black|none",
        canonical_title=title,
        specs=offer.specs,
        best_offer=best,
        all_offers=[best],
        total_offers=1,
        sources_checked=3,
    )


def test_deal_card_contains_price_and_verdict():
    card = format_deal_card(make_result())
    assert "₹58,999" in card
    assert "Excellent deal" in card
    assert "91" in card


def test_deal_card_escapes_html_in_title():
    card = format_deal_card(make_result(title="<script>alert(1)</script> Product"))
    assert "<script>" not in card
    assert "&lt;script&gt;" in card


def test_deal_card_shows_fake_discount_warning_when_flagged():
    card = format_deal_card(make_result(is_fake=True))
    assert "misleading" in card.lower() or "average" in card.lower()
    assert "⚠️" in card


def test_deal_card_omits_warning_when_not_flagged():
    card = format_deal_card(make_result(is_fake=False))
    assert "⚠️" not in card


def test_search_summary_pluralizes_correctly():
    singular = format_search_summary("x", 1, 3, 3)
    assert "1 verified match" in singular and "matches" not in singular
    summary = format_search_summary("iphone", 3, 3, 2)
    assert "3 verified matches" in summary
    assert "2/3" in summary


def test_no_results_message_is_not_empty():
    msg = format_no_results("some nonsense query")
    assert "some nonsense query" in msg
    assert len(msg) > 10
