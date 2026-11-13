"""
tests/test_product_matcher.py
Unit tests for deterministic attribute extraction, variant separation, and cross-marketplace product matching.
"""
import pytest
from app.services.product_matcher import (
    extract_variant_attributes,
    compute_variant_fingerprint,
    compute_variant_fingerprint_from_title,
    token_cosine_similarity,
    is_product_match,
)


def test_strict_variant_separation():
    """Verify that different storage/color/RAM variants NEVER resolve to the same fingerprint."""
    t_128_blue = "Apple iPhone 15 (128GB, Blue)"
    t_256_blue = "Apple iPhone 15 (256GB, Blue)"
    t_128_black = "Apple iPhone 15 (128GB, Black)"

    fp_128_blue, a1 = compute_variant_fingerprint_from_title(t_128_blue)
    fp_256_blue, a2 = compute_variant_fingerprint_from_title(t_256_blue)
    fp_128_black, a3 = compute_variant_fingerprint_from_title(t_128_black)

    assert a1["storage"] == "128gb"
    assert a2["storage"] == "256gb"
    assert a1["color"] == "blue"
    assert a3["color"] == "black"

    # Fingerprints must be distinct
    assert fp_128_blue != fp_256_blue
    assert fp_128_blue != fp_128_black
    assert fp_256_blue != fp_128_black

    # is_product_match must reject merges between distinct variants
    matched, reason, score = is_product_match(t_128_blue, t_256_blue)
    assert matched is False
    assert "STORAGE_MISMATCH" in reason

    matched_col, reason_col, _ = is_product_match(t_128_blue, t_128_black)
    assert matched_col is False
    assert "COLOR_MISMATCH" in reason_col


def test_cross_marketplace_variant_matching():
    """Verify that identical variants across Amazon India and Flipkart match properly."""
    amazon_title = "Apple iPhone 15 (128GB, Blue)"
    flipkart_title = "Apple iPhone 15 (Blue, 128 GB)"

    fp_az, _ = compute_variant_fingerprint_from_title(amazon_title)
    fp_fk, _ = compute_variant_fingerprint_from_title(flipkart_title)

    # Normalized fingerprints must match identically
    assert fp_az == fp_fk

    matched, reason, score = is_product_match(amazon_title, flipkart_title)
    assert matched is True
    assert score >= 0.88


def test_gtin_ean_tier1_match():
    """Verify that matching GTIN/EAN overrides title variations."""
    t1 = "Sony WH-1000XM5 Wireless Headphones"
    t2 = "Sony WH-1000XM5 Premium Noise Canceling Headset"

    matched, reason, score = is_product_match(t1, t2, gtin1="4548736132580", gtin2="4548736132580")
    assert matched is True
    assert reason == "GTIN_EAN_EXACT_MATCH"
    assert score == 1.0


def test_laptop_spec_attribute_extraction():
    """Verify RAM, Storage, and Screen size extraction on complex titles."""
    title = "Lenovo LOQ 15 Gaming Laptop (16GB RAM, 512GB SSD, 15.6 Inch Display, Luna Grey)"
    attrs = extract_variant_attributes(title)

    assert attrs["brand"] == "lenovo"
    assert attrs["ram"] == "16gb"
    assert attrs["storage"] == "512gb"
    assert attrs["screen_size"] == "15.6inch"
    assert attrs["color"] == "grey"


def test_fashion_size_attribute_extraction():
    """Verify fashion garment and footwear size extraction."""
    shoe_title = "Puma Men Running Shoes Black Size UK 9"
    attrs_shoe = extract_variant_attributes(shoe_title)
    assert attrs_shoe["brand"] == "puma"
    assert attrs_shoe["color"] == "black"
    assert attrs_shoe["size"] == "9"

    shirt_title = "Levis Slim Fit Denim Shirt Size XL Blue"
    attrs_shirt = extract_variant_attributes(shirt_title)
    assert attrs_shirt["brand"] == "levis"
    assert attrs_shirt["size"] == "xl"
    assert attrs_shirt["color"] == "blue"

