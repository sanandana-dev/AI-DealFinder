import pytest
from fastapi.testclient import TestClient

from app.main import app
from app.comparison import (
    detect_comparison_category,
    build_whats_different_bullets,
    build_at_a_glance_summary,
    build_spec_matrix,
    format_faceoff_comparison,
)
from app import db as db_module

client = TestClient(app)


def test_detect_comparison_category():
    # Mobiles
    mob_prods = [
        {"title": "Apple iPhone 15 128GB Blue", "category": "mobiles"},
        {"title": "Samsung Galaxy S23 5G 128GB", "category": "mobiles"},
    ]
    assert detect_comparison_category(mob_prods) == "mobiles"

    # Laptops
    laptop_prods = [
        {"title": "Lenovo IdeaPad Slim 3 16GB RAM 512GB SSD", "category": "laptops"},
        {"title": "ASUS Vivobook 15 8GB RAM 512GB SSD", "category": "laptops"},
    ]
    assert detect_comparison_category(laptop_prods) == "laptops"

    # Fashion
    fashion_prods = [
        {"title": "Men Slim Fit Cotton Casual Shirt", "category": "fashion"},
        {"title": "Men Regular Fit Striped Shirt", "category": "fashion"},
    ]
    assert detect_comparison_category(fashion_prods) == "fashion"


def test_whats_different_bullets_factual():
    products = [
        {
            "variant_key": "v1",
            "title": "Smartphone Pro",
            "price": 28999.0,
            "deal_score": 91,
            "recommendation": "BUY",
            "rating": 4.5,
            "review_count": 3400,
            "specs": {"ram": "8GB", "storage": "128GB", "battery": "6000mAh"},
        },
        {
            "variant_key": "v2",
            "title": "Smartphone Max",
            "price": 31499.0,
            "deal_score": 82,
            "recommendation": "WAIT",
            "rating": 4.2,
            "review_count": 890,
            "specs": {"ram": "12GB", "storage": "256GB", "battery": "5000mAh"},
        },
    ]

    bullets = build_whats_different_bullets(products)
    assert len(bullets) >= 3

    # Must contain price diff
    assert any("cheaper" in b or "lowest price" in b for b in bullets)
    # Must contain Deal Score lead
    assert any("Deal Score" in b and "Smartphone Pro" in b for b in bullets)
    # Must contain RAM or Storage diff
    assert any("RAM" in b for b in bullets)


def test_at_a_glance_summary():
    products = [
        {
            "variant_key": "p1",
            "title": "Phone A",
            "price": 29999.0,
            "deal_score": 87,
            "rating": 4.4,
            "review_count": 2100,
            "specs": {"ram": "8GB", "storage": "128GB", "battery": "5000mAh"},
        },
        {
            "variant_key": "p2",
            "title": "Phone B",
            "price": 31499.0,
            "deal_score": 82,
            "rating": 4.2,
            "review_count": 890,
            "specs": {"ram": "12GB", "storage": "256GB", "battery": "5000mAh"},
        },
        {
            "variant_key": "p3",
            "title": "Phone C",
            "price": 28999.0,
            "deal_score": 91,
            "rating": 4.5,
            "review_count": 3400,
            "specs": {"ram": "8GB", "storage": "128GB", "battery": "6000mAh"},
        },
    ]

    glance = build_at_a_glance_summary(products)
    assert glance["lowest_price"]["variant_key"] == "p3"
    assert glance["lowest_price"]["price"] == 28999.0
    assert glance["lowest_price"]["savings_vs_max"] == 2500.0

    assert glance["highest_rating"]["variant_key"] == "p3"
    assert glance["highest_rating"]["rating"] == 4.5

    assert glance["best_deal_score"]["variant_key"] == "p3"
    assert glance["best_deal_score"]["deal_score"] == 91

    leaders = {s["spec"]: s for s in glance["spec_leaders"]}
    assert leaders["RAM"]["variant_key"] == "p2"
    assert leaders["RAM"]["value"] == "12GB"
    assert leaders["Storage"]["variant_key"] == "p2"
    assert leaders["Storage"]["value"] == "256GB"
    assert leaders["Battery"]["variant_key"] == "p3"
    assert leaders["Battery"]["value"] == "6000mAh"


