"""
Comprehensive test suite for Ask DealFinder AI Shopping Decision Engine:
1. Problematic microphone extraction test (no invented budget, no accessories excluded, audio use cases)
2. Gaming laptop -> Can this run heavy AI models locally? -> Show me a better one for AI.
3. Deal Truth Scanner (suspicious MRP detection, unverified history, legitimate discount)
4. Winner Archetypes (Best for You, Best Budget Pick, Best Deal, Best Value, Best Performance)
5. Decision Meter & Buyer Guardian
6. Recommendation Challenge
"""
import pytest
from app.services.ask_dealfinder.extractor import extract_requirements
from app.services.ask_dealfinder.models import (
    NormalizedProduct,
    ShoppingRequirements,
    ShoppingGoal,
    DealTruthAnalysis,
)
from app.services.ask_dealfinder.decision_engine import (
    analyze_deal_truth,
    build_shopping_goal,
    evaluate_buyer_guardian,
    evaluate_decision_meter,
    evaluate_recommendation_challenge,
    evaluate_requirement_fit,
    evaluate_winner_archetypes,
)
from app.services.ask_dealfinder.context_updater import (
    FollowUpType,
    classify_follow_up,
    update_requirements_from_follow_up,
)
from app.services.ask_dealfinder.session_manager import AskSession
from app.services.ask_dealfinder.service import generate_grounded_product_answer


# =============================================================================
# 1. ACTUAL PROBLEMATIC QUERY TEST (Section 2 & 27)
# =============================================================================

def test_microphone_query_extraction_and_goal():
    """
    Test: 'I want to buy one budget friendly mic for making insta videos, reels so suggest me good one'
    Verify:
    - category is Audio
    - product_type is microphone
    - use_cases include video_creation / instagram_reels
    - NO invented budget (budget_max is None)
    - NO invented excluded accessories (explicit_accessory_filter is None)
    - NO unrelated college/coding requirements
    """
    query = "I want to buy one budget friendly mic for making insta videos, reels so suggest me good one"
    reqs = extract_requirements(query)

    assert reqs.product_type == "microphone"
    assert reqs.category == "Audio"
    assert "video_creation" in reqs.use_case or "instagram_reels" in reqs.use_case
    assert reqs.budget_max is None  # Never invent a budget
    assert reqs.explicit_accessory_filter is None  # Never claim user excluded accessories
    assert "coding" not in reqs.use_case
    assert "college" not in reqs.use_case

    # Test Shopping Goal Generation (Section 3)
    goal = build_shopping_goal(reqs, query)
    assert goal.product_type == "Wireless microphone"
    assert goal.category == "Audio"
    assert goal.budget is None
    assert goal.budget_display == "Not specified"
    assert any("Voice" in p for p in goal.priorities)
    assert any("Phone" in p for p in goal.priorities)
    assert any("Noise" in p for p in goal.priorities)
    assert any("Value" in p for p in goal.priorities)
    assert len(goal.constraints) == 0  # No invented constraints


# =============================================================================
# 2. GAMING LAPTOP -> AI CAPABILITY -> BETTER FOR AI TEST (Section 27)
# =============================================================================

