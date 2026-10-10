"""
Unit tests for the 7 ULTRA engines - focused on the anti-lie semantics.

Every assertion here protects a hard invariant: deterministic verification must
NEVER fabricate a PASS. Missing data -> UNVERIFIED / INSUFFICIENT_DATA, never a
silent pass; genuine violations -> VIOLATED + ineligible.
"""
import uuid

import pytest

from app import db
from app.ultra.engines import (
    alternative_finder,
    cart_optimizer,
    config_intelligence,
    cost_intelligence,
    negotiation,
    policy_guard,
    profile_engine,
)
from app.requirements import STATUS_PASS, STATUS_VIOLATED, STATUS_UNVERIFIED

from .ultra_fixtures import (
    cleanup,
    seed_cost,
    seed_offer,
    seed_policy,
    seed_product,
)


# ---------------------------------------------------------------------------
# Engine 1 - Spec verification
# ---------------------------------------------------------------------------

def _prod(specs):
    return {
        "product_id": "p-" + uuid.uuid4().hex[:8],
        "canonical_title": "ULTRA Test Laptop X",
        "brand": "Asus",
        "category": "laptops",
        "storage": specs.get("storage"),
        "ram": specs.get("ram"),
        "color": specs.get("color"),
        "gpu": specs.get("gpu"),
        "screen_size": specs.get("screen_size"),
        "cpu": specs.get("cpu"),
    }


class TestConfigIntelligence:
    def test_full_pass(self):
        report = config_intelligence.verify_configuration(
            _prod({"ram": "16GB", "storage": "512GB SSD", "gpu": "RTX 4050"}),
            requirements={"ram": "16GB", "storage": "512GB"},
        )
        assert report["verification_status"] == "VERIFIED"
        assert report["combination_status"] == "PASS"
        assert report["flags"]["eligible"] is True
        assert report["flags"]["ineligible_for_recommendation"] is False

    def test_violation_is_ineligible(self):
        report = config_intelligence.verify_configuration(
            _prod({"ram": "8GB", "storage": "256GB SSD"}),
            requirements={"ram": "16GB", "storage": "512GB"},
        )
        assert report["flags"]["ineligible_for_recommendation"] is True
        assert report["flags"]["eligible"] is False
        assert "ram_min_gb" in report["flags"]["violated_fields"]
        assert "storage_min_gb" in report["flags"]["violated_fields"]
        assert report["flags"]["verified_fields"] == []

    def test_unknown_spec_is_unverified_never_a_pass(self):
        report = config_intelligence.verify_configuration(
            _prod({}),
            requirements={"ram": "16GB"},
        )
        assert report["verification_status"] == "UNVERIFIED"
        # UNVERIFIED is not a violation, so it must not flip ineligibility either.
        assert report["flags"]["ineligible_for_recommendation"] is False
        assert "ram_min_gb" in report["flags"]["unverified_fields"]

    def test_budget_requirement_enforced(self):
        # price exceeds budget -> VIOLATED + ineligible
        report = config_intelligence.verify_configuration(
            _prod({"ram": "16GB"}),
            requirements={"ram": "16GB", "max_budget": 50000},
            offer_row={"current_price": 77000},
        )
        assert report["flags"]["ineligible_for_recommendation"] is True
        assert "max_budget" in report["flags"]["violated_fields"]

        # no price available -> budget is UNVERIFIED, never a pass
        report = config_intelligence.verify_configuration(
            _prod({"ram": "16GB"}),
            requirements={"ram": "16GB", "max_budget": 50000},
        )
        budget_field = next(
            f for f in report["configuration_verified"]["fields"]
            if f["field"] == "max_budget"
        )
        assert budget_field["status"] == STATUS_UNVERIFIED

    def test_no_requirements_means_insufficient_data(self):
        report = config_intelligence.verify_configuration(_prod({"ram": "16GB"}))
        assert report["combination_status"] == "NO_REQUIREMENTS"
        assert report["verification_status"] == "INSUFFICIENT_DATA"


# ---------------------------------------------------------------------------
# Engine 2 - Cost intelligence
# ---------------------------------------------------------------------------

