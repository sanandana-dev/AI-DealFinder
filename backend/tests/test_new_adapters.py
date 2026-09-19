from app.adapters.scrapers.croma import parse_croma_search_html
from app.adapters.scrapers.reliance_digital import parse_reliance_digital_search_html
from app.adapters.scrapers.tatacliq import parse_tatacliq_search_html
from app.adapters.scrapers.snapdeal import parse_snapdeal_search_html
from app.models import Availability, ExtractionMethod


def test_croma_parser_extracts_product_offers():
    html = """
    <div class="product-item">
      <h3 class="product-title">Apple iPhone 15 128GB Black</h3>
      <a href="/p/apple-iphone-15-128gb-black/p/12345">
        <img src="https://media.croma.com/iphone15.jpg" />
      </a>
      <span class="amount">₹69,999</span>
      <span class="old-price">₹79,900</span>
    </div>
    """
    offers = parse_croma_search_html(html)
    assert len(offers) == 1
    o = offers[0]
    assert o.store_id == "croma"
    assert o.store_name == "Croma"
    assert "iPhone 15" in o.source_title
    assert o.raw_price == 69999.0
    assert o.mrp == 79900.0
    assert o.url.startswith("https://www.croma.com/p/apple-iphone-15-128gb-black/p/12345")
    assert o.image_url == "https://media.croma.com/iphone15.jpg"
    assert o.availability == Availability.IN_STOCK


def test_reliance_digital_parser_extracts_product_offers():
    html = """
    <li class="product-card">
      <p class="sp__name">Samsung Galaxy S24 256GB Marble Gray</p>
      <a href="/p/samsung-galaxy-s24/p/98765">
        <img src="https://www.reliancedigital.in/s24.jpg" />
      </a>
      <span class="sp__price">₹74,999</span>
      <span class="mrp">₹79,999</span>
    </li>
    """
    offers = parse_reliance_digital_search_html(html)
    assert len(offers) == 1
    o = offers[0]
    assert o.store_id == "reliance_digital"
    assert o.store_name == "Reliance Digital"
    assert "Samsung Galaxy" in o.source_title
    assert o.raw_price == 74999.0
    assert o.mrp == 79999.0
    assert o.url.startswith("https://www.reliancedigital.in/p/samsung-galaxy-s24/p/98765")
    assert o.availability == Availability.IN_STOCK


def test_tatacliq_parser_extracts_jsonld_or_css():
    # Test JSON-LD structured data
    jsonld_html = """
    <html>
      <head>
        <script type="application/ld+json">
        {
          "@type": "ItemList",
          "itemListElement": [
            {
              "@type": "Product",
              "name": "OnePlus 12 256GB Silky Black",
              "url": "https://www.tatacliq.com/oneplus-12/p-mp000001",
              "image": ["https://assets.tatacliq.com/oneplus12.jpg"],
              "offers": {
                "@type": "Offer",
                "price": "64999",
                "priceCurrency": "INR"
              }
            }
          ]
        }
        </script>
      </head>
      <body></body>
    </html>
    """
    offers = parse_tatacliq_search_html(jsonld_html)
    assert len(offers) == 1
    o = offers[0]
    assert o.store_id == "tatacliq"
    assert o.store_name == "Tata CLiQ"
    assert "OnePlus 12" in o.source_title
    assert o.raw_price == 64999.0
    assert o.extraction_method == ExtractionMethod.STRUCTURED_DATA

    # Test CSS fallback
    css_html = """
    <div class="ProductModule__base">
      <h2>Sony WH-1000XM5 Wireless Headphones</h2>
      <a href="/p-sony-wh-1000xm5">Link</a>
      <h3 class="ProductDescription__price">₹26,990</h3>
      <span class="actualPrice">₹34,990</span>
    </div>
    """
    css_offers = parse_tatacliq_search_html(css_html)
    assert len(css_offers) == 1
    assert css_offers[0].raw_price == 26990.0
    assert css_offers[0].mrp == 34990.0


def test_snapdeal_parser_extracts_product_offers():
    html = """
    <div class="product-tuple-listing">
      <p class="product-title" title="boAt Rockerz 450 Bluetooth Headphone">boAt Rockerz 450 Bluetooth Headphone</p>
      <a class="dp-widget-link" href="/product/boat-rockerz-450/12345678">
        <img class="product-image" src="https://n1.sdlcdn.com/boat450.jpg" />
      </a>
      <span class="product-price">Rs. 1,499</span>
      <span class="product-desc-price">Rs. 3,990</span>
    </div>
    """
    offers = parse_snapdeal_search_html(html)
    assert len(offers) == 1
    o = offers[0]
    assert o.store_id == "snapdeal"
    assert o.store_name == "Snapdeal"
    assert "boAt Rockerz" in o.source_title
    assert o.raw_price == 1499.0
    assert o.mrp == 3990.0
    assert o.url.startswith("https://www.snapdeal.com/product/boat-rockerz-450/12345678")
    assert o.availability == Availability.IN_STOCK
