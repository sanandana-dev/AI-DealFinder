"""
Comprehensive Automated Test Suite for Multi-Turn Follow-up in Ask DealFinder.

Tests:
1. New search isolation
2. Brand follow-up
3. Budget follow-up
4. Priority follow-up
5. Product reference ("What about the second one?")
6. First/second product reference
7. Comparison ("Compare the first and second options")
8. Cheaper product ("Show me a cheaper one")
9. Same requirements + new brand ("Same requirements but HP")
10. Explanation-only follow-up ("Why did you recommend the first one?")
11. New category resets context (laptop -> smartphone)
12. Conversation ID persistence
13. Conversation isolation (Session A vs Session B)
14. Sparse intent merge (preserving unchanged fields)
15. Qwen follow-up extraction & fallback
16. Multi-turn sequence (Exact 7 turns + clean new search)
"""
import pytest
import uuid
from typing import Dict, Any, List
from unittest.mock import AsyncMock, patch

from app.services.ask_dealfinder.models import (
    ShoppingRequirements,
    NormalizedProduct,
    AskDealFinderResponse,
    ConversationState,
)
from app.services.ask_dealfinder.context_updater import (
    classify_follow_up,
    update_requirements_from_follow_up,
    FollowUpType,
)
from app.services.ask_dealfinder.session_manager import (
    AskSession,
    AskSessionManager,
    ask_session_manager,
)
from app.services.ask_dealfinder.service import ask_dealfinder
from app.ai.qwen_intent import extract_follow_up_delta_with_fallback_chain


def _make_dummy_laptop(name: str, brand: str, price: float, gaming_score: float = 6.0, coding_score: float = 8.0, gpu: str = "Integrated") -> NormalizedProduct:
    return NormalizedProduct(
        name=name,
        brand=brand,
        product_type="laptop",
        price=price,
        store="Amazon",
        url=f"https://amazon.in/{name.replace(' ', '_')}",
        rating=4.3,
        deal_score=85,
        requirement_match_score=90,
        specifications={"RAM": "16GB", "Storage": "512GB SSD", "GPU": gpu},
        use_case_scores={"gaming": gaming_score, "coding": coding_score, "college": 8.5, "engineering": 8.0},
        what_you_get=["16GB RAM", "512GB SSD", f"Verified {brand} laptop"],
        what_you_sacrifice=["Standard battery life"],
    )


def _make_dummy_phone(name: str, brand: str, price: float, camera_score: float = 8.5, gaming_score: float = 7.5) -> NormalizedProduct:
    return NormalizedProduct(
        name=name,
        brand=brand,
        product_type="smartphone",
        category="smartphone",
        price=price,
        store="Flipkart",
        url=f"https://flipkart.com/{name.replace(' ', '_')}",
        rating=4.4,
        deal_score=88,
        requirement_match_score=92,
        specifications={"RAM": "8GB", "Storage": "128GB", "Camera": "50MP OIS"},
        use_case_scores={"camera": camera_score, "gaming": gaming_score},
        what_you_get=["50MP OIS Camera", "Fast Charging"],
        what_you_sacrifice=["No headphone jack"],
    )


@pytest.fixture
def mock_session():
    prods = [
        _make_dummy_laptop("Acer Aspire 7 Gaming", "Acer", 54990.0, gaming_score=7.8, coding_score=8.5, gpu="RTX 3050"),
        _make_dummy_laptop("HP Victus 15 Gaming", "HP", 58990.0, gaming_score=8.2, coding_score=8.5, gpu="RTX 3050"),
        _make_dummy_laptop("Lenovo IdeaPad Gaming 3", "Lenovo", 56990.0, gaming_score=7.5, coding_score=8.5, gpu="GTX 1650"),
    ]
    reqs = ShoppingRequirements(
        product_type="laptop",
        category="laptop",
        budget_max=60000.0,
        ram_min_gb=16,
        storage_min_gb=512,
        storage_type="SSD",
        use_case=["engineering", "college", "coding", "gaming"],
        required_specs={"ram": "16GB", "storage": "512GB SSD"},
        priority_order=[],
    )
    sess = AskSession(
        session_id=str(uuid.uuid4()),
        original_query="I need a laptop for engineering college, coding and gaming under ₹60,000.",
        requirements=reqs,
        products=prods,
    )
    sess.index_products(prods)
    return sess