class TestCostIntelligence:
    def test_full_verified_math(self):
        cost = cost_intelligence.cost_picture(
            50000,
            {
                "delivery_fee": 99,
                "platform_fee": 50,
                "mandatory_fees": [{"label": "Installation", "amount": 300}],
                "verified_coupons": [{"label": "FEST", "value": 1000}],
                "cashback_amount": 1500,
            },
        )
        assert cost["upfront_payable"] == 50000 + 99 + 50 + 300 - 1000
        assert cost["potential_effective_cost"] == cost["upfront_payable"] - 1500
        assert cost["cost_profile_status"] == "VERIFIED"
        assert cost["unverified_components"] == []
        assert cost["instant_discounts"]["total"] == 1000

    def test_percent_coupon(self):
        cost = cost_intelligence.cost_picture(
            20000,
            {
                "delivery_fee": 0,
                "platform_fee": 0,
                "verified_coupons": [{"label": "P10", "value": 10, "type": "percent"}],
            },
        )
        assert cost["instant_discounts"]["total"] == 2000

    def test_null_fee_is_unverified_not_zero(self):
        cost = cost_intelligence.cost_picture(20000, {})
        assert cost["listed_price"] == 20000
        assert cost["components"]["delivery_fee_status"] == "UNVERIFIED"
        assert cost["components"]["platform_fee_status"] == "UNVERIFIED"
        assert "delivery_fee" in cost["unverified_components"]
        assert cost["cost_profile_status"] == "PARTIALLY_VERIFIED"

    def test_no_listed_price_is_uncomputed(self):
        cost = cost_intelligence.cost_picture(None, {})
        assert cost["listed_price"] is None
        assert cost["upfront_payable"] is None
        assert cost["cost_profile_status"] == "UNVERIFIED"

    def test_compare_listed_vs_total(self):
        cost = cost_intelligence.cost_picture(
            10000, {"delivery_fee": 200, "platform_fee": 0, "verified_coupons": []}
        )
        explanation = cost_intelligence.compare_listed_vs_total(cost)
        assert explanation["delta"] == 200
        assert explanation["delta_kind"] == "ABOVE_LISTED"


# ---------------------------------------------------------------------------
# Engine 3 - Policy guard
# ---------------------------------------------------------------------------

class TestPolicyGuard:
    def test_full_verified(self):
        result = policy_guard.policy_assessment(
            {
                "warranty_verified": True,
                "warranty_months": 12,
                "return_window_days": 7,
                "seller_name": "Verified Seller Co.",
                "seller_rating": 4.6,
            }
        )
        assert result["overall_policy_status"] == "VERIFIED"
        assert result["flags"]["unverified_dimensions"] == []

    def test_empty_is_unverified(self):
        result = policy_guard.policy_assessment({})
        assert result["overall_policy_status"] == "UNVERIFIED"
        assert set(result["flags"]["unverified_dimensions"]) == {
            "warranty", "returns", "seller_integrity"
        }

    def test_partial(self):
        result = policy_guard.policy_assessment({"return_window_days": 7})
        assert result["overall_policy_status"] == "PARTIALLY_VERIFIED"
        assert result["dimensions"]["returns"]["status"] == "VERIFIED"


# ---------------------------------------------------------------------------
# Engine 5 - Cart optimizer
# ---------------------------------------------------------------------------

class TestCartOptimizer:
    def test_knapsack_stays_within_budget(self):
        items = [
            {"product_id": "a", "name": "A", "listed_price": 30000, "value": 90},
            {"product_id": "b", "name": "B", "listed_price": 30000, "value": 80},
            {"product_id": "c", "name": "C", "listed_price": 25000, "value": 60},
        ]
        result = cart_optimizer.optimize_cart(items, target_budget=55000)
        chosen = result["chosen_items"]
        total = result["total_upfront_payable"]
        assert total <= 55000
        assert len(chosen) == 2

    def test_no_budget_keeps_all(self):
        items = [
            {"product_id": "a", "name": "A", "listed_price": 100, "value": 50},
            {"product_id": "b", "name": "B", "listed_price": 200, "value": 50},
        ]
        result = cart_optimizer.optimize_cart(items, target_budget=None)
        assert len(result["chosen_items"]) == 2
        assert result["excluded_items"] == []

    def test_balanced_strategy_maximises_count_then_value(self):
        items = [
            {"product_id": "a", "name": "A", "listed_price": 30000, "value": 90, "score": 90},
            {"product_id": "b", "name": "B", "listed_price": 30000, "value": 80, "score": 80},
            {"product_id": "c", "name": "C", "listed_price": 25000, "value": 60, "score": 60},
        ]
        result = cart_optimizer.optimize_cart(items, target_budget=55000, strategy="balanced")
        assert result["strategy"] == "balanced"
        assert result["total_upfront_payable"] <= 55000
        assert len(result["chosen_items"]) == 2

    def test_cheapest_acceptable_minimises_cost(self):
        items = [
            {"product_id": "a", "name": "A", "listed_price": 30000, "value": 90, "score": 90},
            {"product_id": "b", "name": "B", "listed_price": 30000, "value": 80, "score": 80},
            {"product_id": "c", "name": "C", "listed_price": 20000, "value": 50, "score": 50},
        ]
        result = cart_optimizer.optimize_cart(items, target_budget=55000, strategy="cheapest_acceptable")
        assert result["strategy"] == "cheapest_acceptable"
        assert result["total_upfront_payable"] <= 55000
        assert len(result["chosen_items"]) == 2
        total = result["total_upfront_payable"]
        balanced_result = cart_optimizer.optimize_cart(items, target_budget=55000, strategy="balanced")
        assert total <= balanced_result["total_upfront_payable"]

    def test_performance_first_maximises_score(self):
        items = [
            {"product_id": "a", "name": "A", "listed_price": 30000, "value": 50, "score": 50},
            {"product_id": "b", "name": "B", "listed_price": 30000, "value": 60, "score": 90},
            {"product_id": "c", "name": "C", "listed_price": 25000, "value": 70, "score": 80},
        ]
        result = cart_optimizer.optimize_cart(items, target_budget=55000, strategy="performance_first")
        assert result["strategy"] == "performance_first"
        assert result["total_upfront_payable"] <= 55000
        chosen_ids = {item["product_id"] for item in result["chosen_items"]}
        assert "b" in chosen_ids


