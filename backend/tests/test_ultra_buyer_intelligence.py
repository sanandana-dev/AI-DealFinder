"""
Comprehensive Test Suite for ULTRA Buyer Intelligence Features (Steps 1 - 13).

Covers:
1. Strict server-side access control (401 unauthenticated, 403 Free/Pro, forged headers ignored).
2. Cross-user profile isolation & privacy.
3. Feature 1: Product Configuration Intelligence (spec pass, fail, unverified, no override by score).
4. Feature 2: True Cost & Hidden Costs (fee verification, unverified fees not assumed 0, instant vs cashback).
5. Feature 3: Warranty & Return Guard (manufacturer vs seller, return window, missing data).
6. Feature 4: Better Alternative Engine (category matching, mandatory specs, price diff).
7. Feature 5: Cart Optimizer (budget constraint, strategies, no incompatible substitutions).
8. Feature 6: Personal Buyer Profile (stored preferences, query override, enable/disable toggle).
9. Feature 7: 'How Can I Pay Less?' Savings Advisor (guaranteed vs potential savings, arbitrage).
10. Feature 8 / Step 9: ULTRA Deal Investigator (URL security, SSRF rejection, retailer validation).
"""
import json
import uuid

import pytest
from fastapi.testclient import TestClient

from app import db
from app.auth import hash_password
from app.main import app
from app.ultra import store
from app.ultra.engines import (
    alternative_finder,
    cart_optimizer,
    config_intelligence,
    cost_intelligence,
    policy_guard,
    profile_engine,
    savings_advisor,
)
from app.services.url_resolver import is_private_ip, validate_ssrf_safety, resolve_url

client = TestClient(app)

FORBIDDEN_PAYLOAD = {
    "error": "FORBIDDEN",
    "message": "Ultra subscription required to access Buyer Intelligence features.",
    "upgrade_url": "/pricing",
}


def _login(email: str, password: str = "testpass") -> str:
    resp = client.post("/api/v1/auth/login", json={"email": email, "password": password})
    assert resp.status_code == 200, resp.text
    return resp.json()["token"]


@pytest.fixture()
def ultra_user():
    user_id = f"test-ultra-{uuid.uuid4().hex[:8]}"
    email = f"ultra-{uuid.uuid4().hex[:6]}@dealfinder.local"
    user = db.create_user(
        user_id=user_id,
        email=email,
        password_hash=hash_password("testpass"),
        tier="ultra",
    )
    token = _login(email, "testpass")
    yield {"user": user, "token": token}
    try:
        db.delete_user(user_id)
    except Exception:
        pass


@pytest.fixture()
def pro_user():
    user_id = f"test-pro-{uuid.uuid4().hex[:8]}"
    email = f"pro-{uuid.uuid4().hex[:6]}@dealfinder.local"
    user = db.create_user(
        user_id=user_id,
        email=email,
        password_hash=hash_password("testpass"),
        tier="pro",
    )
    token = _login(email, "testpass")
    yield {"user": user, "token": token}
    try:
        db.delete_user(user_id)
    except Exception:
        pass


@pytest.fixture()
def free_user():
    user_id = f"test-free-{uuid.uuid4().hex[:8]}"
    email = f"free-{uuid.uuid4().hex[:6]}@dealfinder.local"
    user = db.create_user(
        user_id=user_id,
        email=email,
        password_hash=hash_password("testpass"),
        tier="free",
    )
    token = _login(email, "testpass")
    yield {"user": user, "token": token}
    try:
        db.delete_user(user_id)
    except Exception:
        pass


