import pytest
from app.services.ask_dealfinder.extractor import extract_requirements
from app.services.ask_dealfinder.context_updater import classify_follow_up, update_requirements_from_follow_up, FollowUpType
from app.services.ask_dealfinder.models import NormalizedProduct, ShoppingRequirements
from app.services.ask_dealfinder.session_manager import ask_session_manager
from app.services.ask_dealfinder.ranker import (
    generate_trade_offs,
    generate_why_recommended,
    generate_personalized_decision,
    compute_budget_utilization,
    compute_feature_scores,
)
from app.services.ask_dealfinder.service import _is_follow_up_query, ask_dealfinder


@pytest.mark.asyncio
async def test_scenario_a_clean_reset_between_laptop_and_smartphone():
    """TEST A: Standalone smartphone query after laptop query must NOT leak laptop requirements."""
    laptop_query = (
        "I need a laptop for engineering college, coding, gaming and video editing. "
        "My maximum budget is ₹60,000. I need at least 16GB RAM and 512GB SSD. Gaming is my highest priority."
    )
    laptop_reqs = extract_requirements(laptop_query)
    assert laptop_reqs.product_type == "laptop"
    assert laptop_reqs.budget_max == 60000.0
    assert "college" in laptop_reqs.use_case
    assert "coding" in laptop_reqs.use_case
    assert "gaming" in laptop_reqs.use_case

    # Create session with laptop query
    session = ask_session_manager.get_or_create_session(
        session_id="test_sess_clean_reset",
        query=laptop_query,
        requirements=laptop_reqs,
        products=[
            NormalizedProduct(
                name="Lenovo IdeaPad Gaming Laptop (16GB RAM, 512GB SSD)",
                price=55000.0,
                store="TechBazaar",
                url="https://techbazaar.in/lenovo-laptop",
                product_type="laptop",
                specifications={"RAM": "16GB", "Storage": "512GB SSD", "Processor": "Ryzen 5"},
            )
        ],
    )

    smartphone_query = "I want to buy one smartphone my budget is 25000rs purpose is camera and gaming"

    # Verify follow-up heuristic explicitly rejects category switch / new query
    is_fu = _is_follow_up_query(smartphone_query, session.products, session.requirements)
    assert is_fu is False, "A new smartphone query after laptop session must not be flagged as a follow-up"

    action = classify_follow_up(smartphone_query, session)
    assert action == FollowUpType.NEW_SEARCH

    # Execute full ask_dealfinder service call with the session_id
    resp = await ask_dealfinder(query=smartphone_query, session_id="test_sess_clean_reset")
    reqs = resp.requirements

    assert reqs.product_type == "smartphone"
    assert reqs.budget_max == 25000.0
    assert "camera" in reqs.use_case
    assert "gaming" in reqs.use_case
    assert reqs.ram_min_gb is None
    assert reqs.storage_min_gb is None

    # Verify complete absence of laptop contamination
    assert "laptop" not in reqs.use_case
    assert "college" not in reqs.use_case
    assert "coding" not in reqs.use_case
    assert "engineering" not in reqs.use_case


def test_scenario_b_brand_follow_up():
    """TEST B: Brand follow-up preserves category, budget, and use cases."""
    initial_query = "I want a smartphone under ₹25,000 for camera and gaming."
    reqs = extract_requirements(initial_query)

    dummy_product = NormalizedProduct(
        name="Realme 12 Pro (8GB RAM, 128GB)",
        price=23999.0,
        store="ClickMart",
        url="https://clickmart.in/realme12",
        product_type="smartphone",
        specifications={"RAM": "8GB", "Storage": "128GB"},
    )
    session = ask_session_manager.get_or_create_session(
        session_id="test_sess_brand_fu",
        query=initial_query,
        requirements=reqs,
        products=[dummy_product],
    )

    fu_query = "What about Samsung?"
    assert _is_follow_up_query(fu_query, session.products, session.requirements) is True

    action = classify_follow_up(fu_query, session)
    assert action == FollowUpType.BRAND_FILTER

    updated_reqs, update_intent = update_requirements_from_follow_up(session, fu_query, action)
    assert updated_reqs.product_type == "smartphone"
    assert updated_reqs.budget_max == 25000.0
    assert "camera" in updated_reqs.use_case
    assert "gaming" in updated_reqs.use_case
    assert "Samsung" in updated_reqs.brand_preferences


