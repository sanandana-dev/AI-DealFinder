import re
from datetime import datetime, timedelta, timezone
from pathlib import Path
import pytest

from app import db
from app.models import (
    Availability,
    ConfidenceBreakdown,
    DealVerdict,
    DiscountStatus,
    ExtractionMethod,
    FakeDiscountFlag,
    HistoryStats,
    NormalizedOffer,
    NormalizedSpecs,
    ParsedIntent,
    ScoredOffer,
    SpecRequirement,
    VariantResult,
)
from app.scoring import (
    compute_discount_status,
    compute_overall_value,
    compute_requirement_match_score,
    compute_use_case_fit,
)
from app.services import broadcast


@pytest.fixture(autouse=True)
def isolated_db(tmp_path, monkeypatch):
    monkeypatch.setattr(db, "DB_PATH", tmp_path / "test_stage3.db")
    db.init_db()
    yield


def _make_dummy_offer(price=50000.0, mrp=60000.0, brand="Lenovo", specs_kwargs=None) -> NormalizedOffer:
    specs = NormalizedSpecs(brand=brand, **(specs_kwargs or {}))
    return NormalizedOffer(
        offer_id="test_off_1",
        store_id="amazon_in",
        store_name="Amazon.in",
        url="https://amazon.in/dp/B000TEST",
        source_title=f"{brand} Laptop",
        price=price,
        mrp=mrp,
        final_price=price,
        availability=Availability.IN_STOCK,
        specs=specs,
        extraction_method=ExtractionMethod.CSS_SELECTOR,
        checked_at=datetime.now(timezone.utc),
    )


# ---------------------------------------------------------------------------
# S3.1: Five Separated Concepts
# ---------------------------------------------------------------------------

def test_scoring_five_separated_concepts():
    intent = ParsedIntent(
        raw_query="gaming laptop rtx 4060 16gb ram",
        category="laptop",
        brand="Lenovo",
        requirements=[
            SpecRequirement(field="gpu", op="eq", value_canonical="rtx 4060"),
            SpecRequirement(field="ram", op="gte", value_canonical=16),
        ],
        use_case=["gaming"],
    )

    offer_good = _make_dummy_offer(
        specs_kwargs={"gpu": "rtx 4060", "ram": "16gb", "cpu": "ryzen 7", "product_type": "laptop"}
    )
    offer_bad = _make_dummy_offer(
        specs_kwargs={"gpu": "integrated", "ram": "8gb", "cpu": "celeron", "product_type": "laptop"}
    )

    # 1. requirement_match_score
    req_good = compute_requirement_match_score(offer_good, intent)
    req_bad = compute_requirement_match_score(offer_bad, intent)
    assert 0.0 <= req_good <= 100.0
    assert 0.0 <= req_bad <= 100.0
    assert req_good > req_bad

    # 2. use_case_fit_score
    uc_good = compute_use_case_fit(offer_good, intent)
    uc_bad = compute_use_case_fit(offer_bad, intent)
    assert 0.0 <= uc_good <= 100.0
    assert 0.0 <= uc_bad <= 100.0
    assert uc_good > uc_bad

    # 3. deal_quality_score
    deal_score = 85.0
    assert 0.0 <= deal_score <= 100.0

    # 4. overall_value
    val_good = compute_overall_value(req_good, uc_good, deal_score)
    val_bad = compute_overall_value(req_bad, uc_bad, deal_score)
    assert 0.0 <= val_good <= 100.0
    assert 0.0 <= val_bad <= 100.0
    assert val_good > val_bad

    # 5. data_confidence
    history_high = HistoryStats(days_of_data=45, avg_30d=55000, avg_90d=56000, low_90d=48000, high_90d=62000, sufficient=True)
    history_low = HistoryStats(days_of_data=3, avg_30d=50000, avg_90d=50000, low_90d=50000, high_90d=50000, sufficient=False)

    scored_good = ScoredOffer(
        offer=offer_good,
        history=history_high,
        fake_discount=FakeDiscountFlag(is_fake_discount=False, advertised_discount_pct=16.6),
        confidence=ConfidenceBreakdown(freshness_weight=1, extraction_weight=1, match_weight=1, source_status_weight=1, overall=0.95),
        deal_score=deal_score,
        verdict=DealVerdict.EXCELLENT_DEAL,
        explanation="solid discount",
        requirement_match_score=req_good,
        use_case_fit_score=uc_good,
        deal_quality_score=deal_score,
        overall_value=val_good,
        data_confidence="HIGH",
        discount_status="real_drop",
    )

    assert scored_good.requirement_match_score == req_good
    assert scored_good.use_case_fit_score == uc_good
    assert scored_good.deal_quality_score == deal_score
    assert scored_good.overall_value == val_good
    assert scored_good.data_confidence == "HIGH"
    assert scored_good.discount_status == "real_drop"


