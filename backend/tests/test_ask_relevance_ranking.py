"""
Comprehensive test suite for Ask DealFinder Product Type Detection,
Hard Eligibility Filtering, and Dynamic Multi-Factor Relevance Ranking.

Specifically validates:
- Test A: "I want a mobile with best camera under 25000" (smartphones only, accessories excluded)
- Test B: "Best gaming phone under 30000" (gaming phone relevance)
- Test C: "Best battery phone under 20000" (battery-focused ranking)
- Test D: "Best phone under 15000" (smartphones only, no accessories)
- Test E: "iPhone case under 2000" (cases allowed)
- Test F: "OnePlus Nord CE 4 Lite camera protector" (protectors allowed)
- Exact ₹195 bug regression test: "I want to buy one mobile with best camera clarity my budget is 25000 rs"
"""
import pytest
from app.services.ask_dealfinder.classifier import classify_product_type
from app.services.ask_dealfinder.extractor import extract_requirements
from app.services.ask_dealfinder.models import NormalizedProduct, ShoppingRequirements
from app.services.ask_dealfinder.ranker import (
    filter_and_rank_products,
    is_product_eligible,
    score_product_multidimensional,
)


def _make_prod(
    name: str,
    price: float,
    store: str = "Flipkart",
    discount: float = 20.0,
    deal_score: float = 80.0,
    specs: dict = None,
) -> NormalizedProduct:
    p_type, is_acc = classify_product_type(name, price=price, specs=specs)
    return NormalizedProduct(
        name=name,
        price=price,
        store=store,
        url=f"https://{store.lower()}.example.com/p/{abs(hash(name)) % 100000}",
        source=store,
        discount_percent=discount,
        deal_score=deal_score,
        specifications=specs or {},
        product_type=p_type,
        is_accessory=is_acc,
    )


# ---------------------------------------------------------------------------
# Test A: "I want a mobile with best camera under 25000"
# ---------------------------------------------------------------------------
def test_case_a_mobile_camera_under_25000():
    req = extract_requirements("I want a mobile with best camera under 25000")
    assert req.product_type == "smartphone"
    assert req.budget_max == 25000.0
    assert req.primary_requirement == "camera"
    assert req.accessory_allowed is False
    assert "camera_lens_protector" in req.excluded_product_types

    candidates = [
        _make_prod("OnePlus First Mart Back Camera Lens Ring Guard Protector...", 195.0, discount=80.0),
        _make_prod("Spigen Tough Armor Back Cover for OnePlus Nord", 999.0, discount=50.0),
        _make_prod("Tempered Glass Screen Protector for OnePlus 12", 299.0, discount=70.0),
        _make_prod("65W Fast Wall Charger Adapter", 1499.0, discount=30.0),
        _make_prod("Type C Fast Charging Cable 1m", 199.0, discount=60.0),
        _make_prod("Redmi Note 13 Pro 5G (200MP OIS Camera, 8GB RAM, 128GB)", 23999.0, specs={"camera": "200MP OIS", "ram": "8GB"}),
        _make_prod("Motorola Edge 50 Fusion (50MP Sony Sensor, 8GB RAM, 128GB)", 22999.0, specs={"camera": "50MP Sony", "ram": "8GB"}),
        _make_prod("Samsung Galaxy M34 5G (50MP Camera, 6GB RAM, 128GB)", 16999.0, specs={"camera": "50MP", "ram": "6GB"}),
    ]

    primary, alts = filter_and_rank_products(candidates, req)

    # 1. No accessories in primary or alternatives
    all_returned = primary + alts
    for p in all_returned:
        assert p.is_accessory is False, f"Accessory leaked into recommendations: {p.name}"
        assert p.price >= 2000.0

    # 2. Camera-focused smartphone ranks at top
    assert len(primary) > 0
    top = primary[0]
    assert "Lens Guard" not in top.name
    assert "Cover" not in top.name
    assert top.name in ("Redmi Note 13 Pro 5G (200MP OIS Camera, 8GB RAM, 128GB)", "Motorola Edge 50 Fusion (50MP Sony Sensor, 8GB RAM, 128GB)")
    assert top.requirement_match_score is not None
    assert top.deal_quality_score is not None
    assert top.why_selected is not None


