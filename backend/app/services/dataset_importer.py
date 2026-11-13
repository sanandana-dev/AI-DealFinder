"""
services/dataset_importer.py
Streaming dataset import pipeline supporting CSV, JSONL, and Parquet.

Processes high-volume datasets in constant-memory streaming chunks of 2,000 rows,
normalizes marketplace schemas (Amazon India, Flipkart, Pricelists.org, Generic),
resolves variant fingerprints, and bulk-upserts into PostgreSQL/SQLite.
"""
from __future__ import annotations

import csv
import json
import logging
import math
import os
import re
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Dict, Generator, Iterable, List, Optional, Tuple

from .product_matcher import compute_variant_fingerprint_from_title, extract_variant_attributes
from .price_intelligence import price_intelligence_engine

logger = logging.getLogger("dealfinder.dataset_importer")

BATCH_SIZE = 2000


def clean_price_val(raw_val: Any) -> Optional[float]:
    """Clean monetary string or number into positive float."""
    if raw_val is None:
        return None
    if isinstance(raw_val, (int, float)):
        if math.isnan(raw_val) or raw_val <= 0:
            return None
        return float(raw_val)
    s = str(raw_val).strip()
    # Strip currency symbols, commas, non-breaking spaces
    s = re.sub(r'[₹$,€£\xa0\s]', '', s)
    if not s:
        return None
    try:
        val = float(s)
        return val if val > 0 else None
    except ValueError:
        return None


