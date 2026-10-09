"""
Tests for Retailer Product Image Extraction, Validation, and Backfill.
"""
import pytest
from app import db
from app.services.image_extractor import (
    validate_image_url,
    extract_product_image_from_html,
    AmazonImageExtractor,
    FlipkartImageExtractor,
    SnapdealImageExtractor,
)
from fastapi.testclient import TestClient
from app.main import app
from app.config import settings


def test_validate_image_url():
    # Valid authentic retailer image URLs
    assert validate_image_url("https://m.media-amazon.com/images/I/71y08xoW4WL._AC_UY218_.jpg")
    assert validate_image_url("https://rukminim2.flixcart.com/image/300/300/xif0q/mobile/h/u/i/-original-imahgfmyczqxhtm2.jpeg")
    assert validate_image_url("https://g.sdlcdn.com/imgs/l/c/i/PRINTDESIRES-Trimmer-for-women-Multicolor-SDL183122448-1-d2dde.jpg?w=220&h=258")
    assert validate_image_url("https://rukminim2.flixcart.com/image/Google-Pixel-9-pro.jpg")
    assert validate_image_url("https://g.sdlcdn.com/imgs/Fitness-Tracking-Band.jpg")

    # Rejected URLs
    assert not validate_image_url(None)
    assert not validate_image_url("")
    assert not validate_image_url("data:image/svg+xml;base64,PHN2Zy...")
    assert not validate_image_url("javascript:void(0)")
    assert not validate_image_url("https://static.desidime.com/images/deal-default.svg")
    assert not validate_image_url("https://example.com/images/logo.png")
    assert not validate_image_url("https://example.com/assets/banner_top.jpg")
    assert not validate_image_url("https://example.com/tracking_pixel.gif")
    assert not validate_image_url("https://example.com/spacer_1x1.png")
    assert not validate_image_url("https://rukminim2.flixcart.com/images/fa_8e46ec.png")


def test_extract_json_ld_image():
    html = """
    <html>
      <head>
        <script type="application/ld+json">
        {
          "@context": "https://schema.org/",
          "@type": "Product",
          "name": "Apple iPhone 16",
          "image": [
            "https://rukminim2.flixcart.com/image/832/832/xif0q/mobile/h/u/i/-original-imahgfmyczqxhtm2.jpeg"
          ]
        }
        </script>
      </head>
      <body><h1>Product</h1></body>
    </html>
    """
    img = extract_product_image_from_html(html, store_id="flipkart")
    assert img == "https://rukminim2.flixcart.com/image/832/832/xif0q/mobile/h/u/i/-original-imahgfmyczqxhtm2.jpeg"


def test_extract_opengraph_image():
    html = """
    <html>
      <head>
        <meta property="og:image" content="https://m.media-amazon.com/images/I/71y08xoW4WL._AC_UY218_.jpg" />
      </head>
      <body></body>
    </html>
    """
    img = extract_product_image_from_html(html, store_id="amazon_in")
    assert img == "https://m.media-amazon.com/images/I/71y08xoW4WL._AC_UY218_.jpg"


def test_extract_amazon_dynamic_image():
    html = """
    <html>
      <body>
        <img id="landingImage"
             src="https://m.media-amazon.com/images/I/61small.jpg"
             data-a-dynamic-image='{"https://m.media-amazon.com/images/I/61small.jpg":[200,200],"https://m.media-amazon.com/images/I/61large.jpg":[1000,1000]}'>
      </body>
    </html>
    """
    extractor = AmazonImageExtractor()
    img = extractor.extract(html)
    assert img == "https://m.media-amazon.com/images/I/61large.jpg"


def test_extract_snapdeal_selector():
    html = """
    <html>
      <body>
        <div id="bx-slider-left-image-panel">
          <ul>
            <li><img src="https://g.sdlcdn.com/imgs/k/z/1/SOYEN-7-Socket-Extension-Cord-SDL309102142-1-1fcb3.png"></li>
          </ul>
        </div>
      </body>
    </html>
    """
    extractor = SnapdealImageExtractor()
    img = extractor.extract(html)
    assert img == "https://g.sdlcdn.com/imgs/k/z/1/SOYEN-7-Socket-Extension-Cord-SDL309102142-1-1fcb3.png"


def test_db_image_stats_and_helpers():
    db.init_db()
    stats = db.get_deal_image_stats()
    assert "total_deals" in stats
    assert "with_image" in stats
    assert "missing_image" in stats
    assert isinstance(stats["stores"], list)


def test_admin_image_stats_api(monkeypatch):
    # Deliberate change for S0.2: require_admin requires configured key and X-Admin-Key header
    monkeypatch.setattr(settings, "admin_api_key", "test-admin-secret-key")
    client = TestClient(app)
    response = client.get(
        "/api/v1/admin/image-stats",
        headers={"X-Admin-Key": "test-admin-secret-key"},
    )
    assert response.status_code == 200
    data = response.json()
    assert "total_deals" in data
    assert "with_image" in data
    assert "missing_image" in data
