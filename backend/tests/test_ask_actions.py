import pytest
from app.services.ask_dealfinder.models import (
    AskActionRequest,
    AskActionResponse,
    AskDealFinderResponse,
    NormalizedProduct,
    ShoppingRequirements,
)
from app.services.ask_dealfinder.service import execute_ask_action
from app.services.ask_dealfinder.session_manager import ask_session_manager


@pytest.fixture
def sample_products():
    return [
        NormalizedProduct(
            id="prod_mic_premium",
            name="Rode Wireless ME Compact Wireless Microphone",
            price=8990.0,
            original_price=11990.0,
            rating=4.5,
            review_count=1240,
            brand="Rode",
            store="Amazon",
            url="https://amazon.in/dp/B0BYM5K5YQ",
            requirement_match_score=92.0,
            use_case_fit=90.0,
            category="Audio",
            why_recommended="Industry-leading audio quality with GainAssist technology.",
        ),
        NormalizedProduct(
            id="prod_mic_budget",
            name="Boya BY-M1 Omnidirectional Lavalier Mic",
            price=799.0,
            original_price=1999.0,
            rating=4.1,
            review_count=15420,
            brand="Boya",
            store="Amazon",
            url="https://amazon.in/dp/B076B8G5D8",
            requirement_match_score=81.0,
            use_case_fit=80.0,
            category="Audio",
            why_recommended="Best ultra-budget entry lavalier mic for voice recording.",
        ),
        NormalizedProduct(
            id="prod_mic_mid",
            name="JBL Commercial CSLM20 Lavalier Microphone",
            price=999.0,
            original_price=1499.0,
            rating=4.2,
            review_count=3200,
            brand="JBL",
            store="Flipkart",
            url="https://flipkart.com/jbl-cslm20",
            requirement_match_score=85.0,
            use_case_fit=84.0,
            category="Audio",
            why_recommended="Reliable earphone-monitoring supported lapel mic.",
        ),
    ]


@pytest.fixture
def active_session(sample_products):
    reqs = ShoppingRequirements(
        product_type="microphone",
        category="Audio",
        budget_max=10000.0,
        use_case=["instagram_reels", "video_creation"],
    )
    session = ask_session_manager.get_or_create_session(
        session_id="test_sess_actions_001",
        query="I want a budget friendly microphone for Instagram reels and video creation.",
        requirements=reqs,
        products=sample_products,
    )
    return session


@pytest.mark.asyncio
async def test_find_cheaper_action(active_session):
    req = AskActionRequest(
        action="FIND_CHEAPER",
        session_id=active_session.session_id,
        product_id="prod_mic_premium",
    )
    res = await execute_ask_action(req)
    assert res.action == "FIND_CHEAPER"
    assert len(res.alternatives) >= 1
    # Check that cheaper options are indeed cheaper
    for alt in res.alternatives:
        assert alt["price"] < 8990.0
        assert "what_you_sacrifice" in alt
        assert "what_you_get" in alt
    assert "cheaper alternatives" in res.answer.lower()


@pytest.mark.asyncio
async def test_find_better_action(active_session):
    # Select the budget mic and find better
    req = AskActionRequest(
        action="FIND_BETTER",
        session_id=active_session.session_id,
        product_id="prod_mic_budget",
    )
    res = await execute_ask_action(req)
    assert res.action == "FIND_BETTER"
    assert len(res.alternatives) >= 1
    # Better options should have higher rating or higher match score
    for alt in res.alternatives:
        prod = alt["product"]
        assert prod["rating"] >= 4.1 or prod["requirement_match_score"] >= 81.0


@pytest.mark.asyncio
async def test_compare_top_products_action(active_session):
    req = AskActionRequest(
        action="COMPARE_TOP_PRODUCTS",
        session_id=active_session.session_id,
    )
    res = await execute_ask_action(req)
    assert res.action == "COMPARE_TOP_PRODUCTS"
    assert res.comparison_data is not None
    assert "product_a" in res.comparison_data
    assert "product_b" in res.comparison_data
    assert "verdict" in res.comparison_data
    assert "specs_comparison" in res.comparison_data
    assert "Comparing Top 2 Options" in res.answer


