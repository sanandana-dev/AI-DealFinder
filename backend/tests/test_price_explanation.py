"""
Tests for DealFinder Price Explanation & Trust System.
Tests discount calculations, reference price resolution, anomaly explanations,
warming state determination, recommendations with thresholds, and deal row formatting.
"""

import pytest
import sqlite3
from app.services.price_explanation import (
    compute_listed_discount,
    resolve_historical_reference,
    compute_verification_status,
    build_recommendation_decision,
    format_deal_score_display,
    build_human_readable_explanation,
    generate_price_intelligence_explanation,
)
from app.db import format_deal_row


class TestListedDiscount:
    def test_valid_mrp(self):
        res = compute_listed_discount(current_price=2949.0, mrp=5799.0)
        assert res["has_valid_mrp"] is True
        # ((5799 - 2949) / 5799) * 100 = 49.146... -> 49.1%
        assert res["percentage"] == 49.1
        assert res["savings"] == 2850.0
        assert res["display_text"] == "49.1% off MRP"

    def test_missing_mrp(self):
        res = compute_listed_discount(current_price=2949.0, mrp=None)
        assert res["has_valid_mrp"] is False
        assert res["percentage"] == 0.0
        assert res["savings"] == 0.0
        assert "MRP not listed" in res["display_text"]

    def test_price_greater_than_or_equal_to_mrp(self):
        # Current price higher than MRP should never show negative discount
        res = compute_listed_discount(current_price=6000.0, mrp=5799.0)
        assert res["has_valid_mrp"] is False
        assert res["percentage"] == 0.0
        assert res["savings"] == 0.0
        assert "No discount" in res["display_text"]

        res_equal = compute_listed_discount(current_price=5799.0, mrp=5799.0)
        assert res_equal["has_valid_mrp"] is False
        assert res_equal["percentage"] == 0.0


class TestHistoricalReferenceResolution:
    def test_user_specific_anomaly_case(self):
        """
        User's exact real-world scenario:
        Price = 2949, MRP = 5799, 90-day median reference = 6118.
        Must resolve:
        - Reference = 6118
        - Difference = 51.8%
        - is_anomaly_vs_mrp = True
        - Honest anomaly explanation explaining brand MRP reduction
        """
        res = resolve_historical_reference(
            current_price=2949.0,
            mrp=5799.0,
            median_90d=6118.0,
            avg_30d=5900.0,
            low_90d=4999.0,
        )
        assert res is not None
        assert res["reference_type"] == "90d_median"
        assert res["reference_price"] == 6118.0
        assert res["reference_label"] == "90-day median"
        # ((6118 - 2949) / 6118) * 100 = 51.7979... -> 51.8%
        assert res["difference_pct"] == 51.8
        assert res["difference_amount"] == 3169.0
        assert res["difference_type"] == "BELOW"
        assert res["is_anomaly_vs_mrp"] is True
        assert "exceeds current listed MRP" in res["anomaly_explanation"]
        assert "brand reduces official MRP" in res["anomaly_explanation"]

    def test_reference_hierarchy_fallback_to_30d_avg(self):
        res = resolve_historical_reference(
            current_price=1000.0,
            mrp=1500.0,
            median_90d=None,
            avg_30d=1200.0,
            low_90d=950.0,
        )
        assert res is not None
        assert res["reference_type"] == "30d_avg"
        assert res["reference_price"] == 1200.0
        assert res["reference_label"] == "30-day average"
        assert res["difference_pct"] == 16.7
        assert res["is_anomaly_vs_mrp"] is False

    def test_reference_hierarchy_fallback_to_90d_low(self):
        res = resolve_historical_reference(
            current_price=1000.0,
            mrp=1500.0,
            median_90d=None,
            avg_30d=None,
            low_90d=1100.0,
        )
        assert res is not None
        assert res["reference_type"] == "90d_low"
        assert res["reference_price"] == 1100.0
        assert res["reference_label"] == "90-day lowest price"
        assert res["difference_pct"] == 9.1


class TestVerificationStatus:
    def test_warming_days_less_than_14(self):
        res = compute_verification_status(observation_days=10, observation_count=15)
        assert res["is_warming"] is True
        assert res["status"] == "WARMING"
        assert "Warming means DealFinder is still collecting" in res["warming_tooltip"]

    def test_warming_observations_less_than_3(self):
        res = compute_verification_status(observation_days=30, observation_count=2)
        assert res["is_warming"] is True
        assert res["status"] == "WARMING"

    def test_verified_mature_data(self):
        res = compute_verification_status(observation_days=90, observation_count=35)
        assert res["is_warming"] is False
        assert res["status"] == "VERIFIED"
        assert res["status_label"] == "Verified History"

    def test_zero_observations_data_unavailable(self):
        res = compute_verification_status(observation_days=0, observation_count=0)
        assert res["is_warming"] is True
        assert res["status"] == "DATA_UNAVAILABLE"


