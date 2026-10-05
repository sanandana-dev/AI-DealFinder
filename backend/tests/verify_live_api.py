"""
Live API End-to-End Verification for Ask DealFinder Multi-Turn Experience
Tests all 5 conversational scenarios against the FastAPI service (TestClient or live 127.0.0.1:8000).
"""
import sys
import json
from fastapi.testclient import TestClient
from app.main import app

client = TestClient(app)

def test_live_conversations():
    print("=" * 60)
    print("RUNNING E2E MULTI-TURN CONVERSATIONS")
    print("=" * 60)

    # -------------------------------------------------------------------------
    # TEST 1: Multi-turn Laptop Decision
    # -------------------------------------------------------------------------
    print("\n--- TEST 1: Gaming Laptop Multi-Turn ---")
    r1 = client.post("/api/v1/ask-dealfinder", json={
        "query": "I need a gaming laptop for engineering and coding under ₹60,000 with 16GB RAM and 512GB SSD."
    })
    assert r1.status_code == 200, f"R1 failed: {r1.text}"
    d1 = r1.json()
    conv_id = d1["conversation_id"]
    print(f"Turn 1 ConvID: {conv_id}")
    print(f"Turn 1 Decision: {d1.get('personalized_decision', {}).get('decision')}")
    print(f"Turn 1 Why: {d1.get('why_recommended', '')[:100]}...")
    assert d1.get("why_recommended"), "Why recommended missing"
    assert "what_you_get" in d1, "What you get missing"
    assert "what_you_sacrifice" in d1, "What you sacrifice missing"

    # Turn 2: "Is there a better one for gaming?"
    r2 = client.post("/api/v1/ask-dealfinder", json={
        "conversation_id": conv_id,
        "message": "Is there a better one for gaming?"
    })
    assert r2.status_code == 200, f"R2 failed: {r2.text}"
    d2 = r2.json()
    print(f"Turn 2 Answer:\n{d2['answer'][:200]}...")
    assert "gaming" in d2["answer"].lower()

    # Turn 3: "What about HP?"
    r3 = client.post("/api/v1/ask-dealfinder", json={
        "conversation_id": conv_id,
        "message": "What about HP?"
    })
    assert r3.status_code == 200, f"R3 failed: {r3.text}"
    d3 = r3.json()
    print(f"Turn 3 Answer:\n{d3['answer'][:150]}...")
    assert "hp" in d3["answer"].lower()

    # Turn 4: "Compare the first and second one."
    r4 = client.post("/api/v1/ask-dealfinder", json={
        "conversation_id": conv_id,
        "message": "Compare the first and second one."
    })
    assert r4.status_code == 200, f"R4 failed: {r4.text}"
    d4 = r4.json()
    print(f"Turn 4 Answer:\n{d4['answer'][:150]}...")
    assert "comparison" in d4["answer"].lower() or "versus" in d4["answer"].lower() or "vs" in d4["answer"].lower()

    # Turn 5: "Which one would you personally recommend for college?"
    r5 = client.post("/api/v1/ask-dealfinder", json={
        "conversation_id": conv_id,
        "message": "Which one would you personally recommend for college?"
    })
    assert r5.status_code == 200, f"R5 failed: {r5.text}"
    d5 = r5.json()
    print(f"Turn 5 Answer:\n{d5['answer'][:150]}...")
    assert "college" in d5["answer"].lower()

    # -------------------------------------------------------------------------
    # TEST 2: Phone Multi-Turn
    # -------------------------------------------------------------------------
    print("\n--- TEST 2: Phone Multi-Turn ---")
    p1 = client.post("/api/v1/ask-dealfinder", json={
        "query": "I need a phone under ₹25,000 with a good camera."
    })
    assert p1.status_code == 200
    p1_data = p1.json()
    p_conv_id = p1_data["conversation_id"]

    p2 = client.post("/api/v1/ask-dealfinder", json={
        "conversation_id": p_conv_id,
        "message": "What about Samsung?"
    })
    assert p2.status_code == 200
    p2_data = p2.json()
    print(f"Phone Turn 2 (Samsung):\n{p2_data['answer'][:120]}...")
    assert "samsung" in p2_data["answer"].lower()

    p3 = client.post("/api/v1/ask-dealfinder", json={
        "conversation_id": p_conv_id,
        "message": "Which has better battery?"
    })
    assert p3.status_code == 200
    p3_data = p3.json()
    print(f"Phone Turn 3 (Battery):\n{p3_data['answer'][:120]}...")
    assert "battery" in p3_data["answer"].lower()

    p4 = client.post("/api/v1/ask-dealfinder", json={
        "conversation_id": p_conv_id,
        "message": "Is the cheaper one worth buying?"
    })
    assert p4.status_code == 200
    p4_data = p4.json()
    print(f"Phone Turn 4 (Cheaper):\n{p4_data['answer'][:120]}...")

    # -------------------------------------------------------------------------
    # TEST 3: Clothing Category Preservation
    # -------------------------------------------------------------------------
    print("\n--- TEST 3: Boy's Shirt Category Preservation ---")
    c1 = client.post("/api/v1/ask-dealfinder", json={
        "query": "I need a shirt for a 9-10 year old boy under ₹500."
    })
    assert c1.status_code == 200
    c1_data = c1.json()
    c_conv_id = c1_data["conversation_id"]

    c2 = client.post("/api/v1/ask-dealfinder", json={
        "conversation_id": c_conv_id,
        "message": "Show me better quality."
    })
    assert c2.status_code == 200
    c2_data = c2.json()

    c3 = client.post("/api/v1/ask-dealfinder", json={
        "conversation_id": c_conv_id,
        "message": "What about black?"
    })
    assert c3.status_code == 200
    c3_data = c3.json()
    print(f"Clothing Turn 3 (Black Shirt):\n{c3_data['answer'][:120]}...")
    # Verify category is preserved
    assert "shirt" in c3_data.get("intent_update", {}).get("query", "").lower() or "shirt" in c3_data["answer"].lower() or "clothing" in c3_data.get("intent_update", {}).get("category", "").lower()

    # -------------------------------------------------------------------------
    # TEST 4: Budget Change Only
    # -------------------------------------------------------------------------
    print("\n--- TEST 4: Laptop Budget Update Only ---")
    b1 = client.post("/api/v1/ask-dealfinder", json={
        "query": "I need a laptop under ₹50,000."
    })
    assert b1.status_code == 200
    b_conv_id = b1.json()["conversation_id"]

    b2 = client.post("/api/v1/ask-dealfinder", json={
        "conversation_id": b_conv_id,
        "message": "Actually make it ₹60,000."
    })
    assert b2.status_code == 200
    b2_data = b2.json()
    print(f"Budget Turn 2:\n{b2_data['answer'][:120]}...")
    assert b2_data.get("intent_update", {}).get("budget_max") == 60000 or "60,000" in b2_data["answer"]

    # -------------------------------------------------------------------------
    # TEST 5: First Recommendation Recall
    # -------------------------------------------------------------------------
    print("\n--- TEST 5: First Recommendation Recall ---")
    f_res = client.post("/api/v1/ask-dealfinder", json={
        "conversation_id": conv_id,
        "message": "Which one did you recommend first?"
    })
    assert f_res.status_code == 200
    f_data = f_res.json()
    print(f"Recall Turn Answer:\n{f_data['answer'][:150]}...")
    assert ("first" in f_data["answer"].lower() and "recommend" in f_data["answer"].lower()) or "originally recommended" in f_data["answer"].lower()

    print("\n" + "=" * 60)
    print("ALL 5 LIVE E2E CONVERSATIONAL SCENARIOS PASSED SUCCESSFULLY!")
    print("=" * 60)

if __name__ == "__main__":
    test_live_conversations()