def test_laptop_ai_capability_and_better_option_flow():
    """
    Test sequence:
    1. 'I want a gaming laptop under ₹60,000 with 16GB RAM and 512GB SSD.'
    2. 'Can this one run heavy AI models locally?'
    3. 'Show me a better one for AI.'
    """
    q1 = "I want a gaming laptop under ₹60,000 with 16GB RAM and 512GB SSD."
    reqs = extract_requirements(q1)

    assert reqs.product_type == "laptop"
    assert reqs.budget_max == 60000.0
    assert reqs.ram_min_gb == 16
    assert reqs.storage_min_gb == 512
    assert "gaming" in reqs.use_case

    laptop = NormalizedProduct(
        name="Lenovo LOQ 15 Gaming Laptop",
        price=58990.0,
        store="Amazon.in",
        url="https://amazon.in/dp/test1",
        specifications={
            "RAM": "16GB DDR5",
            "Storage": "512GB NVMe SSD",
            "Graphics": "NVIDIA GeForce RTX 3050 6GB",
            "Processor": "Intel Core i5-12450H",
        },
    )

    session = AskSession(
        session_id="test-session-ai",
        original_query=q1,
        requirements=reqs,
        products=[laptop],
    )

    # Step 2: "Can this one run heavy AI models locally?"
    q2 = "Can this one run heavy AI models locally?"
    action2 = classify_follow_up(q2, session)
    assert action2 == FollowUpType.PRODUCT_CAPABILITY_QUESTION

    # Answer should be grounded in verified specs, not hallucinated
    answer2 = generate_grounded_product_answer(laptop, q2, reqs, session)
    assert "Lenovo LOQ" in answer2
    assert "16GB" in answer2
    assert "RTX 3050" in answer2
    assert "cannot" in answer2.lower() or "not" in answer2.lower()  # Honest limit about heavy models
    assert session.requirements.budget_max == 60000.0  # Budget preserved

    # Step 3: "Show me a better one for AI."
    q3 = "Show me a better one for AI."
    action3 = classify_follow_up(q3, session)
    assert action3 == FollowUpType.BETTER_OPTION

    updated_reqs, delta = update_requirements_from_follow_up(session, q3, action3)
    assert "ai_ml" in updated_reqs.use_case
    assert updated_reqs.budget_max == 60000.0  # Budget preserved!
    assert updated_reqs.required_specs.get("gpu") == "dedicated"


# =============================================================================
# 3. DEAL TRUTH SCANNER TEST (Section 8, 9, 21, 28)
# =============================================================================

def test_deal_truth_suspicious_mrp():
    """
    Test: listed price ₹89,800 vs current price ₹898 (99% off).
    Must flag as SUSPICIOUS, NOT celebrate as amazing deal.
    """
    suspicious_prod = NormalizedProduct(
        name="Ultra High Def Wireless Collar Mic",
        price=898.0,
        original_price=89800.0,
        discount_percent=99.0,
        store="Flipkart",
        url="https://flipkart.com/test",
    )

    dt = analyze_deal_truth(suspicious_prod)
    assert dt.status == "SUSPICIOUS"
    assert dt.is_suspicious_mrp is True
    assert dt.warning is not None
    assert "unusually high" in dt.warning
    assert dt.deal_confidence < 50


def test_deal_truth_missing_history():
    """
    Test: Product with no MRP or unverified historical trend.
    Status must be INSUFFICIENT DATA, never fake historical prices.
    """
    prod = NormalizedProduct(
        name="Standard Lavalier Mic",
        price=448.0,
        original_price=None,
        discount_percent=None,
        store="Amazon.in",
        url="https://amazon.in/test",
    )

    dt = analyze_deal_truth(prod)
    assert dt.status == "INSUFFICIENT DATA"
    assert "Price history" in dt.status_label
    assert dt.is_suspicious_mrp is False
    assert dt.warning is None


def test_deal_truth_legitimate_discount():
    """
    Test: Plausible discount (e.g. ₹57,990 vs ₹69,990 = 17% off) from trusted retailer.
    Status must be VERIFIED or LIKELY GENUINE.
    """
    prod = NormalizedProduct(
        name="Acer Swift Go 14 Laptop",
        price=57990.0,
        original_price=69990.0,
        discount_percent=17.0,
        rating=4.2,
        store="Amazon.in",
        url="https://amazon.in/test",
    )

    dt = analyze_deal_truth(prod)
    assert dt.status in ("VERIFIED", "LIKELY GENUINE")
    assert dt.is_suspicious_mrp is False
    assert dt.deal_confidence >= 70


# =============================================================================
# 4. WINNER ARCHETYPES SEPARATION TEST (Section 4)
# =============================================================================