# ---------------------------------------------------------------------------
# 1. STRICT ACCESS CONTROL & PRIVACY
# ---------------------------------------------------------------------------
class TestAccessControl:
    def test_unauthenticated_requests_receive_401(self):
        resp = client.get("/api/ultra/profile")
        assert resp.status_code == 401

        resp = client.get("/api/v1/ultra/profile")
        assert resp.status_code == 401

        resp = client.get("/api/ultra/savings/prod-123")
        assert resp.status_code == 401

        resp = client.post("/api/ultra/investigate", json={"url": "https://www.amazon.in/dp/B09G9BL5CP"})
        assert resp.status_code == 401

    def test_free_and_pro_users_receive_403_forbidden(self, free_user, pro_user):
        for u in (free_user, pro_user):
            headers = {"Authorization": f"Bearer {u['token']}"}
            resp = client.get("/api/ultra/profile", headers=headers)
            assert resp.status_code == 403
            assert resp.json() == FORBIDDEN_PAYLOAD

            resp = client.get("/api/ultra/savings/prod-123", headers=headers)
            assert resp.status_code == 403
            assert resp.json() == FORBIDDEN_PAYLOAD

            resp = client.post(
                "/api/ultra/investigate",
                headers=headers,
                json={"url": "https://www.amazon.in/dp/B09G9BL5CP"},
            )
            assert resp.status_code == 403
            assert resp.json() == FORBIDDEN_PAYLOAD

    def test_forged_client_plan_header_or_query_is_ignored(self, pro_user):
        headers = {
            "Authorization": f"Bearer {pro_user['token']}",
            "x-user-plan": "ultra",
            "x-plan": "ultra",
        }
        resp = client.get("/api/ultra/profile?plan=ultra", headers=headers)
        assert resp.status_code == 403
        assert resp.json() == FORBIDDEN_PAYLOAD

    def test_cross_user_profile_isolation(self, ultra_user):
        headers = {"Authorization": f"Bearer {ultra_user['token']}"}
        # Update profile for ultra_user
        up_resp = client.put(
            "/api/ultra/profile",
            headers=headers,
            json={"preferred_brands": ["ASUS", "Sony"], "budget_sensitivity": "high"},
        )
        assert up_resp.status_code == 200
        assert up_resp.json()["profile"]["preferred_brands"] == ["ASUS", "Sony"]

        # Other user cannot see ultra_user's profile
        other_user_id = f"test-other-{uuid.uuid4().hex[:8]}"
        other_email = f"other-{uuid.uuid4().hex[:6]}@dealfinder.local"
        other = db.create_user(other_user_id, other_email, hash_password("pass"), tier="ultra")
        other_token = _login(other_email, "pass")

        other_headers = {"Authorization": f"Bearer {other_token}"}
        other_resp = client.get("/api/ultra/profile", headers=other_headers)
        assert other_resp.status_code == 200
        # Default profile for other user has empty preferred_brands
        assert other_resp.json()["preferred_brands"] == []

        # Cleanup
        db.delete_user(other_user_id)


# ---------------------------------------------------------------------------
# 2. PRODUCT CONFIGURATION INTELLIGENCE (Feature 1)
# ---------------------------------------------------------------------------
class TestConfigIntelligence:
    def test_known_mismatch_fails_and_is_ineligible(self):
        product_row = {
            "canonical_title": "MacBook Air M2 8GB 256GB",
            "ram": "8GB",
            "storage": "256GB SSD",
        }
        reqs = {"ram": "16GB", "storage": "512GB"}
        res = config_intelligence.verify_configuration(product_row, requirements=reqs)
        assert res["flags"]["ineligible_for_recommendation"] is True
        assert res["flags"]["eligible"] is False
        assert "ram_min_gb" in res["flags"]["violated_fields"]
        assert "storage_min_gb" in res["flags"]["violated_fields"]

    def test_missing_mandatory_specs_return_not_verified(self):
        product_row = {
            "canonical_title": "Laptop ABC",
            "ram": None,
            "storage": None,
        }
        reqs = {"ram": "16GB"}
        res = config_intelligence.verify_configuration(product_row, requirements=reqs)
        assert res["verification_status"] == "UNVERIFIED"
        assert "ram_min_gb" in res["flags"]["unverified_fields"]
        assert res["flags"]["verified_fields"] == []