# ---------------------------------------------------------------------------
# TEST 1: New Search Isolation & Category Switch
# ---------------------------------------------------------------------------
def test_new_search_detection(mock_session):
    # Completely new category query
    q = "I want a smartphone under ₹25,000 for camera and gaming."
    action = classify_follow_up(q, mock_session)
    assert action == FollowUpType.NEW_SEARCH

    # Washing machine search
    q2 = "I want a washing machine under ₹30,000."
    action2 = classify_follow_up(q2, mock_session)
    assert action2 == FollowUpType.NEW_SEARCH


# ---------------------------------------------------------------------------
# TEST 2: Brand Follow-up (Scenario 1)
# ---------------------------------------------------------------------------
def test_brand_follow_up_classification_and_merge(mock_session):
    q = "What about HP?"
    action = classify_follow_up(q, mock_session)
    assert action == FollowUpType.BRAND_FILTER

    new_reqs, update = update_requirements_from_follow_up(mock_session, q, action)
    assert new_reqs.brand_preferences == ["HP"]
    assert new_reqs.budget_max == 60000.0
    assert new_reqs.ram_min_gb == 16
    assert new_reqs.storage_min_gb == 512
    assert "engineering" in new_reqs.use_case
    assert "coding" in new_reqs.use_case
    assert "gaming" in new_reqs.use_case


# ---------------------------------------------------------------------------
# TEST 3: Budget Follow-up (Scenario 2)
# ---------------------------------------------------------------------------
def test_budget_follow_up_classification_and_merge(mock_session):
    q = "What if I can spend ₹70,000?"
    action = classify_follow_up(q, mock_session)
    assert action == FollowUpType.SPEC_UPDATE

    new_reqs, update = update_requirements_from_follow_up(mock_session, q, action)
    assert new_reqs.budget_max == 70000.0
    # Category, specs, and use cases remain intact
    assert new_reqs.product_type == "laptop"
    assert new_reqs.ram_min_gb == 16
    assert new_reqs.storage_min_gb == 512
    assert "coding" in new_reqs.use_case


# ---------------------------------------------------------------------------
# TEST 4: Priority Follow-up (Scenario 3 & 4)
# ---------------------------------------------------------------------------
def test_priority_follow_up_classification_and_merge(mock_session):
    # Scenario 3: Gaming is more important to me than coding
    q = "Gaming is more important to me than coding."
    action = classify_follow_up(q, mock_session)
    assert action == FollowUpType.PRIORITY_CHANGE

    new_reqs, update = update_requirements_from_follow_up(mock_session, q, action)
    assert new_reqs.priority_order == ["gaming"]
    assert new_reqs.priority_weights.get("gaming") == "high"
    # Coding and engineering MUST NOT be removed
    assert "engineering" in new_reqs.use_case
    assert "coding" in new_reqs.use_case
    assert "gaming" in new_reqs.use_case

    # Scenario 4: Better option for gaming
    q2 = "Is there a better one for gaming?"
    action2 = classify_follow_up(q2, mock_session)
    assert action2 in (FollowUpType.BETTER_OPTION, FollowUpType.PRIORITY_CHANGE)


# ---------------------------------------------------------------------------
# TEST 5: Product Reference & Ordinals (Scenario 5 & 6)
# ---------------------------------------------------------------------------
def test_product_reference_resolution(mock_session):
    # Turn 1: 1. Acer, 2. HP, 3. Lenovo
    # "second one" -> HP
    p2 = mock_session.resolve_product_reference("What about the second one?")
    assert p2 is not None
    assert p2.brand == "HP"

    # "first one" -> Acer
    p1 = mock_session.resolve_product_reference("Is the first one good for gaming?")
    assert p1 is not None
    assert p1.brand == "Acer"

    # "first HP option" -> HP
    p_hp = mock_session.resolve_product_reference("Is the first HP option good for gaming?")
    assert p_hp is not None
    assert p_hp.brand == "HP"


