import os
from pathlib import Path

import pytest

from app.adapters.scrapers.amazon_in import parse_amazon_search_html
from app.adapters.scrapers.base_scraper import looks_blocked
from app.adapters.scrapers.flipkart import parse_flipkart_search_html
from app.adapters.scrapers.price_utils import parse_discount_pct, parse_price

FIXTURES = Path(__file__).parent / "fixtures"


# ---------- price_utils ----------

def test_parse_price_handles_common_formats():
    assert parse_price("₹59,999.00") == 59999.0
    assert parse_price("Rs. 59,999") == 59999.0
    assert parse_price("INR 59999") == 59999.0
    assert parse_price("59,999") == 59999.0


def test_parse_price_returns_none_for_unavailable():
    assert parse_price("Currently unavailable") is None
    assert parse_price("Sold out") is None
    assert parse_price(None) is None
    assert parse_price("") is None


def test_parse_discount_pct():
    assert parse_discount_pct("26% off") == 26.0
    assert parse_discount_pct("(55% OFF)") == 55.0
    assert parse_discount_pct("no discount here") is None


# ---------- block detection ----------

def test_looks_blocked_detects_captcha_page():
    assert looks_blocked("<html>Enter the characters you see below</html>") is True
    assert looks_blocked("<html><body>Apple iPhone 16 128GB - ₹58,999</body></html>") is False


# ---------- amazon parser (offline, against a saved fixture) ----------

def test_amazon_parser_extracts_expected_fields():
    html = (FIXTURES / "amazon_search.html").read_text()
    offers = parse_amazon_search_html(html, max_results=10)

    titles = [o.source_title for o in offers]
    assert "Apple iPhone 16 (128 GB) - Black" in titles
    assert "Apple iPhone 16 (256 GB) - Black" in titles

    iphone_128 = next(o for o in offers if "128 GB" in o.source_title)
    assert iphone_128.raw_price == 58999.0
    assert iphone_128.mrp == 79900.0
    assert iphone_128.sku == "B0DGHYPQ7J"
    assert iphone_128.url.startswith("https://www.amazon.in/")


def test_amazon_parser_skips_listings_with_no_parseable_price():
    html = (FIXTURES / "amazon_search.html").read_text()
    offers = parse_amazon_search_html(html, max_results=10)
    titles = [o.source_title for o in offers]
    assert not any("should be skipped" in t for t in titles)


def test_amazon_parser_respects_max_results():
    html = (FIXTURES / "amazon_search.html").read_text()
    offers = parse_amazon_search_html(html, max_results=1)
    assert len(offers) == 1


# ---------- flipkart parser (offline, link-heuristic based) ----------

def test_flipkart_parser_extracts_expected_fields():
    html = (FIXTURES / "flipkart_search.html").read_text()
    offers = parse_flipkart_search_html(html, max_results=10)

    titles = [o.source_title for o in offers]
    assert any("iPhone 16" in t for t in titles)
    assert any("RTX 4050" in t for t in titles)

    iphone = next(o for o in offers if "iPhone 16" in o.source_title)
    assert iphone.raw_price == 58999.0
    assert iphone.mrp == 79900.0
    assert "/p/itm123abc" in iphone.url


def test_flipkart_parser_skips_listings_with_no_price():
    html = (FIXTURES / "flipkart_search.html").read_text()
    offers = parse_flipkart_search_html(html, max_results=10)
    titles = [o.source_title for o in offers]
    assert not any("should be skipped" in t for t in titles)


def test_flipkart_parser_deduplicates_repeated_links():
    html = (FIXTURES / "flipkart_search.html").read_text() * 1  # single copy, sanity check no dupes
    offers = parse_flipkart_search_html(html, max_results=10)
    urls = [o.url for o in offers]
    assert len(urls) == len(set(urls))


# ---------- deal feed entry parsing ----------

def test_deal_feed_entry_parses_price_and_infers_mrp():
    from types import SimpleNamespace

    from app.adapters.scrapers.deal_feed import _entry_to_offer

    entry = SimpleNamespace(
        title="Amazon: Boat Rockerz 450 Headphones at ₹1,299 (50% off)",
        link="https://www.desidime.com/deals/boat-rockerz-450",
        summary="Grab this deal before it's gone!",
    )
    offer = _entry_to_offer(entry)
    assert offer is not None
    assert offer.raw_price == 1299.0
    assert offer.mrp is not None
    assert offer.mrp > offer.raw_price


def test_deal_feed_entry_returns_none_without_title_or_link():
    from types import SimpleNamespace

    from app.adapters.scrapers.deal_feed import _entry_to_offer

    assert _entry_to_offer(SimpleNamespace(title=None, link="https://x")) is None
    assert _entry_to_offer(SimpleNamespace(title="x", link=None)) is None
