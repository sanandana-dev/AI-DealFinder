"""
End-to-end integration tests for the ULTRA Buyer Intelligence API.

Exercises the real FastAPI app: auth via demo login, seeded catalog rows,
offer_costs / offer_policies persistence, the product intelligence endpoint,
cart optimization and the full profile lifecycle. Rows are cleaned up after
each test so the shared dev DB stays deterministic.
"""
import uuid

import pytest
from fastapi.testclient import TestClient

from app import db
from app.main import app
from app.ultra import store

from .ultra_fixtures import cleanup, seed_cost, seed_offer, seed_policy, seed_product

client = TestClient(app)


@pytest.fixture()
def ultra_token():
    user = db.get_user_by_email("ultra@gmail.com")
    if not user:
        user = db.create_user(
            user_id=f"ultra-int-{uuid.uuid4().hex[:8]}",
            email="ultra@gmail.com",
            password_hash="test",
            tier="ultra",
        )
    resp = client.post("/api/v1/auth/login", json={"email": "ultra@gmail.com"})
    assert resp.status_code == 200, resp.text
    return resp.json()["token"]


@pytest.fixture()
def seeded_variant():
    """Product + 2 offers + verified costs + policies in the catalog."""
    pid, vk = seed_product(
        title=f"ULTRA Integration Laptop {uuid.uuid4().hex[:6]}",
        brand="Asus",
        category="laptops",
        specs={"ram": "16GB", "storage": "512GB SSD", "gpu": "RTX 4050"},
    )
    offer_a = seed_offer(pid, price=64000, seller="Verified Seller Co.", seller_rating=4.6)
    offer_b = seed_offer(pid, price=61000, seller="Budget Mart", seller_rating=3.9)
    seed_cost(
        offer_a,
        {
            "delivery_fee": 49,
            "platform_fee": 0,
            "mandatory_fees": [{"label": "Installation", "amount": 250}],
            "verified_coupons": [{"label": "ULTRA2000", "value": 2000}],
            "cashback_amount": 1000,
        },
    )
    seed_policy(
        offer_a,
        {
            "warranty_verified": True,
            "warranty_months": 12,
            "return_window_days": 7,
            "seller_name": "Verified Seller Co.",
            "seller_rating": 4.6,
        },
    )
    yield {"pid": pid, "vk": vk, "offer_a": offer_a, "offer_b": offer_b}
    cleanup([vk], [offer_a, offer_b], [])


def _auth(token):
    return {"Authorization": f"Bearer {token}"}


class TestProductIntelligence:
    def test_verified_intelligence_report(self, ultra_token, seeded_variant):
        resp = client.get(
            f"/api/ultra/intelligence/product/{seeded_variant['pid']}",
            params={"offer_id": seeded_variant["offer_a"]},
            headers=_auth(ultra_token),
        )
        assert resp.status_code == 200, resp.text
        body = resp.json()
        assert body["product"]["product_id"] == seeded_variant["pid"]
        assert body["configuration_verified"]["overall_status"] == "INSUFFICIENT_DATA"
        assert body["configuration_verified"]["compliance_status"] == "NO_REQUIREMENTS"
        assert body["selected_offer"]["offer_id"] == seeded_variant["offer_a"]
        assert body["spec_assurance_level"] in (
            "INSUFFICIENT_DATA", "UNVERIFIED", "PARTIALLY_VERIFIED", "VERIFIED"
        )
        cost = body["cost_intelligence"]
        assert cost["cost_profile_status"] in ("VERIFIED", "PARTIALLY_VERIFIED")
        policy = body["policy_guard"]
        assert policy["overall_policy_status"] in ("VERIFIED", "PARTIALLY_VERIFIED")
        assert "levers" in body["negotiation_intel"]
        assert "verified_specs" in body

    def test_violating_requirement_is_flagged(self, ultra_token, seeded_variant):
        resp = client.get(
            f"/api/ultra/intelligence/product/{seeded_variant['pid']}",
            params={"requirements": '{"ram": "32GB"}', "offer_id": seeded_variant["offer_a"]},
            headers=_auth(ultra_token),
        )
        assert resp.status_code == 200, resp.text
        flags = resp.json()["eligibility_flags"]
        assert flags["ineligible_for_recommendation"] is True
        assert "ram_min_gb" in flags["violated_fields"]

    def test_unknown_requirement_never_a_false_pass(self, ultra_token, seeded_variant):
        resp = client.get(
            f"/api/ultra/intelligence/product/{seeded_variant['pid']}",
            params={"requirements": '{"ram": "48GB"}', "offer_id": seeded_variant["offer_a"]},
            headers=_auth(ultra_token),
        )
        # RAM is actually present (16GB) so this must be a hard VIOLATION.
        assert resp.json()["eligibility_flags"]["ineligible_for_recommendation"] is True


