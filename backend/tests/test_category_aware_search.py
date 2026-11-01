"""
Test Suite for Category-Aware Search, Natural-Language Intent Understanding,
and Strict Category Guardrails across DealFinder.

Tests:
1. Benchmark queries A through H
2. Structured intent parsing (use_case, RAM, SSD, subcategory, confidence)
3. Negative category protection (laptop bag != laptop, etc.)
4. Hard retrieval constraint & zero accessory leakage in Ask DealFinder
"""
import pytest
from app.query_parser import parse_query, extract_requirements, NormalizedCategory
from app.taxonomy import classify_product_type, is_accessory, _LAPTOP_NEGATIVE_RE


class TestBenchmarkQueries:
    """Requirement 11: Benchmark Queries A through H."""

    def test_query_a_gaming_laptop(self):
        # A. "gaming laptop under ₹60,000" -> Expected category: laptops
        intent = parse_query("gaming laptop under ₹60,000")
        assert intent.category == "laptops"
        assert intent.sub_category == "gaming_laptop"
        assert intent.product_type == "laptop"
        assert intent.max_price == 60000.0
        assert intent.category_confidence >= 0.95
        assert not intent.accessory_allowed

    def test_query_b_gaming_laptop_with_ram(self):
        # B. "gaming laptop under ₹60,000 with 16GB RAM" -> Expected category: laptops, RAM >= 16GB
        intent = parse_query("gaming laptop under ₹60,000 with 16GB RAM")
        assert intent.category == "laptops"
        assert intent.ram_min_gb is not None and intent.ram_min_gb >= 16
        assert intent.max_price == 60000.0

    def test_query_c_laptop_bag(self):
        # C. "laptop bag under ₹2,000" -> Expected category: laptop bags
        intent = parse_query("laptop bag under ₹2,000")
        assert intent.category == "laptop bags"
        assert intent.max_price == 2000.0
        assert intent.product_type == "laptop_bag"
        assert intent.accessory_allowed is True

    def test_query_d_mobile_phone(self):
        # D. "mobile phone under ₹20,000" -> Expected category: smartphones/mobile phones
        intent = parse_query("mobile phone under ₹20,000")
        assert intent.category == "smartphones/mobile phones"
        assert intent.max_price == 20000.0
        assert intent.product_type == "mobile phone"
        assert not intent.accessory_allowed

    def test_query_e_shirt_for_boys(self):
        # E. "shirt for boys under ₹500" -> Expected category: boys shirts
        intent = parse_query("shirt for boys under ₹500")
        assert intent.category == "boys shirts"
        assert intent.gender == "boys"
        assert intent.max_price == 500.0

    def test_query_f_shirt_for_boys_age(self):
        # F. "shirt for boys 9 to 10 years" -> Expected category: boys clothing/shirts, age = 9-10
        intent = parse_query("shirt for boys 9 to 10 years")
        assert intent.category == "boys clothing/shirts"
        assert intent.gender == "boys"
        assert intent.age_min == 9
        assert intent.age_max == 10

    def test_query_g_wireless_earbuds(self):
        # G. "wireless earbuds under ₹3,000" -> Expected category: earbuds
        intent = parse_query("wireless earbuds under ₹3,000")
        assert intent.category == "earbuds"
        assert intent.max_price == 3000.0

    def test_query_h_hp_laptop(self):
        # H. "HP laptop with 16GB RAM and 512GB SSD" -> Expected category: laptops, brand = HP, RAM >= 16GB, SSD >= 512GB
        intent = parse_query("HP laptop with 16GB RAM and 512GB SSD")
        assert intent.category == "laptops"
        assert intent.brand == "HP"
        assert intent.ram_min_gb is not None and intent.ram_min_gb >= 16
        assert intent.storage_min_gb is not None and intent.storage_min_gb >= 512
        assert intent.storage_type == "SSD"


class TestFullEngineeringGamingLaptopQuery:
    """Test the user's exact reported query."""

    QUERY = (
        "I need a gaming laptop for engineering and coding, under ₹60,000, "
        "with at least 16GB RAM and 512GB SSD. Show me the best deals and "
        "tell me whether I should buy now or wait."
    )

    def test_structured_intent_parsing(self):
        intent = parse_query(self.QUERY)
        assert intent.product_type == "laptop"
        assert intent.category == "laptops"
        assert intent.sub_category == "gaming_laptop"
        assert "gaming" in intent.use_case
        assert "engineering" in intent.use_case
        assert "coding" in intent.use_case
        assert intent.max_price == 60000.0
        assert intent.ram_min_gb == 16
        assert intent.storage_min_gb == 512
        assert intent.storage_type == "SSD"
        assert intent.category_confidence >= 0.95
        assert not intent.accessory_allowed

        # Scraper search query should be clean and devoid of conversational filler
        clean = intent.clean_query.lower()
        assert "show me" not in clean
        assert "tell me" not in clean
        assert "buy now or wait" not in clean

    def test_ask_dealfinder_requirements_extraction(self):
        reqs = extract_requirements(self.QUERY)
        assert reqs.product_type == "laptop"
        assert reqs.sub_category == "gaming_laptop"
        assert reqs.budget_max == 60000.0
        assert reqs.ram_min_gb == 16
        assert reqs.storage_min_gb == 512
        assert reqs.storage_type == "SSD"
        assert "gaming" in reqs.use_case
        assert "engineering" in reqs.use_case
        assert "coding" in reqs.use_case
        assert reqs.accessory_allowed is False
        assert "laptop_bag" in reqs.excluded_product_types


class TestNegativeCategoryProtection:
    """Negative category protection: accessories/bags are NEVER classified as genuine devices."""

    @pytest.mark.parametrize("title,expected_type", [
        ("Walrus 8 Ltrs Grey Laptop Bags", "laptop_bag"),
        ("New Travel Laptop Backpack 35L 519", "laptop_bag"),
        ("Dyazo Water Resistant Laptop Sleeve Laptop Case", "laptop_bag"),
        ("Stealodeal Rotating Laptop Stand With Cooling Fans", "laptop_stand"),
        ("Ukdi Mukdi Printed Foldable Laptop Table", "laptop_stand"),
        ("Portronics Laptop Cooling Pad With Dual Fans", "laptop_cooler"),
        ("Arctic Fox Grey Usb Wi Desktop Keyboard", "peripheral"),
        ("Arctic Fox 3600 Dpi Usb Gaming Wi Mouse", "peripheral"),
        ("Peacockride Jallikattu Laptop Decal Sticker", "laptop_accessory"),
        ("Apple 65W Fast USB-C Laptop Charger Adapter", "charger"),
    ])
    def test_accessories_are_not_laptops(self, title, expected_type):
        pt = classify_product_type(title)
        assert pt != "laptop", f"'{title}' was mistakenly classified as 'laptop'!"
        assert is_accessory(pt) is True
        assert _LAPTOP_NEGATIVE_RE.search(title) is not None

    @pytest.mark.parametrize("title", [
        "HP Victus Gaming Laptop 15.6 FHD AMD Ryzen 5 5600H",
        "Acer Aspire 7 Intel Core i5 12th Gen Gaming Laptop",
        "Lenovo LOQ Intel Core i5 13th Gen Gaming Laptop",
        "ASUS TUF Gaming A15 AMD Ryzen 7 Gaming Laptop",
        "Apple MacBook Air M2 13-inch",
    ])
    def test_genuine_laptops_classified_as_laptops(self, title):
        pt = classify_product_type(title, price=55000.0)
        assert pt == "laptop"
        assert is_accessory(pt) is False
        assert _LAPTOP_NEGATIVE_RE.search(title) is None
