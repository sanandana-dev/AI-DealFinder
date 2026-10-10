"""Shared seeding helpers for ULTRA integration/engine tests (not collected)."""
import uuid

from app import db
from app.ultra import store


def seed_product(
    variant_key=None,
    title="ULTRA Test Gaming Laptop Pro",
    brand="Asus",
    category="laptops",
    specs=None,
    deal_score=82.0,
):
    variant_key = variant_key or f"ultra-seed-{uuid.uuid4().hex[:10]}"
    pid = db.upsert_product(
        variant_key=variant_key,
        canonical_title=title,
        brand=brand,
        category=category,
        specs_dict=specs or {"ram": "16GB", "storage": "512GB SSD", "gpu": "RTX 4060"},
        deal_score=deal_score,
    )
    return pid, variant_key


def seed_offer(
    product_id,
    price,
    store_id=None,
    seller="Verified Seller Co.",
    seller_rating=4.5,
    mrp=None,
):
    store_id = store_id or f"ultra-store-{uuid.uuid4().hex[:8]}"
    url = f"https://example.com/ultra/{uuid.uuid4().hex[:10]}"
    offer_id = db.upsert_offer(
        product_id=product_id,
        store_id=store_id,
        store_name=store_id,
        url=url,
        current_price=price,
        mrp=mrp or (price * 1.3),
        seller_name=seller,
        seller_rating=seller_rating,
    )
    return offer_id


def seed_cost(offer_id, costs):
    return store.upsert_offer_costs(offer_id, costs)


def seed_policy(offer_id, policies):
    return store.upsert_offer_policies(offer_id, policies)


def cleanup(variant_keys, offer_ids, user_ids):
    """Remove seeded rows in FK-safe order."""
    for uid in user_ids:
        db.delete_user(uid)
    for offer_id in offer_ids:
        with db._lock:
            conn = db.get_conn()
            try:
                conn.execute("DELETE FROM offer_policies WHERE offer_id = ?", (offer_id,))
                conn.execute("DELETE FROM offer_costs WHERE offer_id = ?", (offer_id,))
                conn.execute("DELETE FROM ultra_cart_items WHERE offer_id = ?", (offer_id,))
                conn.execute("DELETE FROM offers WHERE offer_id = ?", (offer_id,))
                conn.commit()
            finally:
                conn.close()
    for vk in variant_keys:
        pid = db.upsert_product(variant_key=vk, canonical_title="__cleanup_marker__")
        with db._lock:
            conn = db.get_conn()
            try:
                conn.execute("DELETE FROM offers WHERE product_id = ?", (pid,))
                conn.execute("DELETE FROM products WHERE product_id = ?", (pid,))
                conn.commit()
            finally:
                conn.close()