def test_spec_matrix_no_fabrication_and_highlight():
    products = [
        {
            "variant_key": "k1",
            "title": "Budget Phone A",
            "price": 15000.0,
            "deal_score": 75,
            "specs": {"ram": "6GB", "storage": "128GB"},
        },
        {
            "variant_key": "k2",
            "title": "Budget Phone B",
            "price": 16500.0,
            "deal_score": 80,
            "specs": {"ram": "8GB", "storage": None},  # Missing storage
        },
    ]

    matrix = build_spec_matrix(products, "mobiles")
    rows_by_key = {r["key"]: r for r in matrix}

    # Price row
    assert rows_by_key["price"]["is_different"] is True
    assert rows_by_key["price"]["highlight_best_key"] == "k1"

    # RAM row: 8GB > 6GB
    assert rows_by_key["ram"]["is_different"] is True
    assert rows_by_key["ram"]["highlight_best_key"] == "k2"

    # Storage row: Missing value must display as "Not available", never null or None
    assert rows_by_key["storage"]["values"]["k2"] == "Not available"
    assert rows_by_key["storage"]["values"]["k1"] == "128GB"


def test_api_compare_deduplication_and_rich_response():
    # Setup test products in DB
    p1 = db_module.upsert_product(
        "comp_test_1",
        "Samsung Galaxy M34 5G 128GB",
        brand="Samsung",
        category="mobiles",
        specs_dict={"ram": "6GB", "storage": "128GB", "battery": "6000mAh"},
    )
    p2 = db_module.upsert_product(
        "comp_test_2",
        "Redmi Note 13 5G 256GB",
        brand="Xiaomi",
        category="mobiles",
        specs_dict={"ram": "8GB", "storage": "256GB", "battery": "5000mAh"},
    )
    db_module.upsert_offer(p1, "amazon_in", "Amazon", "https://amazon.in/dp/m34", current_price=16999.0, mrp=24999.0)
    db_module.upsert_offer(p2, "flipkart", "Flipkart", "https://flipkart.com/p/rn13", current_price=17999.0, mrp=20999.0)

    # Login as pro user to authorize comparison
    pro_token = client.post("/api/v1/auth/login", json={"email": "pro@gmail.com"}).json()["token"]
    headers = {"Authorization": f"Bearer {pro_token}"}

    # 1. Duplicate keys in request should be deduplicated
    # Sending ["comp_test_1", "comp_test_1"] should result in 400 (< 2 distinct items)
    r_dup = client.post("/api/v1/compare", json={"variant_keys": ["comp_test_1", "comp_test_1"]}, headers=headers)
    assert r_dup.status_code == 400

    # 2. Sending 2 distinct items
    r = client.post("/api/v1/compare", json={"variant_keys": ["comp_test_1", "comp_test_2"]}, headers=headers)
    assert r.status_code == 200
    data = r.json()

    assert data["total_compared"] == 2
    assert len(data["products"]) == 2
    assert "at_a_glance" in data
    assert "differences" in data
    assert "spec_rows" in data
    assert "items" in data  # Backwards compatibility

    # Check store offer data populated
    prod1 = data["products"][0]
    assert prod1["price"] == 16999.0
    assert prod1["mrp"] == 24999.0
    assert len(prod1["all_offers"]) >= 1
    assert prod1["all_offers"][0]["store_name"] == "Amazon"


def test_api_compare_client_payload_fallback():
    # Tests that when products are not in memory or DB, client payload provides full comparison
    client_products = [
        {
            "variant_key": "custom_prod_1",
            "title": "OnePlus 12 5G 16GB 512GB 5400mAh 100W",
            "price": 64999.0,
            "mrp": 69999.0,
            "store": "Amazon",
            "deal_score": 92,
            "recommendation": "BUY",
            "rating": 4.6,
            "review_count": 5200,
        },
        {
            "variant_key": "custom_prod_2",
            "title": "iQOO 12 5G 12GB 256GB 5000mAh 120W",
            "price": 52999.0,
            "mrp": 59999.0,
            "store": "Flipkart",
            "deal_score": 88,
            "recommendation": "BUY",
            "rating": 4.5,
            "review_count": 3100,
        }
    ]

    pro_token = client.post("/api/v1/auth/login", json={"email": "pro@gmail.com"}).json()["token"]
    headers = {"Authorization": f"Bearer {pro_token}"}

    r = client.post("/api/v1/compare", json={
        "variant_keys": ["custom_prod_1", "custom_prod_2"],
        "products": client_products,
    }, headers=headers)
    assert r.status_code == 200
    data = r.json()
    assert data["total_compared"] == 2
    assert len(data["products"]) == 2
    assert "at_a_glance" in data
    assert len(data["at_a_glance"]["price_list"]) == 2

    # Check that deterministic title extraction populated RAM and Storage
    p1 = data["products"][0]
    assert p1["specs"]["ram"] == "16GB"
    assert p1["specs"]["storage"] == "512GB"
    assert p1["specs"]["battery"] == "5400mAh"
    assert p1["specs"]["charging"] == "100W"

    # Check differences bullets include price and spec differences
    assert any("OnePlus" in b or "iQOO" in b or "cheaper" in b for b in data["differences"])