# ---------------------------------------------------------------------------
# TEST 6: Comparison (Scenario 7)
# ---------------------------------------------------------------------------
def test_comparison_classification(mock_session):
    q = "Compare the first and second options."
    action = classify_follow_up(q, mock_session)
    assert action == FollowUpType.COMPARISON


# ---------------------------------------------------------------------------
# TEST 7: Cheaper Option (Scenario 8)
# ---------------------------------------------------------------------------
def test_cheaper_option_classification_and_merge(mock_session):
    q = "Show me a cheaper one."
    action = classify_follow_up(q, mock_session)
    assert action == FollowUpType.CHEAPER_OPTION

    new_reqs, update = update_requirements_from_follow_up(mock_session, q, action)
    assert new_reqs.budget_max is not None
    assert new_reqs.budget_max < 60000.0
    assert "gaming" in new_reqs.use_case


# ---------------------------------------------------------------------------
# TEST 8: Same Requirements (Scenario 9)
# ---------------------------------------------------------------------------
def test_same_requirements_follow_up(mock_session):
    q = "Same requirements but HP."
    action = classify_follow_up(q, mock_session)
    assert action == FollowUpType.SAME_REQUIREMENTS

    new_reqs, update = update_requirements_from_follow_up(mock_session, q, action)
    assert new_reqs.brand_preferences == ["HP"]
    assert new_reqs.budget_max == 60000.0
    assert "coding" in new_reqs.use_case
    assert "gaming" in new_reqs.use_case


# ---------------------------------------------------------------------------
# TEST 9: Explanation-Only (No search)
# ---------------------------------------------------------------------------
def test_explanation_only_classification(mock_session):
    q = "Why did you recommend the first one?"
    action = classify_follow_up(q, mock_session)
    assert action == FollowUpType.EXPLANATION


# ---------------------------------------------------------------------------
# TEST 10: Conversation State Schema Completeness
# ---------------------------------------------------------------------------
def test_conversation_state_structure(mock_session):
    state: ConversationState = mock_session.to_conversation_state()
    assert state.conversation_id == mock_session.session_id
    assert state.turn_number >= 1
    assert state.category == "laptop"
    assert state.budget_max == 60000.0
    assert "gaming" in state.use_cases
    assert len(state.current_products) == 3
    assert state.current_product_ids is not None
    assert "1" in state.current_product_index_map
    assert "2" in state.current_product_index_map


# ---------------------------------------------------------------------------
# TEST 11: Conversation Isolation
# ---------------------------------------------------------------------------
def test_session_isolation():
    manager = AskSessionManager()
    s1 = manager.get_or_create_session(
        session_id="user-session-1",
        query="laptop under 50000",
        requirements=ShoppingRequirements(category="laptop", budget_max=50000.0),
    )
    s2 = manager.get_or_create_session(
        session_id="user-session-2",
        query="smartphone under 20000",
        requirements=ShoppingRequirements(category="smartphone", budget_max=20000.0),
    )

    assert s1.requirements.category == "laptop"
    assert s2.requirements.category == "smartphone"
    assert s1.session_id != s2.session_id