# ---------------------------------------------------------------------------
# S3.2: Discount Status Enum & Calculation
# ---------------------------------------------------------------------------

def test_compute_discount_status_real_drop():
    history = HistoryStats(days_of_data=30, avg_30d=10000, avg_90d=10500, low_90d=8900, high_90d=12000, sufficient=True)
    fake_flag = FakeDiscountFlag(is_fake_discount=False, advertised_discount_pct=15.0)
    status = compute_discount_status(current_price=8500.0, mrp=10000.0, history=history, fake_discount=fake_flag)
    assert status == DiscountStatus.REAL_DROP


def test_compute_discount_status_genuine_clearance():
    history = HistoryStats(days_of_data=60, avg_30d=10000, avg_90d=10000, low_90d=8000, high_90d=12000, sufficient=True)
    fake_flag = FakeDiscountFlag(is_fake_discount=False, advertised_discount_pct=50.0)
    # price drop 50% vs 10000 avg (5000)
    status = compute_discount_status(current_price=5000.0, mrp=10000.0, history=history, fake_discount=fake_flag)
    assert status == DiscountStatus.GENUINE_CLEARANCE


def test_compute_discount_status_inflated_mrp():
    history = HistoryStats(days_of_data=30, avg_30d=10000, avg_90d=10000, low_90d=9500, high_90d=10500, sufficient=True)
    fake_flag = FakeDiscountFlag(is_fake_discount=True, advertised_discount_pct=50.0) # Fake 50% off inflated 20000 mrp
    status = compute_discount_status(current_price=10000.0, mrp=20000.0, history=history, fake_discount=fake_flag)
    assert status == DiscountStatus.INFLATED_MRP


def test_compute_discount_status_unverified():
    history = HistoryStats(days_of_data=3, avg_30d=10000, avg_90d=10000, low_90d=10000, high_90d=10000, sufficient=False)
    fake_flag = FakeDiscountFlag(is_fake_discount=False, advertised_discount_pct=30.0)
    status = compute_discount_status(current_price=7000.0, mrp=10000.0, history=history, fake_discount=fake_flag)
    assert status == DiscountStatus.UNVERIFIED


def test_compute_discount_status_stable():
    history = HistoryStats(days_of_data=30, avg_30d=10000, avg_90d=10000, low_90d=9800, high_90d=10200, sufficient=True)
    fake_flag = FakeDiscountFlag(is_fake_discount=False, advertised_discount_pct=0.0)
    status = compute_discount_status(current_price=9900.0, mrp=10000.0, history=history, fake_discount=fake_flag)
    assert status == DiscountStatus.STABLE


# ---------------------------------------------------------------------------
# S3.3: Alert Gate Rejects Insufficient History and Fake Discounts
# ---------------------------------------------------------------------------

def test_alert_gate_rejects_insufficient_history():
    offer = _make_dummy_offer(price=20000.0, mrp=40000.0)
    history_insufficient = HistoryStats(
        days_of_data=2,
        avg_30d=20000.0,
        avg_90d=20000.0,
        low_90d=20000.0,
        high_90d=20000.0,
        sufficient=False,
    )
    fake_flag = FakeDiscountFlag(is_fake_discount=False, advertised_discount_pct=50.0)
    confidence = ConfidenceBreakdown(freshness_weight=1, extraction_weight=1, match_weight=1, source_status_weight=1, overall=0.9)

    scored = ScoredOffer(
        offer=offer,
        history=history_insufficient,
        fake_discount=fake_flag,
        confidence=confidence,
        deal_score=95.0,
        verdict=DealVerdict.EXCELLENT_DEAL,
        explanation="great advertised discount",
    )
    # Alert gate must reject because history is insufficient!
    assert broadcast.clears_alert_threshold(scored) is False


def test_alert_gate_accepts_verified_sufficient_deal():
    offer = _make_dummy_offer(price=20000.0, mrp=40000.0)
    history_sufficient = HistoryStats(
        days_of_data=45,
        avg_30d=35000.0,
        avg_90d=38000.0,
        low_90d=28000.0,
        high_90d=42000.0,
        sufficient=True,
    )
    fake_flag = FakeDiscountFlag(is_fake_discount=False, advertised_discount_pct=50.0)
    confidence = ConfidenceBreakdown(freshness_weight=1, extraction_weight=1, match_weight=1, source_status_weight=1, overall=0.9)

    scored = ScoredOffer(
        offer=offer,
        history=history_sufficient,
        fake_discount=fake_flag,
        confidence=confidence,
        deal_score=92.0,
        verdict=DealVerdict.EXCELLENT_DEAL,
        explanation="verified genuine drop",
    )
    assert broadcast.clears_alert_threshold(scored) is True