def test_winner_archetypes_separation():
    """
    Verify that Best for You, Best Budget Pick, Best Deal, Best Value, Best Performance
    are separated and do not all lazily default to the same product.
    """
    reqs = ShoppingRequirements(
        product_type="microphone",
        category="Audio",
        use_case=["video_creation", "instagram_reels"],
    )

    p_a = NormalizedProduct(
        name="Digimore Dual Wireless Mic with Noise Cancellation",
        price=1149.0,
        original_price=1699.0,
        discount_percent=32.0,
        store="Amazon.in",
        url="https://amazon.in/p_a",
        rating=4.3,
        deal_score=85.0,
        requirement_match_score=92.0,
        specifications={"Noise Cancellation": "Active ENC", "Range": "20m"},
    )
    p_b = NormalizedProduct(
        name="Global Impx K8 Mic for Reels",
        price=237.0,
        original_price=999.0,
        discount_percent=76.0,
        store="Flipkart",
        url="https://flipkart.com/p_b",
        requirement_match_score=68.0,
        deal_score=60.0,
    )
    p_c = NormalizedProduct(
        name="Mobizac Wireless Mic for Youtube Video",
        price=699.0,
        original_price=1299.0,
        discount_percent=46.0,
        store="Flipkart",
        url="https://flipkart.com/p_c",
        requirement_match_score=84.0,
        deal_score=88.0,
    )

    winners = evaluate_winner_archetypes([p_a, p_b, p_c], reqs)

    assert winners.best_for_you is not None
    assert winners.best_for_you.name == p_a.name  # Highest match score (92)
    assert winners.best_budget is not None
    assert winners.best_budget.name == p_b.name   # Lowest price (237)
    assert winners.best_for_you.product_id != winners.best_budget.product_id


# =============================================================================
# 5. DECISION METER & BUYER GUARDIAN TEST (Section 10 & 11)
# =============================================================================

def test_decision_meter_and_buyer_guardian():
    reqs = ShoppingRequirements(
        product_type="microphone",
        category="Audio",
        use_case=["video_creation"],
    )

    prod = NormalizedProduct(
        name="Mobizac K9 Wireless Mic",
        price=395.0,
        original_price=799.0,
        discount_percent=50.0,
        rating=4.1,
        store="Flipkart",
        url="https://flipkart.com/k9",
        specifications={"Connector": "Type-C", "Use": "Reels & Vlogging"},
    )

    deal_truth = analyze_deal_truth(prod, reqs)
    req_fit = evaluate_requirement_fit(prod, reqs)
    meter = evaluate_decision_meter(prod, req_fit, deal_truth, reqs)

    assert meter.product_fit_score > 0
    assert meter.verdict in ("BUY NOW", "CONSIDER BUYING", "CONSIDER WAITING", "CONSIDER ALTERNATIVE")
    assert meter.why is not None

    guardian = evaluate_buyer_guardian(prod, deal_truth)
    assert guardian.buying_confidence >= 50
    assert any(c.item == "Current price verified" and c.verified for c in guardian.checks)
    assert any(c.item == "Retailer identified" and c.verified for c in guardian.checks)


# =============================================================================
# 6. RECOMMENDATION CHALLENGE TEST (Section 12)
# =============================================================================

def test_recommendation_challenge():
    reqs = ShoppingRequirements(
        product_type="microphone",
        category="Audio",
        use_case=["video_creation"],
    )

    rec = NormalizedProduct(
        name="Basic K8 Collar Mic",
        price=237.0,
        store="Flipkart",
        url="https://flipkart.com/k8",
        requirement_match_score=70.0,
    )

    challenger = NormalizedProduct(
        name="Digimore Dual Wireless Mic with Active Noise Cancellation",
        price=1149.0,
        store="Amazon.in",
        url="https://amazon.in/digimore",
        requirement_match_score=94.0,
    )

    challenge = evaluate_recommendation_challenge(rec, [challenger], reqs)
    assert challenge.can_beat is True
    assert challenge.challenger_product_name == challenger.name
    assert challenge.price_difference == 1149.0 - 237.0
    assert any("verified" in g.lower() for g in challenge.gains)
    assert "Switch if" in challenge.decision