# ---------------------------------------------------------------------------
# Test B: "Best gaming phone under 30000"
# ---------------------------------------------------------------------------
def test_case_b_gaming_phone_under_30000():
    req = extract_requirements("Best gaming phone under 30000")
    assert req.product_type == "smartphone"
    assert req.budget_max == 30000.0
    assert req.primary_requirement == "gaming"
    assert req.accessory_allowed is False

    candidates = [
        _make_prod("iQOO Neo 7 5G (Snapdragon 8+ Gen 1, 120Hz AMOLED, 8GB RAM)", 28999.0, specs={"ram": "8GB", "display": "120Hz AMOLED"}),
        _make_prod("Basic Budget Phone A (Entry level chip, 60Hz)", 14999.0, specs={"ram": "4GB"}),
        _make_prod("Mobile Game Controller Trigger Grip", 499.0),
    ]

    primary, _ = filter_and_rank_products(candidates, req)
    assert len(primary) > 0
    assert primary[0].name.startswith("iQOO Neo 7")
    assert primary[0].requirement_match_score > primary[1].requirement_match_score
    assert not any("Grip" in p.name for p in primary)


# ---------------------------------------------------------------------------
# Test C: "Best battery phone under 20000"
# ---------------------------------------------------------------------------
def test_case_c_battery_phone_under_20000():
    req = extract_requirements("Best battery phone under 20000")
    assert req.product_type == "smartphone"
    assert req.budget_max == 20000.0
    assert req.primary_requirement == "battery"

    candidates = [
        _make_prod("Samsung Galaxy F54 5G (6000 mAh Battery, 8GB RAM)", 18999.0, specs={"battery": "6000 mAh", "ram": "8GB"}),
        _make_prod("Slim Phone B (4000 mAh Battery, 6GB RAM)", 17999.0, specs={"battery": "4000 mAh", "ram": "6GB"}),
        _make_prod("10000mAh Power Bank External Battery", 999.0),
    ]

    primary, _ = filter_and_rank_products(candidates, req)
    assert len(primary) > 0
    assert "Galaxy F54" in primary[0].name
    assert not any("Power Bank" in p.name for p in primary)


# ---------------------------------------------------------------------------
# Test D: "Best phone under 15000"
# ---------------------------------------------------------------------------
def test_case_d_best_phone_under_15000():
    req = extract_requirements("Best phone under 15000")
    assert req.product_type == "smartphone"
    assert req.budget_max == 15000.0
    assert req.accessory_allowed is False

    candidates = [
        _make_prod("Moto G34 5G (8GB RAM, 128GB Storage)", 11999.0, specs={"ram": "8GB", "storage": "128GB"}),
        _make_prod("Transparent Silicon Back Case for Moto G34", 199.0),
        _make_prod("Tempered Glass Screen Guard for Moto G34", 149.0),
    ]

    primary, _ = filter_and_rank_products(candidates, req)
    assert len(primary) == 1
    assert primary[0].name.startswith("Moto G34")
    assert primary[0].price == 11999.0


# ---------------------------------------------------------------------------
# Test E: "iPhone case under 2000"
# ---------------------------------------------------------------------------
def test_case_e_iphone_case_under_2000():
    req = extract_requirements("iPhone case under 2000")
    assert req.product_type == "mobile_case"
    assert req.accessory_allowed is True
    assert req.budget_max == 2000.0

    candidates = [
        _make_prod("Spigen Ultra Hybrid Back Case Cover for iPhone 15", 1499.0),
        _make_prod("Ringke Fusion Clear Protective Case for iPhone 15", 1199.0),
        _make_prod("Apple iPhone 15 (128GB) - Black", 69900.0),
    ]

    primary, _ = filter_and_rank_products(candidates, req)
    assert len(primary) > 0
    # Cases MUST be recommended
    for p in primary:
        assert "Case" in p.name or "Cover" in p.name
    # Entire expensive phone should NOT be recommended for a 2k case search
    assert not any(p.price > 10000 for p in primary)


# ---------------------------------------------------------------------------
# Test F: "OnePlus Nord CE 4 Lite camera protector"
# ---------------------------------------------------------------------------
def test_case_f_oneplus_nord_ce_4_lite_camera_protector():
    req = extract_requirements("OnePlus Nord CE 4 Lite camera protector")
    assert req.product_type == "camera_lens_protector"
    assert req.accessory_allowed is True

    candidates = [
        _make_prod("OnePlus First Mart Back Camera Lens Ring Guard Protector...", 195.0),
        _make_prod("OnePlus Nord CE 4 Lite 5G 128GB Smartphone", 19999.0),
    ]

    primary, _ = filter_and_rank_products(candidates, req)
    assert len(primary) > 0
    # Here, camera lens protector IS explicitly allowed because the user asked for it
    assert "Lens Ring Guard Protector" in primary[0].name


