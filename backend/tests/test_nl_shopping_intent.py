import sys
import pytest
from app.query_parser import parse_query

try:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
except Exception:
    pass


TEST_QUERIES = [
    # 1. Shirts for boys under 500rs
    {
        "query": "Shirts for boys under 500rs",
        "expected_category": "fashion",
        "expected_product_type": "shirt",
        "expected_gender": "boys",
        "expected_budget_max": 500.0,
        "expected_budget_min": None,
        "expected_age_min": None,
        "expected_age_max": None,
    },
    # 2. shirts for boys under ₹500
    {
        "query": "shirts for boys under ₹500",
        "expected_category": "fashion",
        "expected_product_type": "shirt",
        "expected_gender": "boys",
        "expected_budget_max": 500.0,
        "expected_budget_min": None,
    },
    # 3. boys shirts below 500
    {
        "query": "boys shirts below 500",
        "expected_category": "fashion",
        "expected_product_type": "shirt",
        "expected_gender": "boys",
        "expected_budget_max": 500.0,
        "expected_budget_min": None,
    },
    # 4. shirt for boys 9 to 10 years
    {
        "query": "shirt for boys 9 to 10 years",
        "expected_category": "fashion",
        "expected_product_type": "shirt",
        "expected_gender": "boys",
        "expected_age_min": 9,
        "expected_age_max": 10,
        "expected_budget_max": None,
    },
    # 5. boys shirt 9-10 years
    {
        "query": "boys shirt 9-10 years",
        "expected_category": "fashion",
        "expected_product_type": "shirt",
        "expected_gender": "boys",
        "expected_age_min": 9,
        "expected_age_max": 10,
    },
    # 6. shirts for boys aged 9
    {
        "query": "shirts for boys aged 9",
        "expected_category": "fashion",
        "expected_product_type": "shirt",
        "expected_gender": "boys",
        "expected_age_min": 9,
        "expected_age_max": 9,
    },
    # 7. girls dress for 8 to 10 years
    {
        "query": "girls dress for 8 to 10 years",
        "expected_category": "fashion",
        "expected_product_type": "dress",
        "expected_gender": "girls",
        "expected_age_min": 8,
        "expected_age_max": 10,
    },
    # 8. mobile phones under 35000rs
    {
        "query": "mobile phones under 35000rs",
        "expected_category": "mobiles",
        "expected_product_type": "mobile phone",
        "expected_gender": None,
        "expected_budget_max": 35000.0,
    },
    # 9. smartphones below ₹35000
    {
        "query": "smartphones below ₹35000",
        "expected_category": "mobiles",
        "expected_product_type": "mobile phone",
        "expected_budget_max": 35000.0,
    },
    # 10. iphone under 50000
    {
        "query": "iphone under 50000",
        "expected_category": "mobiles",
        "expected_product_type": "iphone",
        "expected_brand": "Apple",
        "expected_budget_max": 50000.0,
    },
    # 11. gaming laptops under 70000
    {
        "query": "gaming laptops under 70000",
        "expected_category": "laptops",
        "expected_product_type": "gaming laptop",
        "expected_budget_max": 70000.0,
    },
    # 12. laptops between 40000 and 60000
    {
        "query": "laptops between 40000 and 60000",
        "expected_category": "laptops",
        "expected_product_type": "laptop",
        "expected_budget_min": 40000.0,
        "expected_budget_max": 60000.0,
    },
    # 13. men's shoes under 3000
    {
        "query": "men's shoes under 3000",
        "expected_category": "fashion",
        "expected_product_type": "shoes",
        "expected_gender": "men",
        "expected_budget_max": 3000.0,
    },
    # 14. women's dresses below 1500
    {
        "query": "women's dresses below 1500",
        "expected_category": "fashion",
        "expected_product_type": "dress",
        "expected_gender": "women",
        "expected_budget_max": 1500.0,
    },
    # 15. black nike shoes for men under 5000
    {
        "query": "black nike shoes for men under 5000",
        "expected_category": "fashion",
        "expected_product_type": "shoes",
        "expected_brand": "Nike",
        "expected_color": "black",
        "expected_gender": "men",
        "expected_budget_max": 5000.0,
    },
    # 16. samsung 5g phone under 30000
    {
        "query": "samsung 5g phone under 30000",
        "expected_category": "mobiles",
        "expected_product_type": "mobile phone",
        "expected_brand": "Samsung",
        "expected_network": "5G",
        "expected_budget_max": 30000.0,
    },
    # 17. cotton shirts for boys under 700
    {
        "query": "cotton shirts for boys under 700",
        "expected_category": "fashion",
        "expected_product_type": "shirt",
        "expected_gender": "boys",
        "expected_material": "cotton",
        "expected_budget_max": 700.0,
    },
    # 18. kids shoes for 8 year old
    {
        "query": "kids shoes for 8 year old",
        "expected_category": "fashion",
        "expected_product_type": "shoes",
        "expected_gender": "kids",
        "expected_age_min": 8,
        "expected_age_max": 8,
    },
    # 19. wireless earbuds under ₹2000
    {
        "query": "wireless earbuds under ₹2000",
        "expected_category": "audio",
        "expected_product_type": "wireless earbuds",
        "expected_budget_max": 2000.0,
    },
    # 20. best laptop for coding under 60000
    {
        "query": "best laptop for coding under 60000",
        "expected_category": "laptops",
        "expected_product_type": "laptop",
        "expected_budget_max": 60000.0,
    },
]


