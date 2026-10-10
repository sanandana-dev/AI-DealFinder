"""
Synthetic but internally-consistent product catalog used by the demo
adapters, standing in for real scraped HTML.

IMPORTANT: this is fixture data, not live prices. Store names are fictional
(TechBazaar / ClickMart / ShopNova) precisely so nobody mistakes this for a
real scrape of Amazon/Flipkart/Croma. Swap `MockStoreAdapter` for a real
httpx/Playwright-backed adapter and everything downstream (normalizer,
matcher, scorer, API) works unchanged.

Price history is generated with a fixed seed so results are reproducible
across runs (needed for the pytest suite).
"""
from __future__ import annotations

import random
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from typing import Dict, List, Optional

from ..models import Availability, ExtractionMethod


@dataclass
class CatalogListing:
    product_key: str          # groups listings that are the "same real product" across stores
    store_id: str
    title: str
    brand: str
    current_price: float
    mrp: Optional[float]
    availability: Availability
    seller_name: str
    seller_rating: float
    extraction_method: ExtractionMethod
    raw_specs: Dict[str, str] = field(default_factory=dict)
    gtin_ean: Optional[str] = None
    minutes_ago_checked: int = 4
    history_seed_avg: Optional[float] = None   # if set, synthetic 90d history centers here
    history_volatility: float = 0.03


STORES = {
    "techbazaar": "TechBazaar",
    "clickmart": "ClickMart",
    "shopnova": "ShopNova",
}

