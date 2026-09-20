"""
Unit tests for Production Hardening, Security Safeguards & Empirical Accuracy.
"""
from datetime import datetime, timedelta, timezone
import pytest
from fastapi.testclient import TestClient

from app.main import app, validate_product_url
from app import db
from app.services.alert_service import should_dispatch_alert, evaluate_price_alert
from app.services.search_service import parse_search_constraints, search_deals_with_intent
from app.empirical_scorer import (
    compute_distribution_stats,
    compute_reference_price_integrity_score,
    evaluate_empirical_deal_score,
    PriceObservation,
)


@pytest.fixture(autouse=True)
def init_test_db(tmp_path, monkeypatch):
    test_db = str(tmp_path / "test_hardening.db")
    monkeypatch.setattr(db, "DB_PATH", test_db)
    db.init_db()


# -----------------------------------------------------------------------------
# 1. Database Resilience & Pragmas
# -----------------------------------------------------------------------------
def test_db_connection_pragmas():
    conn = db.get_conn()
    try:
        fk = conn.execute("PRAGMA foreign_keys").fetchone()[0]
        assert fk == 1, "Foreign keys must be ON"

        journal = conn.execute("PRAGMA journal_mode").fetchone()[0].lower()
        assert journal == "wal", "Journal mode must be WAL"

        timeout = conn.execute("PRAGMA busy_timeout").fetchone()[0]
        assert timeout >= 5000, "Busy timeout must be at least 5000ms"

        # Check composite indexes
        cur = conn.execute("SELECT name FROM sqlite_master WHERE type='index'")
        idx_names = {row[0] for row in cur.fetchall()}
        assert "idx_price_history_pid_time" in idx_names
        assert "idx_products_cat_score" in idx_names
        assert "idx_watchlist_lookup" in idx_names
        assert "idx_price_alerts_lookup" in idx_names
    finally:
        conn.close()


# -----------------------------------------------------------------------------
# 2. Security Safeguards: SSRF & CORS
# -----------------------------------------------------------------------------
def test_ssrf_url_validation():
    # Legitimate retailer URLs
    assert validate_product_url("https://www.amazon.in/dp/B0TEST")
    assert validate_product_url("https://flipkart.com/p/item123")
    assert validate_product_url("https://www.croma.com/product/123")
    assert validate_product_url("https://www.reliancedigital.in/item")

    # Invalid scheme
    with pytest.raises(Exception):
        validate_product_url("ftp://amazon.in/test")

    with pytest.raises(Exception):
        validate_product_url("file:///etc/passwd")

    # Malicious/Untrusted SSRF target
    with pytest.raises(Exception):
        validate_product_url("http://169.254.169.254/latest/meta-data")

    with pytest.raises(Exception):
        validate_product_url("https://evil-hacker.com/steal")


def test_ssrf_api_endpoint():
    client = TestClient(app)
    # Valid
    r = client.get("/api/v1/products/verify-url", params={"url": "https://www.amazon.in/dp/B0123"})
    assert r.status_code == 200
    assert r.json()["status"] == "valid"

    # Invalid
    r = client.get("/api/v1/products/verify-url", params={"url": "https://malicious.com/api"})
    assert r.status_code == 400


# -----------------------------------------------------------------------------
# 3. Algorithmic Calibrations: Missing MSRP & Floor Outlier Protection
# -----------------------------------------------------------------------------
def test_missing_msrp_neutral_score():
    # None or 0 MSRP gives neutral 50.0, not 100.0
    score_none = compute_reference_price_integrity_score(None, median_90d=1000.0)
    assert score_none == 50.0

    score_zero = compute_reference_price_integrity_score(0.0, median_90d=1000.0)
    assert score_zero == 50.0

    score_negative = compute_reference_price_integrity_score(-50.0, median_90d=1000.0)
    assert score_negative == 50.0


def test_historical_floor_iqr_anomaly_protection():
    # Typical price: ~₹1000. Glitch scraper value: ₹50.
    prices = [50.0, 950.0, 980.0, 1000.0, 1020.0, 1050.0, 1100.0]
    min_p, q1, med, q3, max_p = compute_distribution_stats(prices)
    # The glitch ₹50 must be filtered out by lower fence
    assert min_p == 950.0
    assert max_p == 1100.0


