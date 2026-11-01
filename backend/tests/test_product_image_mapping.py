"""
Regression & verification tests for DealFinder product image mapping integrity.

Enforces:
1. Distinct products maintain their own verified image URLs.
2. Missing or unverified image URLs produce None / placeholder, never another product's image or camera image.
3. Broken or insecure http:// URLs are safely upgraded to https://.
4. Sorting, filtering, or ranking does not swap or leak image associations.
5. Duplicate product titles across stores or variants retain separate, distinct image URLs.
6. Variant isolation: different variants of the same product retain their own image URLs.
7. API serialization (format_deal_row) preserves each product's image URL.
8. Cache refreshes do not attach stale images to different product IDs.
9. Image extractor and scraper adapters enforce https normalization and trusted domain recognition.
"""
import copy
import json
import pytest

from app import db
from app.adapters.scrapers.myntra import parse_myntra_search_html, _normalize_image_url as myntra_normalize_img
from app.adapters.scrapers.meesho import parse_meesho_search_html, _normalize_image_url as meesho_normalize_img
from app.services.image_extractor import validate_image_url, _clean_url, TRUSTED_IMAGE_DOMAINS


CAMERA_FALLBACK = "https://images.unsplash.com/photo-1526170375885-4d8ecf77b99f?auto=format&fit=crop&w=400&q=80"


# ---------------------------------------------------------------------------
# 1. Three distinct products have three verified image URLs
# ---------------------------------------------------------------------------
def test_distinct_products_retain_distinct_images():
    """Three different products must retain their distinct assigned image URLs through serialization."""
    prod1 = {
        "id": 101,
        "product_id": "p_laptop_sleeve",
        "variant_key": "apple_sleeve|myntra",
        "product_title": "DailyObjects Vegan Leather Laptop Sleeve 13 inch",
        "category": "accessories",
        "current_price": 1299.0,
        "image_url": "https://assets.myntassets.com/assets/images/30081255/laptop_sleeve.jpg",
    }
    prod2 = {
        "id": 102,
        "product_id": "p_tv_unit",
        "variant_key": "wud_tv_unit|myntra",
        "product_title": "Wud Brown Wilbrome Tv Entertainment Unit",
        "category": "furniture",
        "current_price": 5499.0,
        "image_url": "https://assets.myntassets.com/assets/images/2025/MAY/21/tv_entertainment_unit.jpg",
    }
    prod3 = {
        "id": 103,
        "product_id": "p_puma_tshirt",
        "variant_key": "puma_tshirt|myntra",
        "product_title": "Puma X Youth T Shirt",
        "category": "clothing",
        "current_price": 899.0,
        "image_url": "https://assets.myntassets.com/assets/images/2025/FEBRUARY/24/puma_tshirt.jpg",
    }

    f1 = db.format_deal_row(prod1)
    f2 = db.format_deal_row(prod2)
    f3 = db.format_deal_row(prod3)

    assert f1["image_url"] == prod1["image_url"]
    assert f2["image_url"] == prod2["image_url"]
    assert f3["image_url"] == prod3["image_url"]

    # Strictly distinct URLs
    urls = {f1["image_url"], f2["image_url"], f3["image_url"]}
    assert len(urls) == 3
    assert CAMERA_FALLBACK not in urls


# ---------------------------------------------------------------------------
# 2. Missing image displays None / placeholder, never another product's image or camera image
# ---------------------------------------------------------------------------
def test_missing_image_does_not_use_camera_or_other_product_image():
    """Missing or empty image URLs must remain None in serialized data, never camera fallback."""
    deal_without_img = {
        "id": 201,
        "product_id": "p_book_1",
        "product_title": "The Art of Computer Programming",
        "category": "books",
        "current_price": 2500.0,
        "image_url": None,
    }
    formatted = db.format_deal_row(deal_without_img)
    assert formatted["image_url"] is None
    assert formatted["image_url"] != CAMERA_FALLBACK

    # Empty string is also normalized to None
    deal_with_empty_img = {
        "id": 202,
        "product_id": "p_book_2",
        "product_title": "Clean Architecture",
        "category": "books",
        "current_price": 999.0,
        "image_url": "   ",
    }
    formatted_empty = db.format_deal_row(deal_with_empty_img)
    assert formatted_empty["image_url"] is None


