"""
backend/tests/test_dataset_importer.py
Tests for streaming chunked multi-format dataset importer (CSV, JSONL, Parquet).
"""
import csv
import json
from pathlib import Path
import pytest
import pyarrow as pa
import pyarrow.parquet as pq

from app.services.dataset_importer import DatasetImporter, clean_price_val
from app import db


def test_clean_price_val():
    assert clean_price_val("₹1,499.00") == 1499.0
    assert clean_price_val("  59,999 ") == 59999.0
    assert clean_price_val(1299) == 1299.0
    assert clean_price_val("invalid") is None
    assert clean_price_val("-500") is None
    assert clean_price_val(0) is None
    assert clean_price_val(None) is None


def test_csv_streaming_import(tmp_path):
    csv_file = tmp_path / "products.csv"
    rows = [
        {
            "asin": "B0TEST001",
            "title": "Apple iPhone 15 (128 GB) - Black",
            "price": "69999",
            "listPrice": "79900",
            "categoryName": "Smartphones",
            "productURL": "https://amazon.in/dp/B0TEST001",
            "imgUrl": "https://m.media-amazon.com/images/I/71657TiFeHL._SX679_.jpg",
            "brand": "Apple",
        },
        {
            "asin": "B0TEST002",
            "title": "Samsung Galaxy S24 Ultra 5G (12GB RAM, 256GB Storage, Titanium Gray)",
            "price": "129999",
            "listPrice": "134999",
            "categoryName": "Smartphones",
            "productURL": "https://amazon.in/dp/B0TEST002",
            "imgUrl": "https://m.media-amazon.com/images/I/81njZjDqc6L._SX679_.jpg",
            "brand": "Samsung",
        },
    ]

    with open(csv_file, "w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=list(rows[0].keys()))
        writer.writeheader()
        writer.writerows(rows)

    importer = DatasetImporter()
    res = importer.import_file(str(csv_file), dataset_source="amazon_india_test")

    assert res["status"] == "COMPLETED"
    assert res["processed_rows"] == 2
    assert res["inserted_products"] == 2
    assert res["invalid_rows"] == 0

    # Verify database state
    conn = db.get_conn()
    try:
        prods = conn.execute("SELECT product_id, title, brand FROM products").fetchall()
        assert len(prods) == 2

        prices = conn.execute("SELECT current_selling_price, current_mrp FROM product_prices").fetchall()
        assert len(prices) == 2
        assert any(p[0] == 69999.0 for p in prices)

        hist = conn.execute("SELECT price, selling_price, mrp FROM price_history").fetchall()
        assert len(hist) == 2
    finally:
        conn.close()


def test_jsonl_streaming_import(tmp_path):
    jsonl_file = tmp_path / "flipkart_catalog.jsonl"
    rows = [
        {
            "pid": "FLIPKART001",
            "product_name": "Sony WH-1000XM5 Wireless Active Noise Cancelling Headphones",
            "discounted_price": 26990.0,
            "retail_price": 34990.0,
            "brand": "Sony",
            "product_category_tree": '["Audio >> Headphones >> Over Ear"]',
            "product_url": "https://flipkart.com/p/FLIPKART001",
            "image": "https://rukminim2.flixcart.com/image/832/832/test.jpg",
        },
        {
            "pid": "FLIPKART002",
            "product_name": "OnePlus Nord CE 4 (8GB RAM, 128GB Storage, Celadon Marble)",
            "discounted_price": 24999.0,
            "retail_price": 26999.0,
            "brand": "OnePlus",
            "product_category_tree": '["Mobiles >> Smartphones"]',
            "product_url": "https://flipkart.com/p/FLIPKART002",
            "image": "https://rukminim2.flixcart.com/image/832/832/test2.jpg",
        },
    ]

    with open(jsonl_file, "w", encoding="utf-8") as f:
        for r in rows:
            f.write(json.dumps(r) + "\n")

    importer = DatasetImporter()
    res = importer.import_file(str(jsonl_file), dataset_source="flipkart_test")

    assert res["status"] == "COMPLETED"
    assert res["processed_rows"] == 2
    assert res["inserted_products"] == 2
    assert res["invalid_rows"] == 0


def test_parquet_streaming_import(tmp_path):
    pq_file = tmp_path / "global_products.parquet"
    data = {
        "product_id": ["PL001", "PL002"],
        "name": [
            "Logitech MX Master 3S Wireless Performance Mouse",
            "Dell Inspiron 15 Laptop (16GB RAM, 512GB SSD, Intel Core i5)",
        ],
        "price": [8995.0, 52990.0],
        "brand": ["Logitech", "Dell"],
        "category": ["Computers & Accessories", "Laptops"],
        "offer_url": ["https://example.com/p1", "https://example.com/p2"],
        "image_url": ["https://example.com/p1.png", "https://example.com/p2.png"],
        "gtin": ["1234567890123", "9876543210987"],
        "observed_at": ["2026-10-01T10:00:00Z", "2026-10-02T12:00:00Z"],
    }
    table = pa.Table.from_pydict(data)
    pq.write_table(table, str(pq_file))

    importer = DatasetImporter()
    res = importer.import_file(str(pq_file), dataset_source="pricelists_test")

    assert res["status"] == "COMPLETED"
    assert res["processed_rows"] == 2
    assert res["inserted_products"] == 2


def test_malformed_and_invalid_rows(tmp_path):
    csv_file = tmp_path / "malformed.csv"
    rows = [
        # Missing title
        {"asin": "BAD01", "title": "", "price": "1000", "listPrice": "2000"},
        # Negative price
        {"asin": "BAD02", "title": "Faulty Product", "price": "-500", "listPrice": "1000"},
        # Zero price
        {"asin": "BAD03", "title": "Zero Product", "price": "0", "listPrice": "1000"},
        # Valid row
        {"asin": "GOOD01", "title": "Valid Awesome Gadget", "price": "1999", "listPrice": "2999"},
    ]

    with open(csv_file, "w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=["asin", "title", "price", "listPrice"])
        writer.writeheader()
        writer.writerows(rows)

    importer = DatasetImporter()
    res = importer.import_file(str(csv_file), dataset_source="amazon_malformed_test")

    assert res["status"] == "COMPLETED"
    assert res["processed_rows"] == 1
    assert res["invalid_rows"] == 3
    assert res["inserted_products"] == 1


def test_duplicate_and_update_prevention(tmp_path):
    csv_file = tmp_path / "test_dup.csv"
    rows = [
        {
            "asin": "DUP001",
            "title": "Apple iPad 10th Gen (64 GB, Wi-Fi, Blue)",
            "price": "34999",
            "listPrice": "39900",
        }
    ]

    with open(csv_file, "w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=list(rows[0].keys()))
        writer.writeheader()
        writer.writerows(rows)

    importer = DatasetImporter()
    # 1. First import
    res1 = importer.import_file(str(csv_file), dataset_source="amazon_dup_test")
    assert res1["inserted_products"] == 1
    assert res1["duplicate_rows"] == 0

    # 2. Re-import exact same price -> duplicate
    res2 = importer.import_file(str(csv_file), dataset_source="amazon_dup_test")
    assert res2["inserted_products"] == 0
    assert res2["duplicate_rows"] == 1

    # 3. Update price -> updated_products
    rows[0]["price"] = "32999"
    with open(csv_file, "w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=list(rows[0].keys()))
        writer.writeheader()
        writer.writerows(rows)

    res3 = importer.import_file(str(csv_file), dataset_source="amazon_dup_test")
    assert res3["inserted_products"] == 0
    assert res3["updated_products"] == 1


def test_dataset_statistics():
    importer = DatasetImporter()
    stats = importer.get_dataset_statistics()

    assert "total_products" in stats
    assert "real_products" in stats
    assert "synthetic_test_products" in stats
    assert "total_price_observations" in stats
    assert "total_active_listings" in stats
    assert "marketplaces" in stats
    assert "dataset_imports" in stats
    assert isinstance(stats["marketplaces"], list)

