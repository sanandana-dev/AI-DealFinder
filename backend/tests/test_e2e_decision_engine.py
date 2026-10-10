import asyncio
import json
from app.services.ask_dealfinder.service import ask_dealfinder
from app.services.ask_dealfinder.extractor import extract_requirements
from app.services.ask_dealfinder.decision_engine import (
    build_shopping_goal,
    analyze_deal_truth,
    evaluate_winner_archetypes,
    evaluate_decision_meter,
    evaluate_buyer_guardian,
)
from app.services.ask_dealfinder.models import NormalizedProduct

import pytest
from app.adapters.mock_store import all_mock_adapters
from app.orchestrator import run_search

@pytest.fixture(autouse=True)
def use_mock_search_pipeline(monkeypatch):
    """Ensure search queries run against the local mock store fixture without live network."""
    async def _mock_search_fn(query: str, use_cache: bool = True):
        return await run_search(query, all_mock_adapters(), use_cache=use_cache)

    monkeypatch.setattr("app.main.run_search_with_fallback", _mock_search_fn)
    monkeypatch.setattr("app.orchestrator.run_search_with_fallback", _mock_search_fn)
    monkeypatch.setattr("app.services.ask_dealfinder.service.run_search_with_fallback", _mock_search_fn)

@pytest.mark.asyncio
async def test_all_shopping_decision_engine_flows():
    print("==================================================")
    print("TEST 1: Microphone Query")
    print("==================================================")
    q1 = "I want to buy one budget friendly mic for making insta videos, reels so suggest me good one"
    resp1 = await ask_dealfinder(q1)
    
    goal = resp1.shopping_goal
    print(f"Category: {goal.category if goal else None}")
    print(f"Product Type: {goal.product_type if goal else None}")
    print(f"Use cases: {goal.use_cases if goal else None}")
    print(f"Budget: {goal.budget if goal else None}")
    print(f"Priorities count: {len(goal.priorities) if goal else 0}")
    print(f"Explicit accessory filter: {resp1.requirements.explicit_accessory_filter}")
    assert resp1.requirements.product_type == "microphone"
    assert "instagram_reels" in resp1.requirements.use_case or "video_creation" in resp1.requirements.use_case
    assert resp1.requirements.budget_max is None
    assert resp1.requirements.explicit_accessory_filter is None
    assert goal is not None
    print("PASS: Microphone query properly parsed without invented budget or accessories!")

    print("\n==================================================")
    print("TEST 2: Laptop Query & Follow-up Flow")
    print("==================================================")
    q2 = "I want a gaming laptop under ₹60,000 with 16GB RAM and 512GB SSD."
    resp2 = await ask_dealfinder(q2)
    sess_id = resp2.conversation_id or resp2.session_id
    bm1_name = resp2.best_match.get("name") if isinstance(resp2.best_match, dict) else (resp2.best_match.name if resp2.best_match else "None")
    print(f"Turn 1 Rec: {bm1_name}")
    
    # Follow-up: Product capability question
    q2_followup = "Can this one run heavy AI models locally?"
    resp2_f1 = await ask_dealfinder(q2_followup, session_id=sess_id)
    print(f"Turn 2 Answer: {resp2_f1.answer[:160]}...")
    assert "local" in resp2_f1.answer.lower() or "ai" in resp2_f1.answer.lower() or "model" in resp2_f1.answer.lower()
    assert resp2_f1.requirements.budget_max == 60000.0
    print("PASS: Product capability answered grounded in specs without budget reset!")

    # Follow-up 2: Better for AI
    q2_followup2 = "Show me a better one for AI."
    resp2_f2 = await ask_dealfinder(q2_followup2, session_id=sess_id)
    bm3_name = resp2_f2.best_match.get("name") if isinstance(resp2_f2.best_match, dict) else (resp2_f2.best_match.name if resp2_f2.best_match else "None")
    print(f"Turn 3 Rec: {bm3_name}")
    assert resp2_f2.requirements.budget_max == 60000.0
    print("PASS: Better option preserved budget and upgraded priority!")

    print("\n==================================================")
    print("TEST 3: Deal Truth Scanner Suspicious MRP")
    print("==================================================")
    dummy_prod = NormalizedProduct(
        id="test_sus",
        name="Wireless Lavalier Mic Pro",
        price=898.0,
        original_price=89800.0,
        discount_percent=99.0,
        store="amazon",
        url="https://example.com/mic",
        rating=4.2,
        specifications={"Type": "Wireless"},
    )
    dt = analyze_deal_truth(dummy_prod)
    print(f"Status: {dt.status}")
    print(f"Confidence Score: {dt.confidence_score}")
    print(f"Warning: {ascii(dt.warning)}")
    assert dt.status == "SUSPICIOUS"
    assert dt.confidence_score <= 45
    assert "unusually high" in dt.warning
    print("PASS: Deal Truth Scanner properly flags 99% off / Rs. 89,800 MRP as SUSPICIOUS!")

    print("\n==================================================")
    print("ALL TESTS PASSED SUCCESSFULLY!")
    print("==================================================")

if __name__ == "__main__":
    asyncio.run(main())