@pytest.mark.parametrize("item", TEST_QUERIES, ids=lambda item: item["query"])
def test_nl_shopping_query(item):
    query = item["query"]
    intent = parse_query(query)

    # Phase 16 Structured Report Printout
    print(f"\n========================================")
    print(f"RAW QUERY: {intent.raw_query}")
    print(f"NORMALIZED QUERY: {intent.normalized_query}")
    print(f"CATEGORY: {intent.category}")
    print(f"SUBCATEGORY: {intent.subcategory}")
    print(f"PRODUCT TYPE: {intent.product_type}")
    print(f"BRAND: {intent.brand}")
    print(f"GENDER: {intent.gender}")
    print(f"AGE MIN: {intent.age_min}")
    print(f"AGE MAX: {intent.age_max}")
    print(f"PRICE MIN: {intent.budget_min}")
    print(f"PRICE MAX: {intent.budget_max}")
    print(f"CURRENCY: {intent.currency}")
    print(f"COLOR: {intent.color}")
    print(f"MATERIAL: {intent.material}")
    print(f"KEYWORDS: {intent.keywords}")
    print(f"GENERATED SEARCH QUERY: {intent.clean_query}")
    print(f"STORE QUERIES: {intent.generated_store_queries}")
    print(f"FILTERS / CONSTRAINTS: {intent.constraints}")
    print(f"========================================\n")

    if "expected_category" in item:
        assert intent.category == item["expected_category"], f"Category mismatch for '{query}'"
    if "expected_product_type" in item:
        assert intent.product_type == item["expected_product_type"], f"Product type mismatch for '{query}'"
    if "expected_gender" in item:
        assert intent.gender == item["expected_gender"], f"Gender mismatch for '{query}'"
    if "expected_budget_max" in item:
        assert intent.budget_max == item["expected_budget_max"], f"Budget max mismatch for '{query}'"
    if "expected_budget_min" in item:
        assert intent.budget_min == item["expected_budget_min"], f"Budget min mismatch for '{query}'"
    if "expected_age_min" in item:
        assert intent.age_min == item["expected_age_min"], f"Age min mismatch for '{query}'"
    if "expected_age_max" in item:
        assert intent.age_max == item["expected_age_max"], f"Age max mismatch for '{query}'"
    if "expected_brand" in item:
        assert intent.brand == item["expected_brand"], f"Brand mismatch for '{query}'"
    if "expected_color" in item:
        assert intent.color == item["expected_color"], f"Color mismatch for '{query}'"
    if "expected_material" in item:
        assert intent.material == item["expected_material"], f"Material mismatch for '{query}'"
    if "expected_network" in item:
        assert intent.network == item["expected_network"], f"Network mismatch for '{query}'"


def test_backward_compatibility_simple_queries():
    simple_queries = [
        ("Laptops", "laptops", "laptop"),
        ("iPhones", "mobiles", "iphone"),
        ("Samsung phones", "mobiles", "mobile phone"),
        ("shirts", "fashion", "shirt"),
        ("headphones", "audio", "headphones"),
        ("gaming laptops", "laptops", "gaming laptop"),
    ]
    for q, exp_cat, exp_pt in simple_queries:
        intent = parse_query(q)
        assert intent.category == exp_cat, f"Simple query '{q}' category mismatch: {intent.category} != {exp_cat}"
        assert intent.product_type == exp_pt, f"Simple query '{q}' product type mismatch: {intent.product_type} != {exp_pt}"
        assert intent.budget_max is None
        assert intent.clean_query
        assert len(intent.generated_store_queries) > 0