class TestRecommendationDecision:
    def test_warming_forces_insufficient_data(self):
        res = build_recommendation_decision(
            raw_rec="BUY",
            current_price=2949.0,
            hist_ref=None,
            is_warming=True,
            observation_days=5,
            observation_count=2,
            deal_score=85,
        )
        assert res["verdict"] == "INSUFFICIENT DATA"
        assert res["confidence_level"] == "LOW"
        assert "14 days" in res["what_could_change"]

    def test_buy_now_recommendation_with_threshold(self):
        hist_ref = {
            "reference_type": "90d_median",
            "reference_label": "90-day median",
            "reference_price": 6118.0,
            "difference_pct": 51.8,
            "difference_type": "BELOW",
        }
        res = build_recommendation_decision(
            raw_rec="BUY",
            current_price=2949.0,
            hist_ref=hist_ref,
            is_warming=False,
            observation_days=90,
            observation_count=28,
            deal_score=88,
        )
        assert res["verdict"] == "BUY NOW"
        assert res["verdict_class"] == "verdict-buy"
        assert res["confidence_level"] == "HIGH"
        assert "51.8% below 90-day median" in res["evidence"]
        assert "WAIT" in res["what_could_change"]
        assert "rises above" in res["what_could_change"]

    def test_wait_recommendation_with_threshold(self):
        res = build_recommendation_decision(
            raw_rec="WAIT",
            current_price=5000.0,
            hist_ref=None,
            is_warming=False,
            observation_days=60,
            observation_count=20,
            deal_score=60,
        )
        assert res["verdict"] == "WAIT"
        assert res["verdict_class"] == "verdict-wait"
        assert "drops below" in res["what_could_change"]
        assert "BUY NOW" in res["what_could_change"]

    def test_avoid_recommendation_with_threshold(self):
        res = build_recommendation_decision(
            raw_rec="AVOID",
            current_price=8000.0,
            hist_ref=None,
            is_warming=False,
            observation_days=45,
            observation_count=15,
            deal_score=35,
        )
        assert res["verdict"] == "AVOID"
        assert res["verdict_class"] == "verdict-avoid"
        assert "reduction below" in res["what_could_change"]


class TestDealScoreDisplay:
    def test_warming_display_text(self):
        res = format_deal_score_display(deal_score=85.0, is_warming=True, observation_days=8)
        assert res["is_insufficient"] is True
        assert res["display_text"] == "Warming (8/14 days)"

    def test_verified_display_text_with_components(self):
        res = format_deal_score_display(deal_score=85.0, is_warming=False, observation_days=90)
        assert res["is_insufficient"] is False
        assert res["display_text"] == "85 / 100"
        assert res["components"] is not None
        assert "price_depth" in res["components"]
        assert "history_depth" in res["components"]
        assert "price_stability" in res["components"]
        assert "cross_store" in res["components"]
        assert res["components"]["price_depth"] <= 40
        assert res["components"]["history_depth"] <= 25
        assert res["components"]["price_stability"] <= 20
        assert res["components"]["cross_store"] <= 15


class TestHumanExplanationSynthesis:
    def test_comprehensive_explanation(self):
        exp = generate_price_intelligence_explanation(
            current_price=2949.0,
            mrp=5799.0,
            median_90d=6118.0,
            observation_days=90,
            observation_count=28,
            raw_rec="BUY",
            deal_score=88,
        )
        summary = exp["human_explanation"]
        assert "₹2,949" in summary
        assert "₹5,799" in summary
        assert "49.1% below its official MRP" in summary
        assert "90-day median" in summary
        assert "51.8%" in summary
        assert "brand reduces official MRP" in summary


class TestFormatDealRowIntegration:
    def test_format_deal_row_outputs_price_explanation(self):
        row = {
            "variant_key": "test_prod|amazon_in",
            "store_id": "amazon_in",
            "url": "https://amazon.in/dp/B000TEST",
            "title": "Portronics Test Keyboard",
            "price": 2949.0,
            "mrp": 5799.0,
            "median_90d": 6118.0,
            "low_90d": 2800.0,
            "high_90d": 6500.0,
            "recommendation": "BUY",
            "deal_score": 88,
            "is_suspicious_discount": 0,
            "observation_days": 90,
            "observation_count": 28,
        }

        formatted = format_deal_row(row)
        assert formatted["price"] == 2949.0
        assert formatted["mrp"] == 5799.0
        assert formatted["displayed_discount_pct"] == 49.1
        assert formatted["verified_discount_pct"] == 51.8
        assert formatted["verified_discount_basis"] == "90-day median"
        assert "price_explanation" in formatted
        
        pe = formatted["price_explanation"]
        assert pe["listed_discount"]["percentage"] == 49.1
        assert pe["historical_reference"]["reference_price"] == 6118.0
        assert pe["historical_reference"]["is_anomaly_vs_mrp"] is True
        assert pe["recommendation"]["verdict"] == "BUY NOW"
        assert pe["deal_score"]["display_text"] == "88 / 100"

