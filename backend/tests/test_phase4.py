"""
Tests for Phase 4: Product Face-Off (Compare), Total Cost v1, and Value Ranking.
"""
import os
import sys
import pytest
from fastapi.testclient import TestClient

sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))

from app.main import app
from app import db as db_module
from app.comparison import build_comparison_explanation, format_faceoff_comparison
from app.value_ranking import is_category_shaped_query, calculate_value_score, rank_by_value
from app.models import ParsedIntent, NormalizedSpecs, VariantResult, ScoredOffer, NormalizedOffer, Availability, ExtractionMethod, HistoryStats, FakeDiscountFlag, ConfidenceBreakdown, DealVerdict
from datetime import datetime, timezone


@pytest.fixture(autouse=True)
def isolated_db(tmp_path, monkeypatch):
    monkeypatch.setattr(db_module, "DB_PATH", tmp_path / "test_phase4.db")
    db_module.init_db()
    yield


client = TestClient(app)


def test_comparison_explanation_tradeoffs():
    prod_a = {"title": "Model A", "price": 50000.0, "deal_score": 85.0}
    prod_b = {"title": "Model B", "price": 60000.0, "deal_score": 70.0}

    expl = build_comparison_explanation(prod_a, prod_b)
    assert "Model A is ₹10,000" in expl
    assert "higher Deal Score (85.0 vs 70.0)" in expl

    # Identical prices
    prod_c = {"title": "Model C", "price": 50000.0, "deal_score": 90.0}
    expl_ident = build_comparison_explanation(prod_a, prod_c)
    assert "identical pricing" in expl_ident
    assert "stronger historical integrity" in expl_ident


def test_compare_endpoint_validation_and_results():
    # Validation: < 2 items
    r1 = client.post("/api/v1/compare", json={"variant_keys": ["key1"]})
    assert r1.status_code == 400

    # Validation: > 4 items
    r2 = client.post("/api/v1/compare", json={"variant_keys": ["k1", "k2", "k3", "k4", "k5"]})
    assert r2.status_code == 400

    # Seed products into DB
    p1_id = db_module.upsert_product("var1", "Laptop 1", brand="BrandA", category="laptops", specs_dict={"ram": "16GB"})
    p2_id = db_module.upsert_product("var2", "Laptop 2", brand="BrandB", category="laptops", specs_dict={"ram": "8GB"})
    db_module.upsert_offer(p1_id, "amazon_in", "Amazon", "https://amazon.in/dp/1", current_price=55000.0)
    db_module.upsert_offer(p2_id, "flipkart", "Flipkart", "https://flipkart.com/p/2", current_price=48000.0)

    res = client.post("/api/v1/compare", json={"variant_keys": ["var1", "var2"]})
    assert res.status_code == 200
    data = res.json()
    assert data["total_compared"] == 2
    assert len(data["products"]) == 2
    assert len(data["tradeoffs"]) >= 1
    # Check total_cost line (Phase 4.2: price + shipping)
    assert data["products"][0]["total_cost"] == 55000.0
    assert data["products"][0]["shipping"] == 0.0


def test_value_ranking_category_intent_detection():
    # Category-shaped query: category is set, brand is None, model_terms empty
    cat_intent = ParsedIntent(
        raw_query="laptops under 60000",
        clean_query="laptops",
        category="laptops",
        brand=None,
        model_terms=[],
        budget_max=60000.0,
    )
    assert is_category_shaped_query(cat_intent) is True

    # Named product query: brand or model_terms set
    named_intent = ParsedIntent(
        raw_query="iPhone 16 128GB",
        clean_query="iPhone 16",
        category="smartphones",
        brand="Apple",
        model_terms=["16"],
    )
    assert is_category_shaped_query(named_intent) is False


def test_value_ranking_scores_better_specs_higher():
    now = datetime.now(timezone.utc)
    hist = HistoryStats(days_of_data=30)
    fake_flag = FakeDiscountFlag(is_fake_discount=False, advertised_discount_pct=0.0, real_discount_vs_30d_pct=None)
    conf = ConfidenceBreakdown(freshness_weight=1.0, extraction_weight=1.0, match_weight=1.0, source_status_weight=1.0, overall=0.9)

    # High spec laptop: 16GB RAM + RTX 4060 at ₹65,000
    specs_high = NormalizedSpecs(ram="16GB", gpu="RTX 4060", screen_size="15.6")
    offer_high = NormalizedOffer(
        offer_id="o_high", store_id="store_a", store_name="Store A",
        source_title="High Spec Laptop", url="https://store.com/1", price=65000.0, final_price=65000.0,
        availability=Availability.IN_STOCK, specs=specs_high, extraction_method=ExtractionMethod.STRUCTURED_DATA, checked_at=now
    )
    vr_high = VariantResult(
        variant_key="laptop|high", canonical_title="High Spec Laptop", specs=specs_high,
        best_offer=ScoredOffer(offer=offer_high, history=hist, fake_discount=fake_flag, confidence=conf, deal_score=75.0, verdict=DealVerdict.GOOD_DEAL, explanation=""),
        all_offers=[], total_offers=1, sources_checked=1
    )

    # Low spec laptop: 8GB RAM + Integrated GPU at ₹62,000
    specs_low = NormalizedSpecs(ram="8GB", gpu="Intel UHD", screen_size="14.0")
    offer_low = NormalizedOffer(
        offer_id="o_low", store_id="store_b", store_name="Store B",
        source_title="Low Spec Laptop", url="https://store.com/2", price=62000.0, final_price=62000.0,
        availability=Availability.IN_STOCK, specs=specs_low, extraction_method=ExtractionMethod.STRUCTURED_DATA, checked_at=now
    )
    vr_low = VariantResult(
        variant_key="laptop|low", canonical_title="Low Spec Laptop", specs=specs_low,
        best_offer=ScoredOffer(offer=offer_low, history=hist, fake_discount=fake_flag, confidence=conf, deal_score=75.0, verdict=DealVerdict.GOOD_DEAL, explanation=""),
        all_offers=[], total_offers=1, sources_checked=1
    )

    ranked = rank_by_value([vr_low, vr_high], category="laptops")
    # vr_high should be ranked #1 because superior RAM + GPU heavily outweighs tiny ₹3k difference
    assert ranked[0].variant_key == "laptop|high"