# ---------------------------------------------------------------------------
# TEST 12: REQUIRED END-TO-END 7-TURN SEQUENCE + CLEAN NEW SEARCH
# ---------------------------------------------------------------------------
@pytest.mark.asyncio
async def test_required_e2e_multi_turn_flow():
    """
    Executes the exact 7-turn conversation sequence:
    TURN 1: "I need a laptop for engineering college, coding, gaming and video editing. My maximum budget is ₹60,000. I want at least 16GB RAM and 512GB SSD."
    TURN 2: "Gaming is more important to me than coding."
    TURN 3: "What about HP?"
    TURN 4: "Is the first HP option good for gaming?"
    TURN 5: "What if I increase my budget to ₹70,000?"
    TURN 6: "Compare the first and second options."
    TURN 7: "Why did you recommend the first one?"
    NEW SEARCH: "I want a smartphone under ₹25,000 for camera and gaming."
    """
    from app.models import SearchResponse, UnifiedProductItem, ParsedIntent

    def _make_unified(title: str, brand: str, price: float, store: str, url: str, rating: float = 4.3) -> UnifiedProductItem:
        return UnifiedProductItem(
            title=title,
            brand=brand,
            price=price,
            best_price=price,
            currency="INR",
            store=store,
            store_url=url,
            rating=rating,
            source="mock",
            last_checked="2026-10-05T00:00:00Z",
        )

    mock_laptops = [
        _make_unified("HP Victus 15 Gaming Laptop (16GB RAM, 512GB SSD, RTX 3050)", "HP", 58990.0, "Amazon", "https://amazon.in/hp-victus", 4.3),
        _make_unified("HP Pavilion Gaming Laptop (16GB RAM, 512GB SSD, GTX 1650)", "HP", 54990.0, "Flipkart", "https://flipkart.com/hp-pavilion", 4.2),
        _make_unified("HP Omen 16 Gaming Laptop (16GB RAM, 1TB SSD, RTX 4060)", "HP", 68990.0, "Amazon", "https://amazon.in/hp-omen", 4.6),
        _make_unified("Acer Aspire 7 Gaming Laptop (16GB RAM, 512GB SSD, RTX 3050)", "Acer", 53990.0, "Flipkart", "https://flipkart.com/acer-aspire", 4.1),
    ]

    mock_phones = [
        _make_unified("Samsung Galaxy M35 5G (8GB RAM, 128GB Storage, 50MP Camera)", "Samsung", 19999.0, "Amazon", "https://amazon.in/samsung-m35", 4.4),
        _make_unified("Motorola Edge 50 Neo (8GB RAM, 256GB Storage, 50MP Sony OIS)", "Motorola", 23999.0, "Flipkart", "https://flipkart.com/moto-edge-50", 4.5),
    ]

    async def _mock_search_fn(query: str, *args, **kwargs):
        is_phone = any(w in query.lower() for w in ("phone", "smartphone", "mobile", "samsung", "motorola"))
        items = mock_phones if is_phone else mock_laptops
        max_p = kwargs.get("max_price")
        if max_p:
            items = [p for p in items if p.price <= max_p * 1.05]
        return SearchResponse(
            query=query,
            total_matches=len(items),
            sources_checked=2,
            sources_successful=2,
            products=items,
            results=[],
            parsed_intent=ParsedIntent(raw_query=query, category="smartphone" if is_phone else "laptop"),
        )

    with patch("app.services.ask_dealfinder.service.run_search_with_fallback", side_effect=_mock_search_fn), \
         patch("app.services.ask_dealfinder.service.search_router.route_and_search", side_effect=_mock_search_fn):

        # TURN 1
        t1_q = "I need a laptop for engineering college, coding, gaming and video editing. My maximum budget is ₹60,000. I want at least 16GB RAM and 512GB SSD."
        resp1 = await ask_dealfinder(t1_q)
        assert resp1.success is True
        session_id = resp1.session_id
        assert session_id is not None
        assert resp1.requirements.product_type == "laptop"
        assert resp1.requirements.budget_max == 60000.0
        assert resp1.conversation_state is not None
        assert resp1.conversation_state.turn_number == 1
        assert "gaming" in resp1.conversation_state.use_cases
        assert "coding" in resp1.conversation_state.use_cases

        # TURN 2: Gaming is more important to me than coding.
        t2_q = "Gaming is more important to me than coding."
        resp2 = await ask_dealfinder(t2_q, session_id=session_id)
        assert resp2.success is True
        assert resp2.session_id == session_id
        assert resp2.is_follow_up is True
        assert resp2.conversation_state.priority_order == ["gaming"]
        # Make sure coding and engineering were NOT erased!
        assert "coding" in resp2.conversation_state.use_cases
        assert "engineering" in resp2.conversation_state.use_cases
        assert resp2.conversation_state.turn_number == 2

        # TURN 3: What about HP?
        t3_q = "What about HP?"
        resp3 = await ask_dealfinder(t3_q, session_id=session_id)
        assert resp3.success is True
        assert resp3.session_id == session_id
        assert resp3.is_follow_up is True
        assert resp3.requirements.brand_preferences == ["HP"]
        assert resp3.conversation_state.preferred_brands == ["HP"]
        assert resp3.conversation_state.budget_max == 60000.0
        assert resp3.conversation_state.turn_number == 3

        # TURN 4: Is the first HP option good for gaming?
        t4_q = "Is the first HP option good for gaming?"
        resp4 = await ask_dealfinder(t4_q, session_id=session_id)
        assert resp4.success is True
        assert resp4.session_id == session_id
        assert resp4.is_follow_up is True
        assert resp4.search_duration_ms == 0  # Zero store search
        assert "gaming" in resp4.answer.lower() or "hp" in resp4.answer.lower()
        assert resp4.conversation_state.turn_number == 4

        # TURN 5: What if I increase my budget to ₹70,000?
        t5_q = "What if I increase my budget to ₹70,000?"
        resp5 = await ask_dealfinder(t5_q, session_id=session_id)
        assert resp5.success is True
        assert resp5.session_id == session_id
        assert resp5.is_follow_up is True
        assert resp5.conversation_state.budget_max == 70000.0
        assert resp5.conversation_state.turn_number == 5

        # TURN 6: Compare the first and second options.
        t6_q = "Compare the first and second options."
        resp6 = await ask_dealfinder(t6_q, session_id=session_id)
        assert resp6.success is True
        assert resp6.session_id == session_id
        assert resp6.is_follow_up is True
        assert resp6.search_duration_ms == 0  # Comparison fast-path
        assert "comparison" in resp6.answer.lower() or "option 1" in resp6.answer.lower()
        assert resp6.conversation_state.turn_number == 6

        # TURN 7: Why did you recommend the first one?
        t7_q = "Why did you recommend the first one?"
        resp7 = await ask_dealfinder(t7_q, session_id=session_id)
        assert resp7.success is True
        assert resp7.session_id == session_id
        assert resp7.is_follow_up is True
        assert resp7.search_duration_ms == 0  # Explanation fast-path
        assert resp7.conversation_state.turn_number == 7

        # NEW INDEPENDENT SEARCH: Smartphone
        new_q = "I want a smartphone under ₹25,000 for camera and gaming."
        resp_new = await ask_dealfinder(new_q, session_id=session_id)
        assert resp_new.success is True
        assert resp_new.is_follow_up is False  # Clean new search!
        assert resp_new.requirements.product_type in ("smartphone", "mobile", "phone")
        assert resp_new.requirements.budget_max == 25000.0
        # CRITICAL CHECK: ZERO LAPTOP REQUIREMENTS LEAKED!
        assert "engineering" not in resp_new.conversation_state.use_cases
        assert "coding" not in resp_new.conversation_state.use_cases
        assert "video_editing" not in resp_new.conversation_state.use_cases
        assert resp_new.conversation_state.budget_max == 25000.0
        assert resp_new.conversation_state.category in ("smartphone", "mobile", "phone")