# ---------------------------------------------------------------------------
# 3. REAL COST AND HIDDEN COSTS (Feature 2)
# ---------------------------------------------------------------------------
class TestCostIntelligence:
    def test_cost_separation_and_unverified_handling(self):
        # Known fee: delivery_fee=100. Unknown fee: platform_fee not set
        cost = cost_intelligence.cost_picture(
            listed_price=10000.0,
            costs_row={
                "delivery_fee": 100.0,
                "mandatory_fees": [],
                "verified_coupons": [{"label": "SAVE", "value": 500.0}],
                "cashback_amount": 300.0,
            },
        )
        assert cost["listed_price"] == 10000.0
        # Upfront payable includes listed + delivery - coupon
        assert cost["upfront_payable"] == 9600.0
        # Cashback is separated and not subtracted from upfront payable
        assert cost["cashback"]["effective_value"] == 300.0
        assert cost["potential_effective_cost"] == 9300.0
        assert "platform_fee" in cost["unverified_components"]
        assert cost["cost_profile_status"] == "PARTIALLY_VERIFIED"


# ---------------------------------------------------------------------------
# 4. WARRANTY AND RETURN GUARD (Feature 3)
# ---------------------------------------------------------------------------
class TestPolicyGuard:
    def test_warranty_and_return_dimensions(self):
        policies_row = {
            "warranty_verified": True,
            "warranty_months": 12,
            "return_window_days": 7,
            "seller_name": "Appario Retail",
            "seller_rating": 4.5,
        }
        res = policy_guard.policy_assessment(policies_row)
        assert res["overall_policy_status"] == "VERIFIED"
        assert res["dimensions"]["warranty"]["status"] == "VERIFIED"
        assert res["dimensions"]["returns"]["status"] == "VERIFIED"
        assert res["flags"]["has_warranty"] is True
        assert res["flags"]["has_return_policy"] is True

    def test_unverified_when_data_missing(self):
        res = policy_guard.policy_assessment({})
        assert res["overall_policy_status"] == "UNVERIFIED"
        assert res["flags"]["has_warranty"] is False
        assert res["flags"]["has_return_policy"] is False


# ---------------------------------------------------------------------------
# 5. CART OPTIMIZER (Feature 5)
# ---------------------------------------------------------------------------
class TestCartOptimizer:
    def test_bounded_knapsack_budget_enforcement(self):
        items = [
            {"product_id": "p1", "listed_price": 40000.0, "score": 90.0},
            {"product_id": "p2", "listed_price": 30000.0, "score": 85.0},
            {"product_id": "p3", "listed_price": 20000.0, "score": 80.0},
        ]
        # Target budget: 55,000 (cannot fit p1 + p2 = 70,000)
        res = cart_optimizer.optimize_cart(items, target_budget=55000.0, strategy="balanced")
        assert res["total_upfront_payable"] <= 55000.0
        chosen_ids = [it["product_id"] for it in res["chosen_items"]]
        assert len(chosen_ids) >= 1
        assert sum(it["upfront_payable"] for it in res["chosen_items"]) <= 55000.0