class DatasetImporter:
    """Streaming multi-format dataset ingestion service."""

    def __init__(self, db_conn_fn=None):
        if db_conn_fn is None:
            from .. import db
            self.get_conn = db.get_conn
        else:
            self.get_conn = db_conn_fn

    def get_marketplace_id(self, slug: str, conn: Any) -> int:
        """Fetch or create marketplace id by slug."""
        row = conn.execute("SELECT id FROM marketplaces WHERE slug = ?", (slug,)).fetchone()
        if row:
            return row[0]
        now_iso = datetime.now(timezone.utc).isoformat()
        conn.execute(
            """
            INSERT OR IGNORE INTO marketplaces (slug, name, base_url, country_code, default_currency, is_active, created_at)
            VALUES (?, ?, ?, 'IN', 'INR', 1, ?)
            """,
            (slug, slug.replace("-", " ").title(), f"https://{slug}.com", now_iso),
        )
        row = conn.execute("SELECT id FROM marketplaces WHERE slug = ?", (slug,)).fetchone()
        return row[0] if row else 1

    def create_import_record(
        self,
        filename: str,
        file_format: str,
        dataset_source: str,
        import_id: Optional[str] = None,
    ) -> str:
        """Create initial record in dataset_imports table."""
        imp_id = import_id or str(uuid.uuid4())
        now_iso = datetime.now(timezone.utc).isoformat()
        conn = self.get_conn()
        try:
            conn.execute(
                """
                INSERT INTO dataset_imports (
                    id, filename, file_format, dataset_source, status,
                    total_rows, processed_rows, inserted_products, updated_products,
                    duplicate_rows, invalid_rows, error_log, started_at
                )
                VALUES (?, ?, ?, ?, 'PROCESSING', 0, 0, 0, 0, 0, 0, '[]', ?)
                """,
                (imp_id, filename, file_format.upper(), dataset_source, now_iso),
            )
            conn.commit()
            return imp_id
        finally:
            conn.close()

    def update_import_progress(
        self,
        import_id: str,
        processed: int,
        inserted: int,
        updated: int,
        duplicates: int,
        invalid: int,
        errors: List[str],
        total: Optional[int] = None,
        status: Optional[str] = None,
    ) -> None:
        """Update dataset_imports record with streaming stats."""
        conn = self.get_conn()
        try:
            now_iso = datetime.now(timezone.utc).isoformat() if status in ("COMPLETED", "FAILED") else None
            sql = """
                UPDATE dataset_imports
                SET processed_rows = processed_rows + ?,
                    inserted_products = inserted_products + ?,
                    updated_products = updated_products + ?,
                    duplicate_rows = duplicate_rows + ?,
                    invalid_rows = invalid_rows + ?,
                    error_log = ?
            """
            params: List[Any] = [processed, inserted, updated, duplicates, invalid, json.dumps(errors[:100])]
            if total is not None:
                sql += ", total_rows = ?"
                params.append(total)
            if status is not None:
                sql += ", status = ?"
                params.append(status)
            if now_iso:
                sql += ", completed_at = ?"
                params.append(now_iso)
            sql += " WHERE id = ?"
            params.append(import_id)

            conn.execute(sql, params)
            conn.commit()
        except Exception as e:
            logger.warning("Failed to update dataset import progress: %s", e)
        finally:
            conn.close()

    def get_import_status(self, import_id: str) -> Optional[Dict[str, Any]]:
        """Retrieve live status of an import job."""
        conn = self.get_conn()
        try:
            row = conn.execute("SELECT * FROM dataset_imports WHERE id = ?", (import_id,)).fetchone()
            if not row:
                return None
            res = dict(row)
            if isinstance(res.get("error_log"), str):
                try:
                    res["error_log"] = json.loads(res["error_log"])
                except Exception:
                    pass
            return res
        finally:
            conn.close()

    def get_dataset_statistics(self) -> Dict[str, Any]:
        """Aggregate statistics across products, history, and marketplaces."""
        conn = self.get_conn()
        try:
            prod_row = conn.execute(
                """
                SELECT 
                    COUNT(*) as total_products,
                    SUM(CASE WHEN is_synthetic = 0 OR is_synthetic IS NULL THEN 1 ELSE 0 END) as real_products,
                    SUM(CASE WHEN is_synthetic = 1 THEN 1 ELSE 0 END) as synthetic_products
                FROM products
                """
            ).fetchone()

            hist_row = conn.execute("SELECT COUNT(*) FROM price_history").fetchone()
            prices_row = conn.execute("SELECT COUNT(*) FROM product_prices").fetchone()

            # Marketplace breakdown
            mkt_rows = conn.execute(
                """
                SELECT m.slug, m.name, COUNT(pp.id) as listing_count
                FROM marketplaces m
                LEFT JOIN product_prices pp ON pp.marketplace_id = m.id
                GROUP BY m.id
                ORDER BY listing_count DESC
                """
            ).fetchall()

            # Imports summary
            imp_row = conn.execute(
                """
                SELECT COUNT(*), SUM(processed_rows), SUM(invalid_rows), SUM(duplicate_rows)
                FROM dataset_imports
                """
            ).fetchone()

            last_obs = conn.execute("SELECT MAX(observed_at) FROM price_history").fetchone()

            return {
                "total_products": prod_row[0] if prod_row else 0,
                "real_products": prod_row[1] if prod_row else 0,
                "synthetic_test_products": prod_row[2] if prod_row else 0,
                "total_price_observations": hist_row[0] if hist_row else 0,
                "total_active_listings": prices_row[0] if prices_row else 0,
                "marketplaces": [
                    {"slug": r[0], "name": r[1], "count": r[2]} for r in mkt_rows
                ],
                "dataset_imports": {
                    "total_imports": imp_row[0] if imp_row else 0,
                    "total_rows_processed": imp_row[1] if imp_row and imp_row[1] else 0,
                    "total_invalid_rows": imp_row[2] if imp_row and imp_row[2] else 0,
                    "total_duplicate_rows": imp_row[3] if imp_row and imp_row[3] else 0,
                },
                "last_collection_time": last_obs[0] if last_obs and last_obs[0] else None,
            }
        finally:
            conn.close()

    # --- Streaming Readers ---

    def iter_csv(self, file_path: str, chunk_size: int = BATCH_SIZE) -> Generator[List[Dict[str, Any]], None, None]:
        """Streaming chunked reader for CSV files."""
        with open(file_path, mode="r", encoding="utf-8", errors="replace") as f:
            reader = csv.DictReader(f)
            batch: List[Dict[str, Any]] = []
            for row in reader:
                batch.append(row)
                if len(batch) >= chunk_size:
                    yield batch
                    batch = []
            if batch:
                yield batch

    def iter_jsonl(self, file_path: str, chunk_size: int = BATCH_SIZE) -> Generator[List[Dict[str, Any]], None, None]:
        """Streaming chunked reader for JSONL files."""
        with open(file_path, mode="r", encoding="utf-8", errors="replace") as f:
            batch: List[Dict[str, Any]] = []
            for line in f:
                line = line.strip()
                if not line:
                    continue
                try:
                    data = json.loads(line)
                    batch.append(data)
                except Exception:
                    continue
                if len(batch) >= chunk_size:
                    yield batch
                    batch = []
            if batch:
                yield batch

    def iter_parquet(self, file_path: str, chunk_size: int = BATCH_SIZE) -> Generator[List[Dict[str, Any]], None, None]:
        """Streaming chunked reader for Parquet files using pyarrow."""
        try:
            import pyarrow.parquet as pq
            parquet_file = pq.ParquetFile(file_path)
            for batch in parquet_file.iter_batches(batch_size=chunk_size):
                pydict = batch.to_pydict()
                # Transpose columnar dict into list of row dicts
                keys = list(pydict.keys())
                num_rows = len(pydict[keys[0]]) if keys else 0
                rows = [{k: pydict[k][i] for k in keys} for i in range(num_rows)]
                yield rows
        except Exception as e:
            logger.error("Failed to read parquet file %s: %s", file_path, e)
            raise

    # --- Adapter Transformers ---

    def normalize_row(self, raw_row: Dict[str, Any], dataset_source: str) -> Optional[Dict[str, Any]]:
        """Transform raw source row into canonical product offering DTO."""
        source_lower = dataset_source.lower()
        title: str = ""
        external_id: str = ""
        mrp_raw: Any = None
        price_raw: Any = None
        brand: str = ""
        category_path: str = ""
        product_url: str = ""
        image_url: str = ""
        gtin: str = ""
        marketplace_slug: str = "amazon-in"
        observed_at: str = datetime.now(timezone.utc).isoformat()

        if "amazon" in source_lower:
            marketplace_slug = "amazon-in"
            external_id = str(raw_row.get("asin") or raw_row.get("external_id") or "").strip()
            title = str(raw_row.get("title") or raw_row.get("name") or "").strip()
            price_raw = raw_row.get("price")
            mrp_raw = raw_row.get("listPrice") or raw_row.get("mrp")
            category_path = str(raw_row.get("categoryName") or raw_row.get("category") or "").strip()
            product_url = str(raw_row.get("productURL") or raw_row.get("url") or "").strip()
            image_url = str(raw_row.get("imgUrl") or raw_row.get("image_url") or "").strip()
            brand = str(raw_row.get("brand") or "").strip()

        elif "flipkart" in source_lower:
            marketplace_slug = "flipkart"
            external_id = str(raw_row.get("pid") or raw_row.get("uniq_id") or raw_row.get("external_id") or "").strip()
            title = str(raw_row.get("product_name") or raw_row.get("title") or "").strip()
            price_raw = raw_row.get("discounted_price") or raw_row.get("price")
            mrp_raw = raw_row.get("retail_price") or raw_row.get("mrp")
            brand = str(raw_row.get("brand") or "").strip()
            category_path = str(raw_row.get("product_category_tree") or raw_row.get("category") or "").strip()
            # Clean Flipkart category tree (e.g. ["Clothing >> Women's >>..."])
            if category_path.startswith("[") and category_path.endswith("]"):
                category_path = re.sub(r'[\[\]"\'\\]', '', category_path).replace(">>", ">").strip()
            product_url = str(raw_row.get("product_url") or raw_row.get("url") or "").strip()
            raw_img = raw_row.get("image") or raw_row.get("image_url")
            if raw_img and isinstance(raw_img, str):
                # If comma-separated or json array, take first
                if raw_img.startswith("["):
                    clean_imgs = re.findall(r'https?://[^\s",]+', raw_img)
                    image_url = clean_imgs[0] if clean_imgs else ""
                else:
                    image_url = raw_img.split(",")[0].strip()
            observed_at = str(raw_row.get("crawl_timestamp") or observed_at)

        elif "pricelists" in source_lower:
            marketplace_slug = "pricelists-global"
            external_id = str(raw_row.get("product_id") or raw_row.get("id") or "").strip()
            gtin = str(raw_row.get("gtin") or raw_row.get("ean") or "").strip()
            title = str(raw_row.get("name") or raw_row.get("title") or "").strip()
            price_raw = raw_row.get("price")
            brand = str(raw_row.get("brand") or "").strip()
            category_path = str(raw_row.get("category") or raw_row.get("category_id") or "").strip()
            product_url = str(raw_row.get("offer_url") or raw_row.get("url") or "").strip()
            image_url = str(raw_row.get("image_url") or "").strip()
            observed_at = str(raw_row.get("observed_at") or observed_at)

        else:
            # Generic format
            marketplace_slug = str(raw_row.get("marketplace_slug") or "amazon-in").strip().lower()
            external_id = str(raw_row.get("external_id") or raw_row.get("id") or "").strip()
            title = str(raw_row.get("title") or raw_row.get("name") or "").strip()
            price_raw = raw_row.get("selling_price") or raw_row.get("price")
            mrp_raw = raw_row.get("mrp")
            brand = str(raw_row.get("brand") or "").strip()
            category_path = str(raw_row.get("category_path") or raw_row.get("category") or "").strip()
            product_url = str(raw_row.get("product_url") or raw_row.get("url") or "").strip()
            image_url = str(raw_row.get("image_url") or "").strip()
            gtin = str(raw_row.get("gtin_ean") or raw_row.get("gtin") or "").strip()
            observed_at = str(raw_row.get("observed_at") or observed_at)

        if not title or len(title) < 2:
            return None

        selling_price = clean_price_val(price_raw)
        if selling_price is None or selling_price <= 0:
            return None

        mrp = clean_price_val(mrp_raw)
        data_quality_status = "VALID"
        if mrp is None:
            mrp = selling_price
            data_quality_status = "MRP_MISSING"
        elif mrp < selling_price:
            mrp = selling_price
            data_quality_status = "MRP_NORMALIZED"

        if not external_id:
            external_id = f"gen_{uuid.uuid4().hex[:12]}"

        # Compute variant fingerprint
        fp, attrs = compute_variant_fingerprint_from_title(title)
        resolved_brand = brand or attrs.get("brand") or ""

        # Normalize observed timestamp
        try:
            obs_dt = datetime.fromisoformat(observed_at.replace("Z", "+00:00"))
        except Exception:
            obs_dt = datetime.now(timezone.utc)
        obs_iso = obs_dt.isoformat()

        return {
            "marketplace_slug": marketplace_slug,
            "external_id": external_id,
            "title": title,
            "brand": resolved_brand.title() if resolved_brand else None,
            "category_path": category_path or "General",
            "gtin_ean": gtin if gtin else None,
            "variant_attributes": attrs,
            "variant_fingerprint": fp,
            "product_url": product_url or f"https://{marketplace_slug}.com/dp/{external_id}",
            "image_url": image_url or None,
            "selling_price": selling_price,
            "mrp": mrp,
            "data_quality_status": data_quality_status,
            "observed_at": obs_iso,
            "dataset_source": dataset_source,
            "is_synthetic": 1 if "synthetic" in source_lower else 0,
        }

    # --- Bulk Processing & Upsert Pipeline ---

    def ingest_batch(
        self,
        batch_rows: List[Dict[str, Any]],
        dataset_source: str,
        marketplace_id_cache: Dict[str, int],
        conn: Any,
    ) -> Tuple[int, int, int, int, List[str]]:
        """
        Upsert a normalized batch into products, product_prices, and price_history.
        
        Returns:
            (processed, inserted, updated, duplicates, errors)
        """
        inserted_count = 0
        updated_count = 0
        duplicate_count = 0
        invalid_count = 0
        errors: List[str] = []

        now_iso = datetime.now(timezone.utc).isoformat()

        # Group by variant_fingerprint or external_id
        for raw in batch_rows:
            try:
                item = self.normalize_row(raw, dataset_source)
                if not item:
                    invalid_count += 1
                    continue

                mkt_slug = item["marketplace_slug"]
                if mkt_slug not in marketplace_id_cache:
                    marketplace_id_cache[mkt_slug] = self.get_marketplace_id(mkt_slug, conn)
                mkt_id = marketplace_id_cache[mkt_slug]

                # 1. Product Entity resolution by variant_fingerprint or external_id
                fp = item["variant_fingerprint"]
                ext_id = item["external_id"]
                prod_row = conn.execute(
                    "SELECT product_id, variant_key FROM products WHERE variant_fingerprint = ?",
                    (fp,),
                ).fetchone()

                if prod_row:
                    product_id = prod_row[0]
                    variant_key = prod_row[1]
                else:
                    # Generate deterministic product_id from fingerprint
                    product_id = f"prod_{fp[:16]}"
                    variant_key = f"vk_{fp[:20]}"
                    conn.execute(
                        """
                        INSERT OR IGNORE INTO products (
                            product_id, variant_key, canonical_title, title, normalized_title,
                            brand, category, category_path, gtin_ean, variant_attributes,
                            variant_fingerprint, image_url, is_synthetic, data_quality_status,
                            first_seen_at, last_seen_at, created_at, updated_at
                        )
                        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                        """,
                        (
                            product_id,
                            variant_key,
                            item["title"],
                            item["title"],
                            item["title"].lower().strip(),
                            item["brand"],
                            item["category_path"].split(">")[0].strip() if ">" in item["category_path"] else item["category_path"],
                            item["category_path"],
                            item["gtin_ean"],
                            json.dumps(item["variant_attributes"]),
                            fp,
                            item["image_url"],
                            item["is_synthetic"],
                            item["data_quality_status"],
                            item["observed_at"],
                            item["observed_at"],
                            now_iso,
                            now_iso,
                        ),
                    )

                # 2. Product Price (Current Offer State) Upsert
                cur_price = conn.execute(
                    "SELECT id, current_selling_price FROM product_prices WHERE marketplace_id = ? AND external_id = ?",
                    (mkt_id, ext_id),
                ).fetchone()

                if cur_price:
                    product_price_id = cur_price[0]
                    old_price = cur_price[1]
                    if abs(old_price - item["selling_price"]) < 0.01:
                        duplicate_count += 1
                    else:
                        updated_count += 1

                    conn.execute(
                        """
                        UPDATE product_prices
                        SET product_id = ?,
                            current_mrp = ?,
                            current_selling_price = ?,
                            product_url = ?,
                            in_stock = 1,
                            last_observed_at = ?
                        WHERE id = ?
                        """,
                        (
                            product_id,
                            item["mrp"],
                            item["selling_price"],
                            item["product_url"],
                            item["observed_at"],
                            product_price_id,
                        ),
                    )
                else:
                    inserted_count += 1
                    cur_ins = conn.execute(
                        """
                        INSERT INTO product_prices (
                            product_id, marketplace_id, external_id, product_url,
                            currency, current_mrp, current_selling_price, in_stock,
                            dataset_source, last_observed_at, created_at
                        )
                        VALUES (?, ?, ?, ?, 'INR', ?, ?, 1, ?, ?, ?)
                        """,
                        (
                            product_id,
                            mkt_id,
                            ext_id,
                            item["product_url"],
                            item["mrp"],
                            item["selling_price"],
                            dataset_source,
                            item["observed_at"],
                            now_iso,
                        ),
                    )
                    product_price_id = cur_ins.lastrowid

                # 3. Append to price_history
                conn.execute(
                    """
                    INSERT OR IGNORE INTO price_history (
                        variant_key, store_id, price, selling_price, mrp,
                        observed_at, product_id, product_price_id, marketplace_id,
                        availability, in_stock, source_type, trusted
                    )
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 'in_stock', 1, ?, 1)
                    """,
                    (
                        variant_key,
                        mkt_slug,
                        item["selling_price"],
                        item["selling_price"],
                        item["mrp"],
                        item["observed_at"],
                        product_id,
                        product_price_id,
                        mkt_id,
                        dataset_source,
                    ),
                )

            except Exception as e:
                invalid_count += 1
                if len(errors) < 20:
                    errors.append(f"Row error: {str(e)[:150]}")

        return (
            len(batch_rows) - invalid_count,
            inserted_count,
            updated_count,
            duplicate_count,
            errors,
        )

    def import_file(
        self,
        file_path: str,
        dataset_source: str,
        limit_rows: Optional[int] = None,
        import_id: Optional[str] = None,
    ) -> Dict[str, Any]:
        """Import full or sliced file with progress tracking and low memory footprint."""
        path = Path(file_path)
        if not path.exists():
            raise FileNotFoundError(f"Dataset file not found: {file_path}")

        ext = path.suffix.lower()
        if ext == ".csv":
            file_format = "CSV"
            iterator = self.iter_csv(str(path))
        elif ext in (".jsonl", ".ndjson"):
            file_format = "JSONL"
            iterator = self.iter_jsonl(str(path))
        elif ext in (".parquet", ".pq"):
            file_format = "PARQUET"
            iterator = self.iter_parquet(str(path))
        else:
            raise ValueError(f"Unsupported file format '{ext}'. Must be CSV, JSONL, or Parquet.")

        imp_id = import_id or self.create_import_record(
            filename=path.name,
            file_format=file_format,
            dataset_source=dataset_source,
        )

        total_processed = 0
        total_inserted = 0
        total_updated = 0
        total_duplicates = 0
        total_invalid = 0
        all_errors: List[str] = []

        mkt_cache: Dict[str, int] = {}
        conn = self.get_conn()
        try:
            for batch in iterator:
                if limit_rows and total_processed >= limit_rows:
                    break

                proc, ins, upd, dup, errs = self.ingest_batch(
                    batch_rows=batch,
                    dataset_source=dataset_source,
                    marketplace_id_cache=mkt_cache,
                    conn=conn,
                )
                conn.commit()

                total_processed += proc
                total_inserted += ins
                total_updated += upd
                total_duplicates += dup
                total_invalid += (len(batch) - proc)
                all_errors.extend(errs)

                self.update_import_progress(
                    import_id=imp_id,
                    processed=proc,
                    inserted=ins,
                    updated=upd,
                    duplicates=dup,
                    invalid=len(batch) - proc,
                    errors=all_errors,
                )

            self.update_import_progress(
                import_id=imp_id,
                processed=0,
                inserted=0,
                updated=0,
                duplicates=0,
                invalid=0,
                errors=all_errors,
                status="COMPLETED",
            )
        except Exception as e:
            logger.error("Dataset import failed: %s", e)
            self.update_import_progress(
                import_id=imp_id,
                processed=0,
                inserted=0,
                updated=0,
                duplicates=0,
                invalid=0,
                errors=all_errors + [str(e)],
                status="FAILED",
            )
            raise
        finally:
            conn.close()

        return {
            "import_id": imp_id,
            "status": "COMPLETED",
            "processed_rows": total_processed,
            "inserted_products": total_inserted,
            "updated_products": total_updated,
            "duplicate_rows": total_duplicates,
            "invalid_rows": total_invalid,
            "errors": all_errors[:10],
        }


dataset_importer = DatasetImporter()