# ---------------------------------------------------------------------------
# TEST 13: Scenario 5 — Reference to Current Product ("What about the second one?")
# ---------------------------------------------------------------------------
@pytest.mark.asyncio
async def test_scenario_5_second_one_reference(mock_session):
    # Shortlist has 1. Acer, 2. HP, 3. Lenovo
    q = "What about the second one?"
    action = classify_follow_up(q, mock_session)
    assert action == FollowUpType.PRODUCT_QUESTION

    resolved = mock_session.resolve_product_reference(q)
    assert resolved is not None
    assert resolved.brand == "HP"
    assert "HP" in resolved.name


# ---------------------------------------------------------------------------
# TEST 14: Scenario 6 — Smartphone First One Reference ("Is the first one good for gaming?")
# ---------------------------------------------------------------------------
@pytest.mark.asyncio
async def test_scenario_6_first_one_smartphone_reference():
    # Smartphone shortlist: 1. Samsung, 2. Motorola, 3. Infinix
    phone_prods = [
        _make_dummy_phone("Samsung Galaxy M35", "Samsung", 19999.0, camera_score=8.5, gaming_score=7.5),
        _make_dummy_phone("Motorola Edge 50", "Motorola", 23999.0, camera_score=8.8, gaming_score=7.8),
        _make_dummy_phone("Infinix GT 20 Pro", "Infinix", 24999.0, camera_score=7.5, gaming_score=8.8),
    ]
    phone_reqs = ShoppingRequirements(
        product_type="smartphone",
        category="smartphone",
        budget_max=25000.0,
        use_case=["camera", "gaming"],
    )
    sess = AskSession(
        session_id="phone-sess-1",
        original_query="I need a smartphone under ₹25,000 for camera and gaming.",
        requirements=phone_reqs,
        products=phone_prods,
    )
    sess.index_products(phone_prods)

    q = "Is the first one good for gaming?"
    action = classify_follow_up(q, sess)
    assert action in (FollowUpType.PRODUCT_QUESTION, FollowUpType.PRODUCT_CAPABILITY_QUESTION)

    resolved = sess.resolve_product_reference(q)
    assert resolved is not None
    assert resolved.brand == "Samsung"
    assert "Samsung" in resolved.name


