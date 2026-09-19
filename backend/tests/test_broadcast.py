from datetime import datetime, timezone

import pytest

from app import db as db_module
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
from app.services import broadcast


@pytest.fixture(autouse=True)
def isolated_db(tmp_path, monkeypatch):
    monkeypatch.setattr(db_module, "DB_PATH", tmp_path / "test.db")
    db_module.init_db()
    yield


def make_scored_offer(price=1000.0, mrp=None, deal_score=90.0, discount_pct=0.0,
                       is_fake=False, availability=Availability.IN_STOCK, store_id="amazon_in",
                       url="https://amazon.in/dp/X"):
    offer = NormalizedOffer(
        offer_id="x", store_id=store_id, store_name="Amazon.in", url=url,
        source_title="Test product", price=price, mrp=mrp, final_price=price,
        availability=availability, specs=NormalizedSpecs(brand="Acme"),
        extraction_method=ExtractionMethod.CSS_SELECTOR, match_confidence=0.9,
        checked_at=datetime.now(timezone.utc),
    )
    return ScoredOffer(
        offer=offer,
        history=HistoryStats(days_of_data=90, avg_30d=1200, avg_90d=1200, low_90d=950, high_90d=1400),
        fake_discount=FakeDiscountFlag(
            is_fake_discount=is_fake, advertised_discount_pct=discount_pct, real_discount_vs_30d_pct=None
        ),
        confidence=ConfidenceBreakdown(freshness_weight=1, extraction_weight=1, match_weight=0.9, source_status_weight=1, overall=0.9),
        deal_score=deal_score,
        verdict=DealVerdict.EXCELLENT_DEAL,
        explanation="test",
    )


def make_variant(**kwargs) -> VariantResult:
    best = make_scored_offer(**kwargs)
    return VariantResult(
        variant_key="acme|test|none|none|none|none",
        canonical_title="Acme Test Product",
        specs=best.offer.specs,
        best_offer=best,
        all_offers=[best],
        total_offers=1,
        sources_checked=1,
    )


# ---------- db: seen_deals dedup ----------

def test_deal_not_seen_until_marked():
    key = broadcast.make_deal_key("amazon_in", "https://amazon.in/dp/X", 999)
    assert db_module.is_deal_seen(key) is False
    db_module.mark_deal_seen(key, "Test", 999, "Amazon.in", "https://amazon.in/dp/X", 90.0)
    assert db_module.is_deal_seen(key) is True


def test_price_change_produces_a_new_deal_key():
    key_a = broadcast.make_deal_key("amazon_in", "https://amazon.in/dp/X", 999)
    key_b = broadcast.make_deal_key("amazon_in", "https://amazon.in/dp/X", 899)
    assert key_a != key_b


# ---------- db: subscribers ----------

def test_subscribe_and_unsubscribe():
    db_module.add_subscriber(111)
    db_module.add_subscriber(222)
    assert set(db_module.list_subscribers()) == {111, 222}
    db_module.remove_subscriber(111)
    assert db_module.list_subscribers() == [222]


# ---------- threshold filtering ----------

def test_high_discount_in_stock_clears_threshold():
    v = make_variant(discount_pct=40.0, deal_score=60.0)  # discount alone should be enough
    assert broadcast.clears_alert_threshold(v.best_offer) is True


def test_high_deal_score_clears_threshold_even_with_low_discount():
    v = make_variant(discount_pct=5.0, deal_score=95.0)
    assert broadcast.clears_alert_threshold(v.best_offer) is True


def test_fake_discount_never_clears_threshold_even_if_flagged_high():
    v = make_variant(discount_pct=60.0, deal_score=95.0, is_fake=True)
    assert broadcast.clears_alert_threshold(v.best_offer) is False


def test_out_of_stock_never_clears_threshold():
    v = make_variant(discount_pct=60.0, deal_score=95.0, availability=Availability.OUT_OF_STOCK)
    assert broadcast.clears_alert_threshold(v.best_offer) is False


def test_mediocre_deal_does_not_clear_threshold():
    v = make_variant(discount_pct=10.0, deal_score=55.0)
    assert broadcast.clears_alert_threshold(v.best_offer) is False


# ---------- end-to-end: select -> dedup -> cap ----------

def test_deals_ready_to_broadcast_dedupes_across_calls():
    v = make_variant(discount_pct=40.0, deal_score=90.0, url="https://amazon.in/dp/ABC", price=999.0)

    first_pass = broadcast.deals_ready_to_broadcast([v])
    assert len(first_pass) == 1

    broadcast.mark_results_seen(first_pass)

    second_pass = broadcast.deals_ready_to_broadcast([v])
    assert len(second_pass) == 0, "same deal at the same price must not be re-broadcast"


def test_deals_ready_to_broadcast_respects_max_cap(monkeypatch):
    from app.config import settings

    monkeypatch.setattr(settings, "max_deals_per_broadcast", 2)
    variants = [
        make_variant(discount_pct=40.0, deal_score=90.0, url=f"https://amazon.in/dp/{i}", price=999.0)
        for i in range(5)
    ]
    result = broadcast.deals_ready_to_broadcast(variants)
    assert len(result) == 2
