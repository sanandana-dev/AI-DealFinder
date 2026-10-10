"""
Phase 9 — Exhaustive Regression and Intent-Ranking Verification Test Suite.

Asserts all 10 mandated correctness and intent-ranking overhaul cases:
1. "best camera phone under 25000" -> results are smartphones only; accessories excluded.
2. "I want to buy one mobile with best camera clarity my budget is 25000 rs" -> detects product_type=smartphone, max_price=25000, primary_requirement=camera.
3. "best gaming phone under 30000" -> gaming requirement detected and favors gaming candidates in Requirement Match Score.
4. "best battery phone under 20000" -> battery requirement detected and scored accurately.
5. "iPhone case under 2000" -> product_type=mobile_case, cases ARE returned (not excluded by accessory gate).
6. "OnePlus Nord CE 4 Lite camera protector" -> product_type=camera_lens_protector, protector IS returned (explicitly requested).
7. "16GB RAM laptop under 70000" -> 8GB RAM offer is excluded from results (tests Phase 1 required_specs bug fix).
8. "5G phone around 20000" -> budget parsed as max_price=20000 despite "around" phrasing.
9. "cheapest phone under 15000" -> returns smartphones, not accessories, even with cheapness optimization.
10. Ambiguous / underspecified query -> degrades gracefully without crashing or hallucinating requirements.
11. Admin API authentication enforcement (403 when key mismatched, 200 when key matched).
12. Search rate limiting enforcement (429 when limit exceeded).
"""
from __future__ import annotations

import pytest
from datetime import datetime, timezone
from fastapi.testclient import TestClient

from app.main import app
from app.config import settings
from app.models import Availability, ExtractionMethod, NormalizedOffer, NormalizedSpecs, ParsedIntent
from app.normalize import normalize_offer_specs
from app.orchestrator import _apply_intent_filters, run_search
from app.query_parser import parse_query
from app.scoring import compute_requirement_match_score
from app.adapters.base import BaseStoreAdapter
from app.models import RawOffer, ScrapeResult, StoreStatus


client = TestClient(app)


def _make_offer(
    store_id: str,
    title: str,
    price: float,
    product_type: str = None,
    raw_specs: dict = None,
    brand: str = None,
) -> NormalizedOffer:
    raw = RawOffer(
        store_id=store_id,
        store_name=store_id.title(),
        source_title=title,
        url=f"https://{store_id}.teststore.in/{abs(hash(title))}",
        raw_price=price,
        final_price=price,
        mrp=price * 1.3,
        brand=brand,
        raw_specs=raw_specs or {},
        availability=Availability.IN_STOCK,
        extraction_method=ExtractionMethod.STRUCTURED_DATA,
        checked_at=datetime.now(timezone.utc),
    )
    specs = normalize_offer_specs(raw, hint_brand=brand)
    if product_type:
        specs.product_type = product_type
    return NormalizedOffer(
        offer_id=raw.url,
        store_id=store_id,
        store_name=store_id.title(),
        url=raw.url,
        source_title=title,
        price=price,
        final_price=price,
        mrp=raw.mrp,
        availability=Availability.IN_STOCK,
        specs=specs,
        extraction_method=raw.extraction_method,
        checked_at=raw.checked_at,
    )


class CustomTestAdapter(BaseStoreAdapter):
    def __init__(self, offers: list[RawOffer]):
        self.store_id = "test_store"
        self.store_name = "Test Store"
        self._offers = offers

    async def search(self, query: str, max_results: int = 10) -> ScrapeResult:
        return ScrapeResult(
            store_id=self.store_id,
            status=StoreStatus.SUCCESS,
            offers=self._offers,
            response_time_ms=5,
        )


# ---------------------------------------------------------------------------
# Test 1: "best camera phone under 25000" -> Smartphones only; accessories excluded
# ---------------------------------------------------------------------------
def test_camera_phone_excludes_accessories():
    intent = parse_query("best camera phone under 25000")
    assert intent.requested_product_type == "smartphone"
    assert intent.accessory_allowed is False
    assert intent.max_price == 25000

    phone = _make_offer("store_a", "Samsung Galaxy M34 5G 50MP Camera", 18999)
    accessory = _make_offer("store_b", "OnePlus First Mart Camera Lens Ring Guard Protector", 195)

    assert phone.specs.product_type == "smartphone"
    assert accessory.specs.product_type == "camera_lens_protector"

    filtered = _apply_intent_filters([phone, accessory], intent)
    assert len(filtered) == 1
    assert filtered[0].source_title == phone.source_title
    assert accessory not in filtered


