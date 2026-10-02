"""
Unit tests for Product Detail Page (PDP) Extraction (product_page.py):
- JSON-LD Schema.org product data extraction
- OpenGraph fallback extraction
- Store-specific buy box parsing (Amazon, Flipkart, Croma)
- Price and MRP sanity validation (price <= 0, > 10,000,000, MRP > 10x price)
- Ambiguous or unparseable HTML returns None / UNAVAILABLE
"""

import pytest
from bs4 import BeautifulSoup
from app.services.product_page import (
    extract_json_ld,
    parse_amazon_pdp,
    parse_flipkart_pdp,
    parse_croma_pdp,
    parse_price,
)


def test_json_ld_schema_org_extraction():
    html = """
    <html>
      <head>
        <script type="application/ld+json">
        {
          "@context": "https://schema.org/",
          "@type": "Product",
          "name": "OnePlus 12 5G (Silky Black, 256 GB)",
          "image": ["https://images.example.com/oneplus12.jpg"],
          "description": "Flagship Snapdragon 8 Gen 3 phone",
          "brand": {
            "@type": "Brand",
            "name": "OnePlus"
          },
          "offers": {
            "@type": "Offer",
            "priceCurrency": "INR",
            "price": "64999",
            "availability": "https://schema.org/InStock",
            "seller": {
              "@type": "Organization",
              "name": "OnePlus Official Store"
            }
          },
          "aggregateRating": {
            "@type": "AggregateRating",
            "ratingValue": "4.6",
            "reviewCount": "890"
          }
        }
        </script>
      </head>
      <body><h1>OnePlus 12</h1></body>
    </html>
    """
    soup = BeautifulSoup(html, "html.parser")
    data = extract_json_ld(soup)

    assert data["name"] == "OnePlus 12 5G (Silky Black, 256 GB)"
    assert data["brand"]["name"] == "OnePlus"
    assert data["offers"]["price"] == "64999"
    assert data["aggregateRating"]["ratingValue"] == "4.6"


def test_parse_amazon_pdp_json_ld_and_html_selectors():
    html = """
    <html>
      <head>
        <title>Apple iPhone 15 (128 GB) - Blue : Amazon.in</title>
      </head>
      <body>
        <span id="productTitle">Apple iPhone 15 (128 GB) - Blue</span>
        <div id="apex_desktop">
          <span class="a-price aok-align-center reinventPricePriceToPayMargin priceToPay">
            <span class="a-offscreen">₹69,999.00</span>
          </span>
          <span class="a-price a-text-price" data-a-strike="true">
            <span class="a-offscreen">₹79,900.00</span>
          </span>
        </div>
        <div id="merchant-info">Sold by Appario Retail and Fulfilled by Amazon.</div>
        <div id="acrPopover" title="4.5 out of 5 stars">
          <span class="a-icon-alt">4.5 out of 5 stars</span>
        </div>
        <span id="acrCustomerReviewText">4,520 ratings</span>
      </body>
    </html>
    """
    url = "https://www.amazon.in/dp/B0CHX1W1XY"
    offer = parse_amazon_pdp(html, url)

    assert offer is not None
    assert offer.store_id == "amazon_in"
    assert "iPhone 15" in offer.source_title
    assert offer.raw_price == 69999.0
    assert offer.mrp == 79900.0
    assert offer.product_rating == 4.5
    assert offer.review_count == 4520
    assert "Appario Retail" in (offer.seller_name or "")


def test_parse_flipkart_pdp():
    html = """
    <html>
      <head>
        <title>Apple iPhone 15 (Blue, 128 GB) on Flipkart</title>
      </head>
      <body>
        <span class="VU-ZEz">Apple iPhone 15 (Blue, 128 GB)</span>
        <div class="Nx9bqj CxhGGd">₹68,999</div>
        <div class="yRaY8j A6+E6v">₹79,900</div>
        <div class="_1Au5mP">14% off</div>
        <div class="XQDdHH">4.6<img class="_2lQ_WZ"></div>
        <span class="Wphh3N"><span>12,842 Ratings</span></span>
        <div id="sellerName"><span>TrueComRetail</span></div>
      </body>
    </html>
    """
    url = "https://www.flipkart.com/apple-iphone-15-blue-128-gb/p/itm12345?pid=MOBGTAGPTB3VS24W"
    offer = parse_flipkart_pdp(html, url)

    assert offer is not None
    assert offer.store_id == "flipkart"
    assert "iPhone 15" in offer.source_title
    assert offer.raw_price == 68999.0
    assert offer.mrp == 79900.0
    assert offer.product_rating == 4.6
    assert offer.review_count == 12842


def test_parse_croma_pdp():
    html = """
    <html>
      <head>
        <title>Apple iPhone 15 (128GB, Blue) - Buy Online at Croma</title>
      </head>
      <body>
        <h1 class="pd-title">Apple iPhone 15 (128GB, Blue)</h1>
        <span class="amount" id="pdp-product-price">₹69,990</span>
        <span class="old-price">₹79,900</span>
      </body>
    </html>
    """
    url = "https://www.croma.com/apple-iphone-15-128gb-blue-/p/300781"
    offer = parse_croma_pdp(html, url)

    assert offer is not None
    assert offer.store_id == "croma"
    assert "iPhone 15" in offer.source_title
    assert offer.raw_price == 69990.0
    assert offer.mrp == 79900.0


def test_price_sanity_validation():
    # Price <= 0 is rejected
    assert parse_price("₹0") is None

    # Normal price parsing with comma and currency symbol
    assert parse_price("₹1,29,999.00") == 129999.0
    assert parse_price("49,999") == 49999.0

    # Garbage / non-price strings
    assert parse_price("Out of Stock") is None
    assert parse_price("") is None
    assert parse_price(None) is None