class TestCartOptimization:
    def test_optimize_respects_budget(self, ultra_token, seeded_variant):
        supplier = seeded_variant
        items = [
            {
                "product_id": supplier["pid"],
                "offer_id": supplier["offer_a"],
                "listed_price": 64000,
                "quantity": 1,
                "deal_score": 90,
            },
            {
                "product_id": supplier["pid"],
                "offer_id": supplier["offer_b"],
                "listed_price": 61000,
                "quantity": 1,
                "deal_score": 80,
            },
        ]
        resp = client.post(
            "/api/ultra/cart/optimize",
            headers=_auth(ultra_token),
            json={
                "target_budget": 128000,
                "strategy": "balanced",
                "items": items,
            },
        )
        assert resp.status_code == 200, resp.text
        body = resp.json()
        assert body["total_upfront_payable"] <= 128000
        assert len(body["chosen_items"]) >= 1
        assert body["packing_count"] >= 1
        assert "cost_picture" in body["chosen_items"][0]
        assert "optimization_notes" in body

    def test_empty_budget_keeps_all(self, ultra_token, seeded_variant):
        resp = client.post(
            "/api/ultra/cart/optimize",
            headers=_auth(ultra_token),
            json={
                "strategy": "balanced",
                "items": [
                    {"product_id": "some-prod", "listed_price": 12000, "name": "Gadget"}
                ],
            },
        )
        assert resp.status_code == 200, resp.text
        assert len(resp.json()["chosen_items"]) == 1


class TestProfileLifecycle:
    def test_full_lifecycle(self, ultra_token):
        headers = _auth(ultra_token)

        resp = client.put(
            "/api/ultra/profile",
            headers=headers,
            json={
                "preferred_brands": ["Asus", "Lenovo"],
                "rejected_brands": ["NoisyTech"],
                "budget_sensitivity": "high",
                "preferred_categories": ["laptops"],
            },
        )
        assert resp.status_code == 200, resp.text
        prof = resp.json()["profile"]
        assert prof["budget_sensitivity"] == "high"

        resp = client.get("/api/ultra/profile", headers=headers)
        body = resp.json()
        assert body["preferred_brands"] == ["Asus", "Lenovo"]
        assert body["rejected_brands"] == ["NoisyTech"]

        resp = client.patch(
            "/api/ultra/profile/toggle", headers=headers, json={"enabled": False}
        )
        assert resp.json()["personalization_enabled"] is False

        resp = client.post("/api/ultra/profile/reset", headers=headers)
        assert resp.status_code == 200, resp.text
        body = resp.json()["profile"]
        assert body["preferred_brands"] == []
        assert body["budget_sensitivity"] == "medium"
        assert resp.json()["profile"]["personalization_enabled"] is True

    def test_invalid_sensitivity_rejected(self, ultra_token):
        resp = client.put(
            "/api/ultra/profile",
            headers=_auth(ultra_token),
            json={"budget_sensitivity": "EXTREME"},
        )
        assert resp.status_code in (400, 422), resp.text


class TestStorePersistence:
    def test_policies_are_stored_and_retrievable(self, ultra_token, seeded_variant):
        row = store.get_offer_policies(seeded_variant["offer_a"])
        assert row is not None
        assert row.get("warranty_verified") is True

    def test_costs_are_stored_and_retrievable(self, ultra_token, seeded_variant):
        row = store.get_offer_costs(seeded_variant["offer_a"])
        assert row is not None
        assert row.get("delivery_fee") == 49