# ---------------------------------------------------------------------------
# Engine 6 - Profile preference merge
# ---------------------------------------------------------------------------

class TestProfileMerge:
    def test_profile_fills_gaps_and_query_wins(self):
        merged = profile_engine.merge_profile_requirements(
            {"ram": "16GB"},
            {"ram": "32GB", "storage": "1TB", "preferred_brands": ["Asus"]},
        )
        # canonical normalized keys only; brands are handled by E6 not the matcher
        assert merged["ram_min_gb"] == 16
        assert merged["storage_min_gb"] == 1024
        assert "preferred_brands" not in merged

    @pytest.mark.parametrize(
        "profile",
        [None, {}, {"personalization_enabled": False}],
    )
    def test_empty_or_disabled_profile_is_inert(self, profile):
        base = {"ram": "16GB"}
        merged = profile_engine.merge_profile_requirements(base, profile)
        assert merged["ram_min_gb"] == 16


# ---------------------------------------------------------------------------
# Engine 7 - Negotiation levers
# ---------------------------------------------------------------------------

class TestNegotiation:
    def test_levers_map_to_verified_data(self):
        cost = cost_intelligence.cost_picture(
            50000,
            {
                "delivery_fee": 99,
                "platform_fee": 0,
                "verified_coupons": [{"label": "F", "value": 500}],
                "cashback_amount": 1000,
            },
        )
        levers = negotiation.negotiation_levers(cost, policy=None)
        ids = [l["id"] for l in levers["levers"]]
        assert "verified_coupon" in ids
        assert "verified_cashback" in ids
        for lever in levers["levers"]:
            # every lever must carry non-empty supporting proof
            assert lever["supporting_data"] or lever["amount"]


# ---------------------------------------------------------------------------
# Engine 4 - Alternative finder (needs the real DB catalog)
# ---------------------------------------------------------------------------

class TestAlternativeFinder:
    def test_alternatives_only_same_category_in_band(self):
        # Isolated category markers keep the assertion deterministic even
        # against the populated dev catalog (real "laptops" outnumber limit=4).
        CAT = "ultra_test_devices"
        target_pid, target_vk = seed_product(
            title="Alt Finder Source Laptop", category=CAT,
            specs={"ram": "16GB", "storage": "512GB SSD"},
        )
        target_offer = seed_offer(target_pid, price=50000)

        close_pid, close_vk = seed_product(
            title="Alt Finder Close Laptop", category=CAT,
            specs={"ram": "16GB", "storage": "512GB SSD"},
        )
        close_offer = seed_offer(close_pid, price=55000)

        far_pid, far_vk = seed_product(
            title="Alt Finder Far Laptop", category=CAT,
            specs={"ram": "8GB"},
        )
        far_offer = seed_offer(far_pid, price=90000)

        other_pid, other_vk = seed_product(
            title="Alt Finder Phone", category="ultra_test_phones",
            specs={"ram": "8GB"},
        )
        other_offer = seed_offer(other_pid, price=46000)

        vk_refs = [target_vk, close_vk, far_vk, other_vk]
        offer_refs = [target_offer, close_offer, far_offer, other_offer]
        try:
            source_row = dict(
                db.get_product_by_id(
                    db.upsert_product(
                        variant_key=target_vk,
                        canonical_title="Alt Finder Source Laptop",
                        category=CAT,
                        specs_dict={"ram": "16GB", "storage": "512GB SSD"},
                    )
                )
            )
            result = alternative_finder.find_alternatives(
                source_row,
                {"current_price": 50000},
                requirements={"ram": "16GB"},
                band_fraction=0.35,
                limit=4,
            )
            names = [a["name"] for a in result["alternatives"]]
            assert "Alt Finder Close Laptop" in names
            assert "Alt Finder Far Laptop" not in names
            assert "Alt Finder Phone" not in names
            assert source_row["product_id"] not in [a["product_id"] for a in result["alternatives"]]
            for alt in result["alternatives"]:
                assert 50000 * 0.65 <= alt["price"] <= 50000 * 1.35
                assert alt["match_status"] in (
                    "REQUIREMENTS_MET", "REQUIREMENTS_VIOLATED"
                )
        finally:
            cleanup(vk_refs, offer_refs, [])