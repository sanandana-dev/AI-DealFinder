"""
API integration tests — intentionally offline (no real network).

All tests in this module inject MockStoreAdapter so they:
  1. Don't depend on external sites being reachable in CI.
  2. Run fast and deterministically.
  3. Keep testing the pipeline logic (normalizer, matcher, scorer, router)
     with controlled input — which is what integration tests should do.

For live-network smoke tests, see tests/test_live_search.py (run with -m live).
"""
import os
import sys
from unittest.mock import patch

import pytest
from fastapi.testclient import TestClient

sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))

from app.main import app  # noqa: E402
from app import db as db_module  # noqa: E402
from app.adapters.mock_store import all_mock_adapters  # noqa: E402
from app.orchestrator import run_search  # noqa: E402


@pytest.fixture(autouse=True)
def isolated_db(tmp_path, monkeypatch):
    monkeypatch.setattr(db_module, "DB_PATH", tmp_path / "test.db")
    db_module.init_db()
    yield


@pytest.fixture(autouse=True)
def use_mock_adapters(monkeypatch):
    """Patch run_search_with_fallback to use mock adapters instead of real scrapers.
    
    This keeps all API-level integration tests fast and network-free while still
    exercising the full FastAPI route → orchestrator → scoring pipeline.
    """
    async def _mock_search(query: str, use_cache: bool = True):
        return await run_search(query, all_mock_adapters(), use_cache=use_cache)

    monkeypatch.setattr("app.main.run_search_with_fallback", _mock_search)


client = TestClient(app)


def test_iphone_search_never_merges_128_and_256():
    resp = client.get("/api/v1/search", params={"q": "iPhone 16"})
    assert resp.status_code == 200
    data = resp.json()
    storages = {r["specs"]["storage"] for r in data["results"] if r["specs"]["storage"]}
    assert "128GB" in storages and "256GB" in storages
    # each result's offers must all share the same storage as the variant itself
    for r in data["results"]:
        for offer in r["all_offers"]:
            if offer["offer"]["specs"]["storage"]:
                assert offer["offer"]["specs"]["storage"] == r["specs"]["storage"]


def test_gaming_laptop_budget_query_respects_price_cap():
    resp = client.get("/api/v1/search", params={"q": "gaming laptop RTX 4050 under 60000"})
    data = resp.json()
    assert data["parsed_intent"]["max_price"] == 60000
    for r in data["results"]:
        assert r["best_offer"]["offer"]["final_price"] <= 60000 * 1.02
        # must never surface the RTX 4060 variant for an RTX-4050 query
        assert r["specs"]["gpu"] != "RTX 4060"


def test_fake_discount_surfaces_in_headphones_search():
    """Fake discount detection requires accumulated price history.

    We seed the test DB with price observations that mirror the SoundMax H200 catalog
    listing (history_seed_avg ~4350, but current price 4499 > avg), then run the search.
    With history present, the scorer should flag the discount as misleading.
    """
    from datetime import datetime, timedelta, timezone
    from app import db as db_module
    from app.adapters.mock_catalog import CATALOG

    # Find the SoundMax H200 variant key that the orchestrator will compute.
    # The variant key is built by normalize_offer_specs; since we can't run that here,
    # we seed using the exact product_key that the mock catalog would generate.
    # The orchestrator computes variant_key from NormalizedSpecs.variant_key() which
    # typically resolves to "soundmax|..." — easiest is just to let the search run
    # once (no history), inspect what variant_key was produced, then seed and re-search.

    # First search — no history yet, should return results but not flag fake discount
    resp1 = client.get("/api/v1/search", params={"q": "SoundMax H200 headphones"})
    data1 = resp1.json()
    assert data1["total_matches"] >= 1

    # Grab the variant_key from the result
    variant_key = data1["results"][0]["variant_key"]

    # Seed 30 days of history where the average is 4350 (below current 4499)
    # This mimics what real historical observations would accumulate over time
    now = datetime.now(timezone.utc)
    for days_ago in range(1, 31):
        obs_at = now - timedelta(days=days_ago)
        db_module.record_price_observation(variant_key, "techbazaar", 4350.0, 9999.0, obs_at)

    # Second search — bypass cache so the scorer recalculates with the seeded history
    # Also clear any cached response from the first search
    with db_module._lock:
        conn = db_module.get_conn()
        try:
            conn.execute("DELETE FROM search_cache")
            conn.commit()
        finally:
            conn.close()

    resp2 = client.get("/api/v1/search", params={"q": "SoundMax H200 headphones"})
    data2 = resp2.json()
    assert data2["total_matches"] >= 1

    flags = [o["fake_discount"]["is_fake_discount"] for r in data2["results"] for o in r["all_offers"]]
    assert any(flags), (
        "Expected at least one SoundMax H200 offer to be flagged as a misleading discount. "
        "The current price (4499) is above the 30-day avg (4350) despite a 55% MRP discount claim."
    )


def test_best_offer_prefers_in_stock_over_cheaper_out_of_stock():
    resp = client.get("/api/v1/search", params={"q": "Samsung 55 inch 4K TV"})
    data = resp.json()
    assert data["total_matches"] >= 1
    best = data["results"][0]["best_offer"]["offer"]
    assert best["availability"] == "in_stock"


def test_search_response_never_claims_certainty_it_lacks():
    resp = client.get("/api/v1/search", params={"q": "Samsung 55 inch 4K TV"})
    data = resp.json()
    for r in data["results"]:
        best = r["best_offer"]
        # a brand-new listing with no persisted history yet cannot be EXCELLENT/GOOD
        if best["history"]["avg_30d"] is None:
            assert best["verdict"] in ("INSUFFICIENT_DATA", "NOT_A_GREAT_DEAL")


def test_no_results_for_nonsense_query_does_not_error():
    resp = client.get("/api/v1/search", params={"q": "zzznonexistentproductzzz"})
    assert resp.status_code == 200
    assert resp.json()["total_matches"] == 0
