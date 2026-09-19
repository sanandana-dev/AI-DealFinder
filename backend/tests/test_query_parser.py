from app.query_parser import parse_query


def test_budget_under_extraction_with_k_shorthand():
    intent = parse_query("Gaming laptop RTX 4050 under 60k")
    assert intent.max_price == 60000
    assert intent.required_specs.get("gpu") == "RTX 4050"


def test_budget_under_extraction_with_full_number():
    intent = parse_query("Best headphones under Rs 5000")
    assert intent.max_price == 5000
    assert intent.category == "headphones"


def test_brand_and_storage_extraction():
    intent = parse_query("iPhone 16 128GB cheapest price")
    assert intent.brand == "Apple"
    assert intent.required_specs.get("storage") == "128GB"


def test_ram_and_gpu_combo():
    intent = parse_query("16GB RAM laptop with RTX graphics under 70000")
    assert intent.required_specs.get("ram") == "16GB"
    assert intent.max_price == 70000
    assert intent.category == "laptop"


def test_screen_size_extraction():
    intent = parse_query("Samsung 55 inch 4K TV")
    assert intent.brand == "Samsung"
    assert intent.category == "television"