# NOTE: the "same real product" is modeled with matching product_key + close
# but not identical titles/specs across stores, exactly like real listings.
CATALOG: List[CatalogListing] = [
    # ---- iPhone 16 128GB, sold at 3 stores, healthy price history ----
    CatalogListing(
        product_key="iphone16-128-black", store_id="techbazaar",
        title="Apple iPhone 16 (128 GB) - Black",
        brand="Apple", current_price=58999, mrp=79900,
        availability=Availability.IN_STOCK, seller_name="TB Retail",
        seller_rating=4.6, extraction_method=ExtractionMethod.STRUCTURED_DATA,
        raw_specs={"storage": "128GB"}, gtin_ean="194490000128",
        minutes_ago_checked=4, history_seed_avg=63499, history_volatility=0.035,
    ),
    CatalogListing(
        product_key="iphone16-128-black", store_id="clickmart",
        title="Apple iPhone 16 128GB Black",
        brand="Apple", current_price=59999, mrp=79900,
        availability=Availability.IN_STOCK, seller_name="ClickMart Retail",
        seller_rating=4.7, extraction_method=ExtractionMethod.CSS_SELECTOR,
        raw_specs={"storage": "128GB"}, gtin_ean="194490000128",
        minutes_ago_checked=12, history_seed_avg=63499, history_volatility=0.035,
    ),
    CatalogListing(
        product_key="iphone16-128-black", store_id="shopnova",
        title="iPhone 16 (128GB, Black) - Brand Warranty",
        brand="Apple", current_price=60999, mrp=79900,
        availability=Availability.IN_STOCK, seller_name="ShopNova Direct",
        seller_rating=4.3, extraction_method=ExtractionMethod.FALLBACK_TEXT,
        raw_specs={"storage": "128GB"}, gtin_ean="194490000128",
        minutes_ago_checked=95, history_seed_avg=63499, history_volatility=0.035,
    ),
    # ---- iPhone 16 256GB — must NEVER merge with the 128GB above ----
    CatalogListing(
        product_key="iphone16-256-black", store_id="techbazaar",
        title="Apple iPhone 16 (256 GB) - Black",
        brand="Apple", current_price=68999, mrp=89900,
        availability=Availability.IN_STOCK, seller_name="TB Retail",
        seller_rating=4.6, extraction_method=ExtractionMethod.STRUCTURED_DATA,
        raw_specs={"storage": "256GB"}, gtin_ean="194490000256",
        minutes_ago_checked=5, history_seed_avg=71500, history_volatility=0.03,
    ),
    CatalogListing(
        product_key="iphone16-256-black", store_id="shopnova",
        title="iPhone 16 256GB Black",
        brand="Apple", current_price=69999, mrp=89900,
        availability=Availability.IN_STOCK, seller_name="ShopNova Direct",
        seller_rating=4.3, extraction_method=ExtractionMethod.FALLBACK_TEXT,
        raw_specs={"storage": "256GB"}, gtin_ean="194490000256",
        minutes_ago_checked=200, history_seed_avg=71500, history_volatility=0.03,
    ),

    # ---- Gaming laptop RTX 4050, under 60k, GOOD real deal ----
    CatalogListing(
        product_key="laptop-xyz-4050-16-512", store_id="techbazaar",
        title="Gaming Laptop XYZ 15.6\" RTX 4050 16GB RAM 512GB SSD",
        brand="Acer", current_price=57999, mrp=72999,
        availability=Availability.IN_STOCK, seller_name="TB Retail",
        seller_rating=4.4, extraction_method=ExtractionMethod.STRUCTURED_DATA,
        raw_specs={"gpu": "RTX 4050", "ram": "16GB", "storage": "512GB", "screen_size": '15.6"'},
        gtin_ean="887654000111",
        minutes_ago_checked=4, history_seed_avg=61200, history_volatility=0.04,
    ),
    CatalogListing(
        product_key="laptop-xyz-4050-16-512", store_id="clickmart",
        title="XYZ Gaming Laptop (RTX4050, 16 GB RAM, 512 GB SSD) 15.6 inch",
        brand="Acer", current_price=59499, mrp=71999,
        availability=Availability.IN_STOCK, seller_name="ClickMart Retail",
        seller_rating=4.2, extraction_method=ExtractionMethod.CSS_SELECTOR,
        raw_specs={"gpu": "RTX 4050", "ram": "16GB", "storage": "512GB", "screen_size": '15.6"'},
        gtin_ean="887654000111",
        minutes_ago_checked=30, history_seed_avg=61200, history_volatility=0.04,
    ),
    CatalogListing(
        product_key="laptop-xyz-4050-16-512", store_id="shopnova",
        title="XYZ 15.6in RTX 4050 Gaming Laptop 16GB/512GB",
        brand="Acer", current_price=61999, mrp=71999,
        availability=Availability.IN_STOCK, seller_name="ShopNova Direct",
        seller_rating=4.0, extraction_method=ExtractionMethod.FALLBACK_TEXT,
        raw_specs={"gpu": "RTX 4050", "ram": "16GB", "storage": "512GB", "screen_size": '15.6"'},
        gtin_ean="887654000111",
        minutes_ago_checked=340, history_seed_avg=61200, history_volatility=0.04,
    ),
    # ---- Same laptop family but RTX 4060 — must NOT be treated as the RTX 4050 above ----
    CatalogListing(
        product_key="laptop-xyz-4060-16-512", store_id="clickmart",
        title="XYZ Gaming Laptop (RTX4060, 16 GB RAM, 512 GB SSD) 15.6 inch",
        brand="Acer", current_price=68999, mrp=79999,
        availability=Availability.IN_STOCK, seller_name="ClickMart Retail",
        seller_rating=4.2, extraction_method=ExtractionMethod.CSS_SELECTOR,
        raw_specs={"gpu": "RTX 4060", "ram": "16GB", "storage": "512GB", "screen_size": '15.6"'},
        gtin_ean="887654000222",
        minutes_ago_checked=30, history_seed_avg=70200, history_volatility=0.03,
    ),

    # ---- Fake-discount example: headphones "on sale" but not really ----
    CatalogListing(
        product_key="soundmax-h200-black", store_id="techbazaar",
        title="SoundMax H200 Wireless Headphones - Black",
        brand="SoundMax", current_price=4499, mrp=9999,
        availability=Availability.IN_STOCK, seller_name="TB Retail",
        seller_rating=4.1, extraction_method=ExtractionMethod.STRUCTURED_DATA,
        raw_specs={}, gtin_ean="811100000900",
        minutes_ago_checked=6, history_seed_avg=4350, history_volatility=0.02,
        # Note: current_price (4499) is *above* history_seed_avg (4350) -> fake-ish discount vs 55% MRP claim
    ),
    CatalogListing(
        product_key="soundmax-h200-black", store_id="shopnova",
        title="SoundMax H200 Headphones (Black)",
        brand="SoundMax", current_price=4599, mrp=9999,
        availability=Availability.IN_STOCK, seller_name="ShopNova Direct",
        seller_rating=4.0, extraction_method=ExtractionMethod.FALLBACK_TEXT,
        raw_specs={}, gtin_ean="811100000900",
        minutes_ago_checked=800, history_seed_avg=4350, history_volatility=0.02,
    ),

    # ---- Samsung 55" 4K TV, low/no history example (new listing) ----
    CatalogListing(
        product_key="samsung-crystal-55-4k", store_id="clickmart",
        title="Samsung 55 inch Crystal 4K UHD Smart TV",
        brand="Samsung", current_price=42990, mrp=64900,
        availability=Availability.IN_STOCK, seller_name="ClickMart Retail",
        seller_rating=4.5, extraction_method=ExtractionMethod.CSS_SELECTOR,
        raw_specs={"screen_size": '55"'}, gtin_ean="887909000555",
        minutes_ago_checked=20, history_seed_avg=None,  # no history yet
    ),
    CatalogListing(
        product_key="samsung-crystal-55-4k", store_id="techbazaar",
        title="Samsung 55\" Crystal UHD 4K TV",
        brand="Samsung", current_price=41990, mrp=61900,
        availability=Availability.OUT_OF_STOCK, seller_name="TB Retail",
        seller_rating=4.5, extraction_method=ExtractionMethod.STRUCTURED_DATA,
        raw_specs={"screen_size": '55"'}, gtin_ean="887909000555",
        minutes_ago_checked=50, history_seed_avg=None,
    ),

    # ---- Coding Laptop under 55k ----
    CatalogListing(
        product_key="laptop-hp-pavilion-15-55k", store_id="techbazaar",
        title="HP 15s Laptop Core i5 16GB RAM 512GB SSD 15.6 inch",
        brand="HP", current_price=48999, mrp=61999,
        availability=Availability.IN_STOCK, seller_name="TB Retail",
        seller_rating=4.5, extraction_method=ExtractionMethod.STRUCTURED_DATA,
        raw_specs={"cpu": "Core i5", "ram": "16GB", "storage": "512GB", "screen_size": '15.6"'},
        gtin_ean="887654000333",
        minutes_ago_checked=5, history_seed_avg=52000, history_volatility=0.03,
    ),
    CatalogListing(
        product_key="laptop-hp-pavilion-15-55k", store_id="clickmart",
        title="HP 15s 15.6 inch Laptop (Core i5, 16GB RAM, 512GB SSD)",
        brand="HP", current_price=49499, mrp=61999,
        availability=Availability.IN_STOCK, seller_name="ClickMart Retail",
        seller_rating=4.4, extraction_method=ExtractionMethod.CSS_SELECTOR,
        raw_specs={"cpu": "Core i5", "ram": "16GB", "storage": "512GB", "screen_size": '15.6"'},
        gtin_ean="887654000333",
        minutes_ago_checked=15, history_seed_avg=52000, history_volatility=0.03,
    ),

    # ---- Phone under 25k ----
    CatalogListing(
        product_key="samsung-galaxy-m34-5g", store_id="techbazaar",
        title="Samsung Galaxy M34 5G (128GB, 6GB RAM, 50MP Camera, 6000mAh Battery)",
        brand="Samsung", current_price=18999, mrp=24999,
        availability=Availability.IN_STOCK, seller_name="TB Retail",
        seller_rating=4.4, extraction_method=ExtractionMethod.STRUCTURED_DATA,
        raw_specs={"storage": "128GB", "ram": "6GB"},
        gtin_ean="887654000444",
        minutes_ago_checked=10, history_seed_avg=20000, history_volatility=0.03,
    ),
    CatalogListing(
        product_key="samsung-galaxy-m34-5g", store_id="clickmart",
        title="Samsung Galaxy M34 5G 128GB Black Smartphone with 6000mAh Battery",
        brand="Samsung", current_price=19499, mrp=24999,
        availability=Availability.IN_STOCK, seller_name="ClickMart Retail",
        seller_rating=4.3, extraction_method=ExtractionMethod.CSS_SELECTOR,
        raw_specs={"storage": "128GB", "ram": "6GB"},
        gtin_ean="887654000444",
        minutes_ago_checked=25, history_seed_avg=20000, history_volatility=0.03,
    ),

    # ---- Boy's shirt under 500 ----
    CatalogListing(
        product_key="boys-cotton-shirt-9-10y", store_id="techbazaar",
        title="Boys Cotton Casual Shirt 9-10 Years Black",
        brand="Hopscotch", current_price=399, mrp=799,
        availability=Availability.IN_STOCK, seller_name="TB Retail",
        seller_rating=4.2, extraction_method=ExtractionMethod.STRUCTURED_DATA,
        raw_specs={"color": "black", "size": "9-10 years"},
        gtin_ean="887654000555",
        minutes_ago_checked=8, history_seed_avg=450, history_volatility=0.02,
    ),
    CatalogListing(
        product_key="boys-cotton-shirt-9-10y", store_id="shopnova",
        title="Hopscotch Boys Regular Fit Shirt for 9-10 Year Old Boy (Black)",
        brand="Hopscotch", current_price=429, mrp=799,
        availability=Availability.IN_STOCK, seller_name="ShopNova Direct",
        seller_rating=4.1, extraction_method=ExtractionMethod.FALLBACK_TEXT,
        raw_specs={"color": "black", "size": "9-10 years"},
        gtin_ean="887654000555",
        minutes_ago_checked=50, history_seed_avg=450, history_volatility=0.02,
    ),
]