# ---------------------------------------------------------------------------
# 3. Insecure or broken http:// URLs are safely upgraded to https://
# ---------------------------------------------------------------------------
def test_http_url_upgraded_to_https():
    """Legacy or scraped http:// URLs must be automatically upgraded to https://."""
    deal_http = {
        "id": 301,
        "product_id": "p_http_item",
        "product_title": "Sony Headphones",
        "category": "audio",
        "current_price": 1999.0,
        "image_url": "http://assets.myntassets.com/assets/images/sample.jpg",
    }
    formatted = db.format_deal_row(deal_http)
    assert formatted["image_url"] == "https://assets.myntassets.com/assets/images/sample.jpg"
    assert not formatted["image_url"].startswith("http://")


# ---------------------------------------------------------------------------
# 4. Sorting or filtering products does not swap images
# ---------------------------------------------------------------------------
def test_sorting_and_filtering_preserves_image_associations():
    """Sorting by price or filtering by category must strictly keep images tied to product_id."""
    deals = [
        {"id": 1, "product_id": "p1", "product_title": "Cheap Cable", "category": "accessories", "current_price": 199.0, "image_url": "https://img.store.com/cable.jpg"},
        {"id": 2, "product_id": "p2", "product_title": "Mid Sofa", "category": "furniture", "current_price": 14999.0, "image_url": "https://img.store.com/sofa.jpg"},
        {"id": 3, "product_id": "p3", "product_title": "Expensive Laptop", "category": "laptops", "current_price": 89999.0, "image_url": "https://img.store.com/laptop.jpg"},
    ]

    formatted_deals = [db.format_deal_row(d) for d in deals]

    # Sort descending by price
    sorted_desc = sorted(formatted_deals, key=lambda d: d["current_price"], reverse=True)
    assert sorted_desc[0]["product_id"] == "p3"
    assert sorted_desc[0]["image_url"] == "https://img.store.com/laptop.jpg"
    assert sorted_desc[1]["product_id"] == "p2"
    assert sorted_desc[1]["image_url"] == "https://img.store.com/sofa.jpg"
    assert sorted_desc[2]["product_id"] == "p1"
    assert sorted_desc[2]["image_url"] == "https://img.store.com/cable.jpg"

    # Filter category
    furniture_only = [d for d in sorted_desc if d.get("category") == "furniture"]
    assert len(furniture_only) == 1
    assert furniture_only[0]["product_id"] == "p2"
    assert furniture_only[0]["image_url"] == "https://img.store.com/sofa.jpg"


# ---------------------------------------------------------------------------
# 5. Duplicate product titles across different stores retain distinct images
# ---------------------------------------------------------------------------
def test_duplicate_titles_retain_store_specific_images():
    """Identical product title listed on Amazon and Flipkart must retain its respective store image."""
    amazon_deal = {
        "id": 501,
        "product_id": "prod_macbook_amazon",
        "store_id": "amazon_in",
        "store_name": "Amazon",
        "product_title": "Apple MacBook Air M2 (16GB, 256GB)",
        "current_price": 94990.0,
        "image_url": "https://m.media-amazon.com/images/I/71fVoqRC0wL._AC_UY218_.jpg",
    }
    flipkart_deal = {
        "id": 502,
        "product_id": "prod_macbook_flipkart",
        "store_id": "flipkart",
        "store_name": "Flipkart",
        "product_title": "Apple MacBook Air M2 (16GB, 256GB)",
        "current_price": 93990.0,
        "image_url": "https://rukminim2.flixcart.com/image/312/312/xif0q/computer/macbook_m2.jpeg",
    }

    f_az = db.format_deal_row(amazon_deal)
    f_fk = db.format_deal_row(flipkart_deal)

    assert f_az["image_url"] == amazon_deal["image_url"]
    assert f_fk["image_url"] == flipkart_deal["image_url"]
    assert f_az["image_url"] != f_fk["image_url"]


