"""
Phase 5 Tests: Fashion Catalog Quality, Query Normalization & URL Import Gating.

Verifies:
1. Additive fashion parsing (size, color, gender, fit, garment_type) in query_parser.
2. Invariant verification: Electronics queries and matching are 100% unchanged.
3. URL import feature gating (TRYON_URL_IMPORT_ENABLED=False blocks URL imports with actionable error).
4. Category matrix updates for fashion and footwear.
"""
from datetime import datetime, timezone
import pytest
from fastapi.testclient import TestClient

from app.main import app
from app import db
from app.config import settings
from app.query_parser import parse_query
from app.matching import match_score, specs_conflict
from app.models import NormalizedOffer, NormalizedSpecs, Availability, ExtractionMethod


@pytest.fixture(autouse=True)
def setup_test_db(tmp_path, monkeypatch):
    monkeypatch.setattr(db, "DB_PATH", tmp_path / "test_p5.db")
    db.init_db()


def test_additive_fashion_query_parsing():
    """Verify size, fit, gender, color, and garment type extraction on fashion queries."""
    # Test case 1: Oversized hoodie with size and color
    q1 = "men black oversized hoodie size XL under 2000"
    intent1 = parse_query(q1)
    assert intent1.category == "fashion"
    assert intent1.gender == "men"
    assert intent1.color == "black"
    assert intent1.fit == "oversized"
    assert intent1.size == "XL"
    assert intent1.garment_type == "tops"
    assert intent1.max_price == 2000.0

    # Test case 2: Footwear with shoe size
    q2 = "women running shoes size 7"
    intent2 = parse_query(q2)
    assert intent2.category == "fashion"
    assert intent2.gender == "women"
    assert intent2.garment_type == "footwear"
    assert intent2.size == "7"

    # Test case 3: Traditional one-piece
    q3 = "red ethnic wedding dress for women"
    intent3 = parse_query(q3)
    assert intent3.category == "fashion"
    assert intent3.color == "red"
    assert intent3.style == "ethnic"
    assert intent3.garment_type == "one-pieces"


def test_electronics_parsing_and_matching_invariants():
    """Verify electronics query parsing and spec matching behavior remains 100% unchanged."""
    # 1. Electronics parsing must not be contaminated by fashion heuristics
    laptop_q = "gaming laptop RTX 4050 16GB RAM 512GB SSD under 75000"
    intent = parse_query(laptop_q)
    assert intent.category == "laptop"
    assert intent.required_specs.get("ram") == "16GB"
    assert intent.required_specs.get("storage") == "512GB"
    assert intent.required_specs.get("gpu") == "RTX 4050"
    assert intent.max_price == 75000.0
    assert intent.size is None
    assert intent.garment_type is None

    # 2. Electronics matching invariant
    specs_a = NormalizedSpecs(
        brand="Lenovo",
        model="LOQ 15",
        ram="16GB",
        storage="512GB",
        gpu="RTX 4050",
        screen_size='15.6"',
    )
    specs_b = NormalizedSpecs(
        brand="Lenovo",
        model="LOQ 15",
        ram="16GB",
        storage="512GB",
        gpu="RTX 4050",
        screen_size='15.6"',
    )
    assert specs_conflict(specs_a, specs_b) is None

    now = datetime.now(timezone.utc)
    offer_a = NormalizedOffer(
        offer_id="test_off_1",
        store_id="croma",
        store_name="Croma",
        url="https://croma.com/p/123",
        source_title="Lenovo LOQ 15 Gaming Laptop (16GB / 512GB / RTX 4050)",
        price=72990.0,
        final_price=72990.0,
        availability=Availability.IN_STOCK,
        extraction_method=ExtractionMethod.STRUCTURED_DATA,
        checked_at=now,
        specs=specs_a,
    )
    offer_b = NormalizedOffer(
        offer_id="test_off_2",
        store_id="amazon",
        store_name="Amazon",
        url="https://amazon.in/dp/B012345",
        source_title="Lenovo LOQ 15 Gaming Laptop (16GB RAM, 512GB SSD, RTX 4050)",
        price=71990.0,
        final_price=71990.0,
        availability=Availability.IN_STOCK,
        extraction_method=ExtractionMethod.STRUCTURED_DATA,
        checked_at=now,
        specs=specs_b,
    )
    score, method = match_score(offer_a, offer_b)
    assert score >= 0.85


def test_tryon_url_import_gating(monkeypatch):
    """Verify TRYON_URL_IMPORT_ENABLED gate blocks remote URL import when OFF."""
    monkeypatch.setattr(settings, "tryon_enabled", True)
    monkeypatch.setattr(settings, "tryon_url_import_enabled", False)

    client = TestClient(app)
    res = client.post(
        "/api/v1/tryon/garments/resolve",
        json={"product_url": "https://www.amazon.in/dp/B0CX234567"},
    )
    assert res.status_code == 403
    data = res.json()
    assert data["detail"]["error_code"] == "FEATURE_DISABLED"
    assert "disabled" in data["detail"]["message"].lower()

    # But resolving via deal_id remains allowed through the gate (fails on missing deal data, NOT 403 FEATURE_DISABLED)
    res_deal = client.post(
        "/api/v1/tryon/garments/resolve",
        json={"deal_id": 999999},
    )
    assert res_deal.status_code == 400
    assert res_deal.json()["detail"]["error_code"] == "GARMENT_IMAGE_UNAVAILABLE"