def generate_history(seed_avg: float, volatility: float, days: int = 90, seed_key: str = "") -> List[Dict]:
    """Bounded oscillation around `seed_avg` (not a compounding random walk,
    which would drift the average away from the intended center over 90
    points). A slow sine component simulates sale cycles; small per-point
    noise simulates day-to-day jitter."""
    rng = random.Random(seed_key)
    now = datetime.now(timezone.utc)
    points = []
    phase = rng.uniform(0, 6.28)
    for d in range(days, 0, -1):
        cycle = 0.5 * volatility * _sin(d / 14.0 + phase)
        noise = rng.uniform(-volatility, volatility) * 0.4
        price = seed_avg * (1 + cycle + noise)
        observed_at = now - timedelta(days=d, hours=rng.randint(0, 23))
        points.append({"price": round(max(1.0, price), 2), "observed_at": observed_at})
    return points


def _sin(x: float) -> float:
    import math

    return math.sin(x)


_GTIN_TO_SEED = {
    l.gtin_ean: (l.history_seed_avg, l.history_volatility, l.product_key)
    for l in CATALOG
    if l.gtin_ean and l.history_seed_avg is not None
}


def history_seed_for_gtin(gtin: Optional[str]):
    """Returns (seed_avg, volatility, product_key) or None if this product
    has no established price history (e.g. a newly-listed item)."""
    if not gtin:
        return None
    return _GTIN_TO_SEED.get(gtin)


def listings_for_query(keywords: List[str], store_id: str) -> List[CatalogListing]:
    """Very simple keyword-overlap 'search index' standing in for a real
    store's search endpoint / product listing page."""
    kw = {k.lower() for k in keywords if k}
    results = []
    for listing in CATALOG:
        if listing.store_id != store_id:
            continue
        haystack = (listing.title + " " + listing.brand + " " + " ".join(listing.raw_specs.values())).lower()
        if not kw or any(k in haystack for k in kw):
            results.append(listing)
    return results