# ---------------------------------------------------------------------------
# Test 2: "I want to buy one mobile with best camera clarity my budget is 25000 rs"
# ---------------------------------------------------------------------------
def test_natural_mobile_camera_query_intent():
    intent = parse_query("I want to buy one mobile with best camera clarity my budget is 25000 rs")
    assert intent.requested_product_type == "smartphone"
    assert intent.category == "smartphone"
    assert intent.max_price == 25000
    assert intent.primary_requirement == "camera"
    assert intent.accessory_allowed is False


# ---------------------------------------------------------------------------
# Test 3: "best gaming phone under 30000" -> gaming requirement & ranking favor
# ---------------------------------------------------------------------------
def test_gaming_phone_favors_gaming_specs():
    intent = parse_query("best gaming phone under 30000")
    assert intent.requested_product_type == "smartphone"
    assert intent.primary_requirement == "gaming"
    assert intent.max_price == 30000

    gaming_phone = _make_offer("store_a", "iQOO Neo 7 Gaming Phone 120FPS Snapdragon 8", 27999)
    regular_phone = _make_offer("store_b", "Basic Smartphone Standard Edition", 27999)

    score_gaming = compute_requirement_match_score(gaming_phone, intent)
    score_regular = compute_requirement_match_score(regular_phone, intent)

    assert score_gaming > score_regular, "Gaming phone must outscore generic phone for gaming priority"


# ---------------------------------------------------------------------------
# Test 4: "best battery phone under 20000" -> battery requirement
# ---------------------------------------------------------------------------
def test_battery_phone_favors_battery_specs():
    intent = parse_query("best battery phone under 20000")
    assert intent.requested_product_type == "smartphone"
    assert intent.primary_requirement == "battery"
    assert intent.max_price == 20000

    battery_phone = _make_offer("store_a", "Moto G54 6000mAh Massive Battery", 15999)
    regular_phone = _make_offer("store_b", "Slim Phone Standard Edition", 15999)

    score_battery = compute_requirement_match_score(battery_phone, intent)
    score_regular = compute_requirement_match_score(regular_phone, intent)

    assert score_battery > score_regular, "6000mAh battery phone must outscore generic phone for battery priority"


# ---------------------------------------------------------------------------
# Test 5: "iPhone case under 2000" -> cases ARE returned
# ---------------------------------------------------------------------------
def test_iphone_case_accessory_allowed():
    intent = parse_query("iPhone case under 2000")
    assert intent.requested_product_type == "mobile_case"
    assert intent.accessory_allowed is True
    assert intent.max_price == 2000

    case_offer = _make_offer("store_a", "Apple iPhone 15 Pro Max Silicon Case Cover", 1299)
    device_offer = _make_offer("store_b", "Apple iPhone 15 Pro Max 128GB", 119900)

    filtered = _apply_intent_filters([case_offer, device_offer], intent)
    assert len(filtered) == 1
    assert filtered[0].source_title == case_offer.source_title


# ---------------------------------------------------------------------------
# Test 6: "OnePlus Nord CE 4 Lite camera protector" -> protector IS returned
# ---------------------------------------------------------------------------
def test_camera_protector_explicitly_requested():
    intent = parse_query("OnePlus Nord CE 4 Lite camera protector")
    assert intent.requested_product_type == "camera_lens_protector"
    assert intent.accessory_allowed is True

    protector = _make_offer("flipkart", "OnePlus First Mart Back Camera Lens Ring Guard Protector for OnePlus Nord CE 4 Lite", 195)
    phone = _make_offer("amazon", "OnePlus Nord CE 4 Lite 5G Smartphone", 19999)

    filtered = _apply_intent_filters([protector, phone], intent)
    assert len(filtered) == 1
    assert filtered[0].source_title == protector.source_title


# ---------------------------------------------------------------------------
# Test 7: "16GB RAM laptop under 70000" -> 8GB RAM offer is EXCLUDED
# ---------------------------------------------------------------------------
def test_required_specs_mismatch_excludes_offer():
    intent = parse_query("16GB RAM laptop under 70000")
    assert intent.required_specs.get("ram") == "16GB"
    assert intent.max_price == 70000

    laptop_16gb = _make_offer("store_a", "Acer Aspire 16GB RAM 512GB SSD Laptop", 55000, raw_specs={"ram": "16GB"})
    laptop_8gb = _make_offer("store_b", "Acer Aspire 8GB RAM 512GB SSD Laptop", 45000, raw_specs={"ram": "8GB"})

    filtered = _apply_intent_filters([laptop_16gb, laptop_8gb], intent)
    assert len(filtered) == 1
    assert filtered[0].specs.ram == "16GB"
    assert laptop_8gb not in filtered