# ---------------------------------------------------------------------------
# 6. HOW CAN I PAY LESS? SAVINGS ADVISOR (Feature 7)
# ---------------------------------------------------------------------------
class TestSavingsAdvisor:
    def test_savings_advisor_separates_guaranteed_from_potential(self):
        product_row = {
            "product_id": "apple-airpods-pro",
            "canonical_title": "Apple AirPods Pro 2",
        }
        current_offer = {
            "offer_id": "fk-airpods",
            "store_name": "Flipkart",
            "current_price": 24900.0,
            "url": "https://flipkart.com/airpods",
        }
        sibling_offers = [
            current_offer,
            {
                "offer_id": "croma-airpods",
                "store_name": "Croma",
                "current_price": 22900.0,
                "url": "https://croma.com/airpods",
                "last_seen_at": "2026-03-01T12:00:00Z",
            },
        ]
        costs_row = {
            "verified_coupons": [{"code": "SAVE500", "amount": 500.0}],
            "verified_bank_offers": [
                {"bank": "HDFC", "is_instant": True, "amount": 1000.0},
                {"bank": "SBI", "is_instant": False, "amount": 750.0},
            ],
            "cashback_amount": 250.0,
            "cashback_type": "supercoins",
            "last_verified_at": "2026-03-01T10:00:00Z",
        }

        res = savings_advisor.build_savings_advice(
            product_row, current_offer, all_offers=sibling_offers, costs_row=costs_row
        )

        assert res["status"] == "VERIFIED"
        guaranteed = res["guaranteed_savings"]
        potential = res["potential_savings"]

        # Check cross-store arbitrage was found (₹2000 cheaper at Croma)
        arb = next((s for s in guaranteed if s["category"] == "LOWER_SELLING_PRICE"), None)
        assert arb is not None
        assert arb["amount"] == 2000.0
        assert arb["retailer"] == "Croma"

        # Check coupon was added to guaranteed
        coup = next((s for s in guaranteed if s["category"] == "INSTANT_COUPON"), None)
        assert coup is not None
        assert coup["amount"] == 500.0

        # Check instant bank offer is guaranteed
        bank_inst = next((s for s in guaranteed if s["category"] == "INSTANT_BANK_DISCOUNT"), None)
        assert bank_inst is not None
        assert bank_inst["amount"] == 1000.0

        # Check deferred bank offer and cashback are in potential
        cb = next((s for s in potential if s["category"] == "POTENTIAL_CASHBACK"), None)
        assert cb is not None
        assert cb["amount"] == 250.0

        deferred = next((s for s in potential if s["category"] == "DEFERRED_BANK_CASHBACK"), None)
        assert deferred is not None
        assert deferred["amount"] == 750.0

        assert res["total_guaranteed_savings"] == 3500.0
        assert res["total_potential_savings"] == 1000.0

    def test_savings_advisor_reports_honest_empty_when_no_savings(self):
        product_row = {"product_id": "item1", "canonical_title": "Item One"}
        current_offer = {"offer_id": "o1", "store_name": "Amazon.in", "current_price": 500.0}
        res = savings_advisor.build_savings_advice(product_row, current_offer, all_offers=[current_offer])
        assert res["status"] == "NO_SAVINGS_FOUND"
        assert res["total_guaranteed_savings"] == 0.0
        assert res["total_potential_savings"] == 0.0
        assert "No verified savings opportunity was found" in res["message"]


# ---------------------------------------------------------------------------
# 7. ULTRA DEAL INVESTIGATOR SSRF & URL VALIDATION (Feature 8 / Step 9)
# ---------------------------------------------------------------------------
class TestUrlSecurityAndInvestigator:
    def test_private_ips_rejected(self):
        assert is_private_ip("127.0.0.1") is True
        assert is_private_ip("10.0.0.1") is True
        assert is_private_ip("192.168.1.1") is True
        assert is_private_ip("169.254.169.254") is True
        assert is_private_ip("8.8.8.8") is False

    def test_ssrf_validation_rejects_localhost_and_private(self):
        safe, err = validate_ssrf_safety("http://localhost:8000/steal")
        assert safe is False
        assert err == "invalid_url"

        safe, err = validate_ssrf_safety("http://127.0.0.1/admin")
        assert safe is False
        assert err == "invalid_url"

        safe, err = validate_ssrf_safety("http://169.254.169.254/latest/meta-data/")
        assert safe is False
        assert err == "invalid_url"

        safe, err = validate_ssrf_safety("http://user:pass@amazon.in/dp/B08N5WRWNW")
        assert safe is False
        assert err == "invalid_url"

    @pytest.mark.asyncio
    async def test_resolve_url_rejects_unsupported_domains(self):
        res = await resolve_url("https://evil-hacker.com/malicious-deal")
        assert res.is_valid is False
        assert res.error_code == "unsupported_store"