@pytest.mark.asyncio
async def test_why_this_one_action(active_session):
    req = AskActionRequest(
        action="EXPLAIN_RECOMMENDATION",
        session_id=active_session.session_id,
        product_id="prod_mic_premium",
    )
    res = await execute_ask_action(req)
    assert res.action == "EXPLAIN_RECOMMENDATION"
    assert res.why_recommended != ""
    assert res.requirement_fit is not None
    assert "Why Rode Wireless ME" in res.answer or "Rode" in res.answer


@pytest.mark.asyncio
async def test_challenge_recommendation_action(active_session):
    req = AskActionRequest(
        action="CHALLENGE_RECOMMENDATION",
        session_id=active_session.session_id,
        product_id="prod_mic_premium",
    )
    res = await execute_ask_action(req)
    assert res.action == "CHALLENGE_RECOMMENDATION"
    assert res.recommendation_challenge is not None
    assert "Recommendation Challenge" in res.answer


@pytest.mark.asyncio
async def test_check_deal_action(active_session):
    req = AskActionRequest(
        action="CHECK_DEAL",
        session_id=active_session.session_id,
        product_id="prod_mic_premium",
    )
    res = await execute_ask_action(req)
    assert res.action == "CHECK_DEAL"
    assert res.deal_truth is not None
    assert res.buyer_guardian is not None
    assert res.state_delta["deal_status"] in ("VERIFIED", "LIKELY GENUINE", "SUSPICIOUS", "INSUFFICIENT DATA")
    assert "Deal Verification for" in res.answer


@pytest.mark.asyncio
async def test_budget_actions(active_session):
    # Spend more
    req_more = AskActionRequest(
        action="INCREASE_BUDGET",
        session_id=active_session.session_id,
    )
    res_more = await execute_ask_action(req_more)
    assert res_more.action == "INCREASE_BUDGET"
    assert res_more.state_delta["new_budget"] > 0
    assert "increased" in res_more.answer.lower()

    # Spend less
    req_less = AskActionRequest(
        action="DECREASE_BUDGET",
        session_id=active_session.session_id,
    )
    res_less = await execute_ask_action(req_less)
    assert res_less.action == "DECREASE_BUDGET"
    assert "decreased" in res_less.answer.lower()


@pytest.mark.asyncio
async def test_archetypes_selection(active_session):
    req_budget = AskActionRequest(
        action="BEST_BUDGET_PICK",
        session_id=active_session.session_id,
    )
    res_budget = await execute_ask_action(req_budget)
    assert res_budget.action == "BEST_BUDGET_PICK"
    assert res_budget.current_product is not None
    assert res_budget.current_product.price == 799.0


def test_api_endpoint_ask_action(active_session):
    from fastapi.testclient import TestClient
    from app.main import app

    client = TestClient(app)
    # Test valid action
    resp = client.post(
        "/api/v1/ask/action",
        json={
            "action": "FIND_CHEAPER",
            "session_id": active_session.session_id,
            "product_id": "prod_mic_premium",
        },
    )
    assert resp.status_code == 200
    data = resp.json()
    assert data["action"] == "FIND_CHEAPER"
    assert data["session_id"] == active_session.session_id
    assert len(data["alternatives"]) >= 1

    # Test compare top products
    resp_comp = client.post(
        "/api/v1/ask/action",
        json={
            "action": "COMPARE_TOP_PRODUCTS",
            "session_id": active_session.session_id,
        },
    )
    assert resp_comp.status_code == 200
    assert resp_comp.json()["comparison_data"] is not None

    # Test missing action
    resp_invalid = client.post(
        "/api/v1/ask/action",
        json={
            "action": "",
            "session_id": active_session.session_id,
        },
    )
    assert resp_invalid.status_code in (400, 422)

