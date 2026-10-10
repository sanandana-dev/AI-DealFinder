import pytest
from app.query_parser import parse_query, extract_budget_constraints


def test_query_parser_does_not_match_model_numbers_as_range():
    # Model numbers like i5-1235U, i7-12700H, WH-1000XM5 must not match as a budget range
    queries = [
        "HP Pavilion i5-1235U 16GB RAM laptop",
        "Acer Predator i7-12700H RTX 4060",
        "Sony WH-1000XM5 wireless headphones",
    ]
    for q in queries:
        b_min, b_max, _ = extract_budget_constraints(q)
        assert b_min is None, f"Query '{q}' falsely extracted b_min={b_min}"
        assert b_max is None, f"Query '{q}' falsely extracted b_max={b_max}"

        intent = parse_query(q)
        assert intent.min_price is None, f"Intent for '{q}' falsely extracted min_price={intent.min_price}"
        assert intent.max_price is None, f"Intent for '{q}' falsely extracted max_price={intent.max_price}"
        # Model tokens must remain preserved in clean_query
        lowered_clean = intent.clean_query.lower()
        if "i5-1235u" in q.lower():
            assert "i5-1235u" in lowered_clean or "1235" in lowered_clean
        if "wh-1000xm5" in q.lower():
            assert "1000" in lowered_clean or "wh" in lowered_clean


def test_query_parser_parses_lakh_and_lac():
    # under/below/range with lakh/lac (x100,000)
    q1 = "laptops under 1.5 lakh"
    i1 = parse_query(q1)
    assert i1.max_price == 150000.0

    q2 = "gaming laptop between 1 lakh and 1.5 lakh"
    i2 = parse_query(q2)
    assert i2.min_price == 100000.0
    assert i2.max_price == 150000.0

    q3 = "phone under 2 lac"
    i3 = parse_query(q3)
    assert i3.max_price == 200000.0

    q4 = "phone between 20k and 30k"
    i4 = parse_query(q4)
    assert i4.min_price == 20000.0
    assert i4.max_price == 30000.0


def test_nothing_brand_recognition():
    # "nothing phone" or "nothing ear" counts as brand Nothing
    i1 = parse_query("nothing phone 2 256gb")
    assert i1.brand == "Nothing"

    i2 = parse_query("nothing ear 2 wireless earbuds")
    assert i2.brand == "Nothing"

    # Bare "nothing" in conversational phrases should NOT extract brand "Nothing"
    i3 = parse_query("there is nothing better than iphone 15")
    assert i3.brand == "Apple" or i3.brand != "Nothing"