# ---------------------------------------------------------------------------
# Test 8: "5G phone around 20000" -> budget parsed as max_price=20000
# ---------------------------------------------------------------------------
def test_budget_around_phrasing():
    intent = parse_query("5G phone around 20000")
    assert intent.max_price == 20000
    assert intent.requested_product_type == "smartphone"
    assert intent.primary_requirement == "5g"


# ---------------------------------------------------------------------------
# Test 9: "cheapest phone under 15000" -> returns smartphones, NOT accessories
# ---------------------------------------------------------------------------
@pytest.mark.asyncio
async def test_cheapest_phone_returns_smartphones_not_accessories():
    intent = parse_query("cheapest phone under 15000")
    assert intent.requested_product_type == "smartphone"
    assert intent.accessory_allowed is False

    cheap_acc = RawOffer(
        store_id="store_a",
        store_name="Store A",
        source_title="Ultra Clear Phone Case Cover",
        url="https://store_a.com/case",
        raw_price=99,
        final_price=99,
        availability=Availability.IN_STOCK,
        extraction_method=ExtractionMethod.STRUCTURED_DATA,
        checked_at=datetime.now(timezone.utc),
    )
    real_phone = RawOffer(
        store_id="store_b",
        store_name="Store B",
        source_title="Realme C53 Smartphone 6GB RAM",
        url="https://store_b.com/phone",
        raw_price=10999,
        final_price=10999,
        availability=Availability.IN_STOCK,
        extraction_method=ExtractionMethod.STRUCTURED_DATA,
        checked_at=datetime.now(timezone.utc),
    )

    adapter = CustomTestAdapter([cheap_acc, real_phone])
    response = await run_search("cheapest phone under 15000", [adapter], use_cache=False)

    assert response.total_matches == 1
    top_variant = response.results[0]
    assert "Realme" in top_variant.canonical_title or "Smartphone" in top_variant.canonical_title
    assert "Case" not in top_variant.canonical_title


# ---------------------------------------------------------------------------
# Test 10: Ambiguous / underspecified query degrades gracefully
# ---------------------------------------------------------------------------
def test_ambiguous_query_degrades_gracefully():
    intent = parse_query("gift ideas for student")
    assert intent.primary_requirement is None
    assert intent.max_price is None
    assert intent.requested_product_type is None
    assert intent.required_specs == {}


# ---------------------------------------------------------------------------
# Test 11: Admin Auth Enforcement
# ---------------------------------------------------------------------------
def test_admin_auth_enforcement(monkeypatch):
    monkeypatch.setattr(settings, "admin_api_key", "secret-test-key-123")

    # Request without key -> 401 or 403
    resp = client.get("/api/v1/admin/dashboard")
    assert resp.status_code in (401, 403)

    # Request with wrong key -> 403 Forbidden
    resp = client.get("/api/v1/admin/dashboard", headers={"X-Admin-Key": "wrong-key"})
    assert resp.status_code == 403

    # Request with correct key -> 200 OK
    resp = client.get("/api/v1/admin/dashboard", headers={"X-Admin-Key": "secret-test-key-123"})
    assert resp.status_code == 200


# ---------------------------------------------------------------------------
# Test 12: Search Rate Limiting Enforcement
# ---------------------------------------------------------------------------
def test_search_rate_limiting_enforcement(monkeypatch):
    monkeypatch.setattr(settings, "search_rate_limit_per_minute", 3)
    from app.main import _search_request_timestamps
    _search_request_timestamps.clear()

    # 3 allowed requests
    for _ in range(3):
        resp = client.get("/api/v1/search", params={"q": "laptop"})
        assert resp.status_code == 200

    # 4th request exceeds rate limit -> 429 Too Many Requests
    resp = client.get("/api/v1/search", params={"q": "laptop"})
    assert resp.status_code == 429
    assert resp.headers.get("retry-after") == "60"

    # Reset
    _search_request_timestamps.clear()
    monkeypatch.setattr(settings, "search_rate_limit_per_minute", 60)