# ---------------------------------------------------------------------------
# TEST 15: Qwen Follow-up Extraction & Fallback Chain
# ---------------------------------------------------------------------------
@pytest.mark.asyncio
async def test_qwen_followup_delta_extraction_and_fallback():
    conv_state = {
        "category": "laptop",
        "budget_max": 60000,
        "use_cases": ["coding", "gaming"],
        "preferred_brands": [],
    }

    # 1. When external AI fails, safely returns empty dict (falls back to deterministic updater)
    class FailingProvider:
        def is_configured(self):
            return True
        async def generate(self, **kwargs):
            raise RuntimeError("API timeout")

    providers = {"self_hosted_qwen": FailingProvider(), "nvidia": FailingProvider()}
    delta = await extract_follow_up_delta_with_fallback_chain(conv_state, "What about HP?", providers=providers)
    assert isinstance(delta, dict)
    # The caller will execute classify_follow_up which resolves to BRAND_FILTER with HP


# ---------------------------------------------------------------------------
# TEST 16: Product Capability — Running Heavy AI Models Locally
# ---------------------------------------------------------------------------
@pytest.mark.asyncio
async def test_capability_question_heavy_ai_models(mock_session):
    # This is the exact query tested by the user: "this laptop can run heavy ai models locally"
    q = "this laptop can run heavy ai models locally"
    action = classify_follow_up(q, mock_session)
    assert action in (FollowUpType.PRODUCT_CAPABILITY_QUESTION, FollowUpType.PRODUCT_QUESTION)

    ask_session_manager._sessions[mock_session.session_id] = mock_session
    resp = await ask_dealfinder(q, session_id=mock_session.session_id)
    assert resp.success is True
    assert resp.is_follow_up is True
    assert resp.search_duration_ms == 0  # Zero network store searches!
    # Grounded response evaluating RTX 3050 and 16GB RAM for local AI models
    ans_lower = resp.answer.lower()
    assert "ai" in ans_lower
    assert "ram" in ans_lower
    assert "rtx 3050" in ans_lower or "gpu" in ans_lower
    # Must correctly note heavy model limits
    assert "heavy" in ans_lower or "vram" in ans_lower or "quantized" in ans_lower