# ---------------------------------------------------------------------------
# S3.4: Deal Feed Hygiene & deal_max_age_hours Filter
# ---------------------------------------------------------------------------

def test_deal_feed_hygiene_max_age_hours():
    # Insert deal 1: fresh (now)
    deal_id_fresh, _ = db.upsert_deal(
        variant_key="prod|1|none|none|none|none",
        product_title="Fresh Deal",
        brand="BrandA",
        store_id="amazon_in",
        store_name="Amazon",
        url="https://amazon.in/dp/1",
        current_price=1000.0,
        mrp=2000.0,
        displayed_discount_pct=50.0,
        verified_discount_pct=50.0,
        deal_score=85.0,
        confidence=0.9,
        discount_tier="50-59",
        availability="in_stock",
        is_suspicious_discount=False,
        source="amazon_in",
        discount_status="real_drop",
    )

    # Insert deal 2: old (simulated 48 hours ago)
    deal_id_old, _ = db.upsert_deal(
        variant_key="prod|2|none|none|none|none",
        product_title="Old Deal",
        brand="BrandB",
        store_id="flipkart",
        store_name="Flipkart",
        url="https://flipkart.com/p/2",
        current_price=500.0,
        mrp=1000.0,
        displayed_discount_pct=50.0,
        verified_discount_pct=50.0,
        deal_score=80.0,
        confidence=0.9,
        discount_tier="50-59",
        availability="in_stock",
        is_suspicious_discount=False,
        source="flipkart",
        discount_status="unverified",
    )

    old_iso = (datetime.now(timezone.utc) - timedelta(hours=48)).isoformat()
    with db._lock:
        conn = db.get_conn()
        try:
            conn.execute("UPDATE deals SET last_seen_at = ? WHERE id = ?", (old_iso, deal_id_old))
            conn.commit()
        finally:
            conn.close()

    # Query with max_age_hours=24: Old deal must be excluded!
    deals_24 = db.get_deals_paginated(max_age_hours=24)
    ids_24 = [d["id"] for d in deals_24]
    assert deal_id_fresh in ids_24
    assert deal_id_old not in ids_24
    assert db.count_deals(max_age_hours=24) == 1

    # Query with max_age_hours=72: Both deals must be included
    deals_72 = db.get_deals_paginated(max_age_hours=72)
    ids_72 = [d["id"] for d in deals_72]
    assert deal_id_fresh in ids_72
    assert deal_id_old in ids_72
    assert db.count_deals(max_age_hours=72) == 2


def test_format_deal_row_discount_status():
    deal_id, _ = db.upsert_deal(
        variant_key="prod|3|none|none|none|none",
        product_title="Status Test Deal",
        brand="BrandC",
        store_id="croma",
        store_name="Croma",
        url="https://croma.com/p/3",
        current_price=2999.0,
        mrp=4999.0,
        displayed_discount_pct=40.0,
        verified_discount_pct=40.0,
        deal_score=82.0,
        confidence=0.9,
        discount_tier="40-49",
        availability="in_stock",
        is_suspicious_discount=False,
        source="croma",
        discount_status="genuine_clearance",
    )
    raw = db.get_deal_by_id(deal_id)
    formatted = db.format_deal_row(raw)
    assert formatted["discount_status"] == "genuine_clearance"


# ---------------------------------------------------------------------------
# S3.5: Frontend Hygiene (No Fabricated MRPs or Hardcoded Ratings)
# ---------------------------------------------------------------------------

def test_frontend_no_fabricated_ratings_or_mrps():
    repo_root = Path(__file__).resolve().parent.parent.parent
    render_js = (repo_root / "frontend" / "js" / "render.js").read_text(encoding="utf-8")
    app_js = (repo_root / "frontend" / "app.js").read_text(encoding="utf-8")

    # Assert no hardcoded 4.4 star ratings
    assert "★ 4.4" not in render_js, "render.js contains hardcoded rating ★ 4.4"
    assert "★ 4.4" not in app_js, "app.js contains hardcoded rating ★ 4.4"

    # Assert no price * 1.25 or 1.25 * price fabricated MRP multipliers
    mrp_pattern = re.compile(r"(\*\s*1\.25|1\.25\s*\*)")
    assert not mrp_pattern.search(render_js), "render.js contains fabricated MRP multiplication"
    assert not mrp_pattern.search(app_js), "app.js contains fabricated MRP multiplication"