# -----------------------------------------------------------------------------
# 4. Watchlist Isolation & 24-Hour Alert Cooldown
# -----------------------------------------------------------------------------
def test_watchlist_session_isolation():
    client = TestClient(app)
    variant = "test|phone|128gb|none|black|none"

    # Session A creates alert
    r_a = client.post(
        "/api/v1/tracking",
        json={
            "variant_key": variant,
            "product_title": "Test Phone",
            "target_price": 50000.0,
            "current_price": 55000.0,
        },
        headers={"X-Session-ID": "user_alice"},
    )
    assert r_a.status_code == 200

    # User Alice sees it
    r_get_a = client.get(f"/api/v1/tracking/{variant}", headers={"X-Session-ID": "user_alice"})
    assert r_get_a.json()["tracked"] is True

    # User Bob does NOT see Alice's alert
    r_get_b = client.get(f"/api/v1/tracking/{variant}", headers={"X-Session-ID": "user_bob"})
    assert r_get_b.json()["tracked"] is False


def test_alert_cooldown_24h_window():
    now = datetime.now(timezone.utc)

    # 1. Never alerted: allowed
    assert should_dispatch_alert(None, now=now) is True

    # 2. Alerted 2 hours ago: blocked (cooldown active)
    recent = (now - timedelta(hours=2)).isoformat()
    assert should_dispatch_alert(recent, now=now) is False

    # 3. Alerted 25 hours ago: allowed
    past = (now - timedelta(hours=25)).isoformat()
    assert should_dispatch_alert(past, now=now) is True

    # 4. evaluate_price_alert with price condition
    alert_qualifies = {
        "status": "active",
        "target_price": 1000.0,
        "last_alerted_at": past,
    }
    assert evaluate_price_alert(alert_qualifies, current_price=950.0, now=now) is True

    # Price higher than target: not qualified
    assert evaluate_price_alert(alert_qualifies, current_price=1050.0, now=now) is False


# -----------------------------------------------------------------------------
# 5. Search Intent Parser & SQL Numeric Bounds
# -----------------------------------------------------------------------------
def test_search_intent_parsing_and_sql_bounds():
    constraints = parse_search_constraints("Sony noise cancelling headphones under 15,000")
    assert constraints.max_price == 15000.0
    assert constraints.brand == "Sony"
    assert constraints.category == "audio"
    assert constraints.is_directed_brand_model is True
    assert "headphones" not in constraints.keywords  # category keyword cleaned

    # Direct query test with database
    db.upsert_deal(
        variant_key="sony|wh1000xm4|none|none|black|none",
        product_title="Sony WH-1000XM4 Wireless Headphones",
        brand="Sony",
        category="audio",
        store_id="amazon_in",
        store_name="Amazon",
        url="https://amazon.in/dp/test",
        current_price=14990.0,
        mrp=24990.0,
        displayed_discount_pct=40.0,
        verified_discount_pct=35.0,
        deal_score=88.0,
        confidence=0.9,
        discount_tier="TIER_1",
        availability="in_stock",
        is_suspicious_discount=False,
        source="amazon_in",
    )

    db.upsert_deal(
        variant_key="sony|wh1000xm5|none|none|silver|none",
        product_title="Sony WH-1000XM5 Wireless Headphones",
        brand="Sony",
        category="audio",
        store_id="amazon_in",
        store_name="Amazon",
        url="https://amazon.in/dp/test2",
        current_price=26990.0,  # Above 15,000 ceiling
        mrp=34990.0,
        displayed_discount_pct=22.0,
        verified_discount_pct=20.0,
        deal_score=85.0,
        confidence=0.9,
        discount_tier="TIER_2",
        availability="in_stock",
        is_suspicious_discount=False,
        source="amazon_in",
    )

    results, total, _ = search_deals_with_intent("Sony headphones under 15000")
    assert total == 1
    assert results[0]["current_price"] == 14990.0