# ---------------------------------------------------------------------------
# TEST 17: Product Specification Question — Dedicated GPU & RAM
# ---------------------------------------------------------------------------
@pytest.mark.asyncio
async def test_specification_question_gpu_ram(mock_session):
    ask_session_manager._sessions[mock_session.session_id] = mock_session

    # 1. Dedicated GPU
    q_gpu = "Does it have a dedicated GPU?"
    action_gpu = classify_follow_up(q_gpu, mock_session)
    assert action_gpu in (FollowUpType.PRODUCT_SPECIFICATION_QUESTION, FollowUpType.PRODUCT_QUESTION)

    resp_gpu = await ask_dealfinder(q_gpu, session_id=mock_session.session_id)
    assert resp_gpu.success is True
    assert resp_gpu.is_follow_up is True
    assert resp_gpu.search_duration_ms == 0
    assert "rtx 3050" in resp_gpu.answer.lower() or "dedicated" in resp_gpu.answer.lower()

    # 2. RAM inquiry
    q_ram = "How much RAM does this have?"
    resp_ram = await ask_dealfinder(q_ram, session_id=mock_session.session_id)
    assert resp_ram.success is True
    assert resp_ram.is_follow_up is True
    assert resp_ram.search_duration_ms == 0
    assert "16gb" in resp_ram.answer.lower()


# ---------------------------------------------------------------------------
# TEST 18: Alternative Request — "Show me another one"
# ---------------------------------------------------------------------------
@pytest.mark.asyncio
async def test_alternative_request(mock_session):
    ask_session_manager._sessions[mock_session.session_id] = mock_session

    q_alt = "Show me another one"
    action = classify_follow_up(q_alt, mock_session)
    assert action == FollowUpType.ALTERNATIVE_REQUEST

    resp = await ask_dealfinder(q_alt, session_id=mock_session.session_id)
    assert resp.success is True
    assert resp.is_follow_up is True
    assert resp.search_duration_ms == 0
    # Should recommend the second shortlisted option (HP Victus) as the alternative
    assert "hp victus" in resp.answer.lower() or "alternative" in resp.answer.lower()


# ---------------------------------------------------------------------------
# TEST 19: Explanation Questions — "Why did you recommend this?" & Trade-offs
# ---------------------------------------------------------------------------
@pytest.mark.asyncio
async def test_explanation_question(mock_session):
    ask_session_manager._sessions[mock_session.session_id] = mock_session

    q_why = "Why did you recommend this?"
    action = classify_follow_up(q_why, mock_session)
    assert action == FollowUpType.EXPLANATION

    resp = await ask_dealfinder(q_why, session_id=mock_session.session_id)
    assert resp.success is True
    assert resp.is_follow_up is True
    assert resp.search_duration_ms == 0
    assert resp.why_recommended != "" or resp.answer != ""


# ---------------------------------------------------------------------------
# TEST 20: Conversation Isolation Between Concurrent Users
# ---------------------------------------------------------------------------
@pytest.mark.asyncio
async def test_user_session_isolation():
    # User A searches for laptop under 60k
    sess_a = AskSession(
        session_id="user-a-sess",
        original_query="Laptop under 60000",
        requirements=ShoppingRequirements(product_type="laptop", budget_max=60000.0),
        products=[_make_dummy_laptop("Acer Aspire 7", "Acer", 54990.0)],
    )
    sess_a.index_products(sess_a.products)
    ask_session_manager._sessions[sess_a.session_id] = sess_a

    # User B searches for smartphone under 25k
    sess_b = AskSession(
        session_id="user-b-sess",
        original_query="Smartphone under 25000",
        requirements=ShoppingRequirements(product_type="smartphone", budget_max=25000.0),
        products=[_make_dummy_phone("Samsung M35", "Samsung", 19999.0)],
    )
    sess_b.index_products(sess_b.products)
    ask_session_manager._sessions[sess_b.session_id] = sess_b

    # User A asks follow-up
    resp_a = await ask_dealfinder("What about HP?", session_id="user-a-sess")
    # User B asks follow-up
    resp_b = await ask_dealfinder("Is the battery good?", session_id="user-b-sess")

    # Verify complete isolation
    assert resp_a.requirements.product_type == "laptop"
    assert "HP" in resp_a.requirements.brand_preferences
    assert resp_b.requirements.product_type == "smartphone"
    assert "HP" not in resp_b.requirements.brand_preferences
    assert resp_b.session_id == "user-b-sess"
    assert resp_a.session_id == "user-a-sess"


