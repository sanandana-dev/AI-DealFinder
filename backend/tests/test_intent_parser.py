import pytest
from app.search.intent_parser import (
    ParsedShoppingIntent,
    parse_shopping_query,
    parse_shopping_query_rule_based,
)


@pytest.mark.asyncio
async def test_gaming_laptop_under_60000():
    """Verify 'Gaming laptop under 60000' yields clean_query and budget_max."""
    intent = await parse_shopping_query("Gaming laptop under 60000")
    assert intent.clean_query.lower() == "gaming laptop"
    assert intent.budget_max == 60000.0
    assert intent.budget_min is None
    assert intent.category == "Laptops & PCs"
    assert intent.primary_use_case == "gaming"


@pytest.mark.asyncio
async def test_samsung_5g_phone_under_20k():
    """Verify 'Samsung 5G phone under 20k' parses 'k' multiplier and 5G spec."""
    intent = await parse_shopping_query("Samsung 5G phone under 20k")
    assert intent.clean_query.lower() == "samsung 5g phone"
    assert intent.budget_max == 20000.0
    assert intent.budget_min is None
    assert intent.category == "Mobiles"
    assert intent.key_specs.get("network") == "5G"


@pytest.mark.asyncio
async def test_exact_keywords_sony_wh1000xm5():
    """Verify exact model names pass through with clean_query intact and no false budgets."""
    intent = await parse_shopping_query("Sony WH-1000XM5")
    assert intent.clean_query == "Sony WH-1000XM5"
    assert intent.budget_max is None
    assert intent.budget_min is None
    assert intent.category == "Audio"


@pytest.mark.asyncio
async def test_budget_range_between_40k_and_60k():
    """Verify range budget expressions like 'between 40k and 60k'."""
    intent = await parse_shopping_query("RTX 4060 laptop between 40k and 60k")
    assert intent.clean_query.lower() == "rtx 4060 laptop"
    assert intent.budget_min == 40000.0
    assert intent.budget_max == 60000.0
    assert intent.category == "Laptops & PCs"
    assert intent.key_specs.get("gpu") == "RTX 4060"


@pytest.mark.asyncio
async def test_budget_above_min():
    """Verify min budget extraction (e.g. 'above 25000')."""
    intent = await parse_shopping_query("Macbook Air M2 above 70000")
    assert intent.clean_query.lower() == "macbook air m2"
    assert intent.budget_min == 70000.0
    assert intent.budget_max is None
    assert intent.category == "Laptops & PCs"
    assert intent.key_specs.get("cpu") == "M2"


@pytest.mark.asyncio
async def test_key_specs_extraction():
    """Verify extraction of RAM, Storage, and GPU specs."""
    intent = parse_shopping_query_rule_based("Lenovo LOQ RTX 4050 16GB RAM 512GB SSD under 75k")
    assert intent.budget_max == 75000.0
    assert intent.key_specs.get("gpu") == "RTX 4050"
    assert intent.key_specs.get("ram") == "16GB"
    assert intent.key_specs.get("storage") == "512GB"


@pytest.mark.asyncio
async def test_use_cases_extraction():
    """Verify use cases like coding, battery life, student."""
    c1 = parse_shopping_query_rule_based("best laptop for coding under 50k")
    assert c1.primary_use_case == "coding"

    c2 = parse_shopping_query_rule_based("lightweight laptop for student under 40000")
    assert c2.primary_use_case in ("student", "travel")


@pytest.mark.asyncio
async def test_age_range_not_misidentified_as_budget():
    """Verify 'Shirt for boys 9 to 10 years' does NOT extract budget_min=9, budget_max=10."""
    intent = await parse_shopping_query("Shirt for boys 9 to 10 years")
    assert intent.budget_min is None
    assert intent.budget_max is None
    assert "9 to 10 years" in intent.clean_query.lower()