def test_scenario_c_budget_follow_up():
    """TEST C: Budget follow-up updates ONLY the budget ceiling."""
    initial_query = "I want a smartphone under ₹25,000 for camera and gaming."
    reqs = extract_requirements(initial_query)

    dummy_product = NormalizedProduct(
        name="Realme 12 Pro (8GB RAM, 128GB)",
        price=23999.0,
        store="ClickMart",
        url="https://clickmart.in/realme12",
        product_type="smartphone",
        specifications={"RAM": "8GB", "Storage": "128GB"},
    )
    session = ask_session_manager.get_or_create_session(
        session_id="test_sess_budget_fu",
        query=initial_query,
        requirements=reqs,
        products=[dummy_product],
    )

    fu_query = "What if I can spend ₹30,000?"
    assert _is_follow_up_query(fu_query, session.products, session.requirements) is True

    action = classify_follow_up(fu_query, session)
    assert action == FollowUpType.SPEC_UPDATE

    updated_reqs, update_intent = update_requirements_from_follow_up(session, fu_query, action)
    assert updated_reqs.product_type == "smartphone"
    assert updated_reqs.budget_max == 30000.0
    assert "camera" in updated_reqs.use_case
    assert "gaming" in updated_reqs.use_case


def test_scenario_d_product_field_mapping_integrity():
    """TEST D: RAM is NEVER swapped with Storage."""
    product = NormalizedProduct(
        name="Infinix SMART 8 (Timber Black, 128 GB) (6 GB RAM)",
        price=11999.0,
        store="TechBazaar",
        url="https://techbazaar.in/infinix",
        product_type="smartphone",
        specifications={"RAM": "6GB", "Storage": "128GB"},
    )
    reqs = ShoppingRequirements(
        product_type="smartphone",
        budget_max=25000.0,
        use_case=["camera", "gaming"],
    )

    what_you_get, what_you_sacrifice, main_comp = generate_trade_offs(product, reqs)

    # Must contain 6GB RAM
    assert any("6GB RAM" in item for item in what_you_get), f"what_you_get: {what_you_get}"
    # Must contain 128GB storage
    assert any("128GB storage" in item for item in what_you_get), f"what_you_get: {what_you_get}"
    # Must NEVER say 128GB RAM
    assert not any("128GB RAM" in item or "128 GB RAM" in item for item in what_you_get), f"what_you_get: {what_you_get}"


def test_scenario_e_no_hallucinated_college_coding_context():
    """TEST E: Smartphone explanation must NOT contain college, coding, or engineering."""
    product = NormalizedProduct(
        name="Infinix SMART 8",
        brand="Infinix",
        price=11999.0,
        store="TechBazaar",
        url="https://techbazaar.in/infinix",
        product_type="smartphone",
        specifications={"RAM": "6GB", "Storage": "128GB"},
    )
    reqs = ShoppingRequirements(
        product_type="smartphone",
        budget_max=25000.0,
        use_case=["camera", "gaming"],
    )
    b_util = compute_budget_utilization(product, reqs)
    pers_dec = generate_personalized_decision(product, reqs, [])
    why_recommended = generate_why_recommended(product, reqs, b_util, pers_dec)

    combined_text = (
        why_recommended + " " +
        " ".join(pers_dec["reasons"]) + " " +
        pers_dec["verdict_text"] + " " +
        " ".join(pers_dec["best_for"])
    ).lower()

    for forbidden in ["college", "coding", "engineering", "laptop", "16gb ram", "512gb ssd"]:
        assert forbidden not in combined_text, f"Forbidden token '{forbidden}' found in explanation: {combined_text}"


def test_no_invented_priority():
    """Verify that 'camera and gaming' assigns equal high priority without inventing gaming as critical."""
    query = "I want to buy one smartphone my budget is 25000rs purpose is camera and gaming"
    reqs = extract_requirements(query)
    assert reqs.use_case == ["camera", "gaming"]
    assert reqs.primary_requirement is None
    assert reqs.priority_order == []
    assert reqs.requirements.get("camera", {}).get("priority") == "high"
    assert reqs.requirements.get("gaming", {}).get("priority") == "high"


def test_feature_scores_not_verified():
    """Missing feature data returns 'Not verified' instead of fake numbers."""
    product = NormalizedProduct(
        name="Generic Smartphone X",
        price=15000.0,
        store="StoreA",
        url="https://storea.in/phone",
        product_type="smartphone",
        specifications={"RAM": "6GB", "Storage": "128GB"},
    )
    scores = compute_feature_scores(product)
    assert scores["camera"] == "Not verified"
    assert scores["performance"] == "Not verified"
    assert scores["battery"] == "Not verified"