# ---------------------------------------------------------------------------
# 6. Different variants retain their correct image associations
# ---------------------------------------------------------------------------
def test_variants_retain_variant_specific_images():
    """Different color or storage variants of the same phone must retain separate images."""
    black_variant = {
        "id": 601,
        "product_id": "iphone15_black_128",
        "variant_key": "iphone15|black|128gb",
        "product_title": "Apple iPhone 15 (128 GB) - Black",
        "current_price": 70999.0,
        "image_url": "https://m.media-amazon.com/images/I/iphone15_black.jpg",
    }
    pink_variant = {
        "id": 602,
        "product_id": "iphone15_pink_128",
        "variant_key": "iphone15|pink|128gb",
        "product_title": "Apple iPhone 15 (128 GB) - Pink",
        "current_price": 70999.0,
        "image_url": "https://m.media-amazon.com/images/I/iphone15_pink.jpg",
    }

    f_black = db.format_deal_row(black_variant)
    f_pink = db.format_deal_row(pink_variant)

    assert f_black["image_url"] == "https://m.media-amazon.com/images/I/iphone15_black.jpg"
    assert f_pink["image_url"] == "https://m.media-amazon.com/images/I/iphone15_pink.jpg"
    assert f_black["image_url"] != f_pink["image_url"]


# ---------------------------------------------------------------------------
# 7. Cache refreshes do not attach stale images to different product IDs
# ---------------------------------------------------------------------------
def test_cache_structure_preserves_product_image_mapping():
    """Serialized search cache JSON preserves exact image_url for each distinct product ID."""
    original_deals = [
        {"id": 701, "product_id": "p_furniture", "product_title": "TV Console", "image_url": "https://assets.myntassets.com/furniture.jpg"},
        {"id": 702, "product_id": "p_laptop", "product_title": "Laptop Sleeve", "image_url": "https://assets.myntassets.com/sleeve.jpg"},
    ]

    cached_json = json.dumps([db.format_deal_row(d) for d in original_deals])
    restored = json.loads(cached_json)

    assert restored[0]["product_id"] == "p_furniture"
    assert restored[0]["image_url"] == "https://assets.myntassets.com/furniture.jpg"
    assert restored[1]["product_id"] == "p_laptop"
    assert restored[1]["image_url"] == "https://assets.myntassets.com/sleeve.jpg"


# ---------------------------------------------------------------------------
# 8. Retailer scrapers normalize image URLs to https
# ---------------------------------------------------------------------------
def test_scraper_normalizes_http_and_relative_urls():
    """Myntra and Meesho helpers normalize http:// and // to https://."""
    # Myntra
    assert myntra_normalize_img("http://assets.myntassets.com/p1.jpg") == "https://assets.myntassets.com/p1.jpg"
    assert myntra_normalize_img("//assets.myntassets.com/p2.jpg") == "https://assets.myntassets.com/p2.jpg"
    assert myntra_normalize_img("   ") is None
    assert myntra_normalize_img(None) is None

    # Meesho
    assert meesho_normalize_img("http://images.meesho.com/p1.jpg") == "https://images.meesho.com/p1.jpg"
    assert meesho_normalize_img("//images.meesho.com/p2.jpg") == "https://images.meesho.com/p2.jpg"
    assert meesho_normalize_img("") is None


# ---------------------------------------------------------------------------
# 9. Image extractor recognizes trusted domains and upgrades protocols
# ---------------------------------------------------------------------------
def test_image_extractor_trusted_domains_and_clean_url():
    """Image extractor recognizes myntassets.com and ajio.com and upgrades http to https."""
    assert "myntassets.com" in TRUSTED_IMAGE_DOMAINS
    assert "ajio.com" in TRUSTED_IMAGE_DOMAINS

    # Valid Myntra CDN URL
    myntra_url = "https://assets.myntassets.com/assets/images/30081255/image.jpg"
    assert validate_image_url(myntra_url) is True

    # _clean_url upgrades http to https
    cleaned = _clean_url("http://assets.myntassets.com/assets/images/30081255/image.jpg")
    assert cleaned == "https://assets.myntassets.com/assets/images/30081255/image.jpg"

    # Reject tracking pixel or invalid image
    assert validate_image_url("https://example.com/pixel.gif?1x1") is False
    assert validate_image_url("https://example.com/logo.svg") is False