# ---------------------------------------------------------------------------
# Test: Exact ₹195 Bug Regression
# ---------------------------------------------------------------------------
def test_exact_195_rupee_lens_guard_bug():
    query = "I want to buy one mobile with best camera clarity my budget is 25000 rs"
    req = extract_requirements(query)

    assert req.product_type == "smartphone"
    assert req.budget_max == 25000.0
    assert req.primary_requirement == "camera"
    assert req.accessory_allowed is False

    # Simulate raw scraper dump that previously caused the bug
    scraped_items = [
        _make_prod("OnePlus First Mart Back Camera Lens Ring Guard Protector...", 195.0, discount=80.0, deal_score=95.0),
        _make_prod("Spigen Tough Back Case for OnePlus", 499.0, discount=50.0, deal_score=90.0),
        _make_prod("OnePlus Nord CE 4 Lite 5G (8GB RAM, 128GB)", 19999.0, discount=15.0, deal_score=78.0, specs={"camera": "50MP Sony Sensor", "ram": "8GB"}),
        _make_prod("Realme 12 Pro 5G (Telephoto Camera, 8GB RAM)", 23999.0, discount=18.0, deal_score=82.0, specs={"camera": "50MP Sony IMX882 OIS + 32MP Telephoto", "ram": "8GB"}),
    ]

    primary, alts = filter_and_rank_products(scraped_items, req)

    # 1. The ₹195 lens protector must NEVER be the top recommendation
    assert primary[0].price > 2000.0
    assert primary[0].name != "OnePlus First Mart Back Camera Lens Ring Guard Protector..."
    assert "Lens Ring Guard" not in primary[0].name

    # 2. It must recommend a genuine smartphone with high camera relevance
    assert primary[0].name in (
        "Realme 12 Pro 5G (Telephoto Camera, 8GB RAM)",
        "OnePlus Nord CE 4 Lite 5G (8GB RAM, 128GB)",
    )

    # 3. Verify why_selected is meaningful
    assert primary[0].why_selected is not None
    assert "smartphone" in primary[0].why_selected.lower() or "device" in primary[0].why_selected.lower()

    # 4. If top recommendation is more expensive than any other candidate, why_not_cheapest is populated
    cheapest_price = min(p.price for p in primary)
    if primary[0].price > cheapest_price:
        assert primary[0].why_not_cheapest is not None
        assert "cheaper" in primary[0].why_not_cheapest.lower()


# ---------------------------------------------------------------------------
# Test: Why Not The Cheapest explanation when higher-tier item beats cheaper
# ---------------------------------------------------------------------------
def test_why_not_the_cheapest_callout():
    req = extract_requirements("I want a mobile with best camera under 25000")
    cheaper_basic = _make_prod("Budget Phone C (13MP Camera, 4GB RAM)", 15999.0, specs={"camera": "13MP", "ram": "4GB"})
    superior_camera = _make_prod("Camera Flagship Pro (200MP OIS Sony Sensor, 8GB RAM)", 23999.0, specs={"camera": "200MP OIS", "ram": "8GB"})

    primary, _ = filter_and_rank_products([cheaper_basic, superior_camera], req)
    assert primary[0].name.startswith("Camera Flagship Pro")
    assert primary[0].why_not_cheapest is not None
    assert "cheaper" in primary[0].why_not_cheapest.lower()
    assert "15,999" in primary[0].why_not_cheapest



# ---------------------------------------------------------------------------
# Test: Multi-factor scoring distinguishes requirement match vs deal quality
# ---------------------------------------------------------------------------
def test_requirement_match_vs_deal_quality_separation():
    req = extract_requirements("Best camera phone under 25000")

    # Product A: High deal score/discount, but mediocre camera
    prod_a = _make_prod("Standard Phone Basic (13MP Camera)", 18000.0, discount=50.0, deal_score=95.0)

    # Product B: Moderate discount, but extraordinary 200MP OIS camera
    prod_b = _make_prod("Camera King Phone (200MP OIS Sony Sensor)", 23000.0, discount=15.0, deal_score=70.0)

    req_a, deal_a, _, _, final_a = score_product_multidimensional(prod_a, req)
    req_b, deal_b, _, _, final_b = score_product_multidimensional(prod_b, req)

    # Product A has higher deal quality
    assert deal_a > deal_b

    # Product B has substantially higher requirement match
    assert req_b > req_a

    # Because user prioritized camera (60% weight on requirement match), Product B wins final score!
    assert final_b > final_a
