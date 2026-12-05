"""Phase 2 core PostgreSQL schema

Revision ID: 0001_phase2_core
Revises:
Create Date: 2026-12-04 22:50:00
"""
from __future__ import annotations

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

revision: str = "0001_phase2_core"
down_revision: Union[str, None] = None
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "stores",
        sa.Column("id", sa.String(64), primary_key=True),
        sa.Column("name", sa.String(128), nullable=False),
        sa.Column("tier", sa.Integer(), nullable=False, server_default="2"),
        sa.Column("source_type", sa.String(64), nullable=False, server_default="http"),
        sa.Column("enabled", sa.Boolean(), nullable=False, server_default=sa.true()),
        sa.Column("base_url", sa.String(512), nullable=False),
        sa.Column("compliance_notes", sa.Text(), nullable=True),
    )

    op.create_table(
        "products",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("variant_key", sa.String(255), nullable=False, unique=True),
        sa.Column("brand", sa.String(128), nullable=True),
        sa.Column("model", sa.String(255), nullable=True),
        sa.Column("category", sa.String(128), nullable=True),
        sa.Column("canonical_title", sa.String(512), nullable=False),
        sa.Column("normalized_specs", sa.JSON(), nullable=False),
        sa.Column("gtin_ean", sa.String(64), nullable=True),
        sa.Column("canonical_image", sa.String(1024), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index("ix_products_variant_key", "products", ["variant_key"])
    op.create_index("ix_products_brand", "products", ["brand"])
    op.create_index("ix_products_category", "products", ["category"])

    op.create_table(
        "store_listings",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("product_id", sa.Integer(), sa.ForeignKey("products.id", ondelete="SET NULL"), nullable=True),
        sa.Column("store_id", sa.String(64), sa.ForeignKey("stores.id", ondelete="CASCADE"), nullable=False),
        sa.Column("product_url", sa.String(1024), nullable=False),
        sa.Column("store_sku", sa.String(128), nullable=True),
        sa.Column("source_title", sa.String(512), nullable=False),
        sa.Column("seller_name", sa.String(255), nullable=True),
        sa.Column("seller_rating", sa.Float(), nullable=True),
        sa.Column("image_url", sa.String(1024), nullable=True),
        sa.Column("first_seen_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("last_seen_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("active", sa.Boolean(), nullable=False, server_default=sa.true()),
        sa.UniqueConstraint("store_id", "product_url", name="uq_listing_store_url"),
        sa.UniqueConstraint("store_id", "store_sku", name="uq_listing_store_sku"),
    )
    op.create_index("ix_store_listings_product_id", "store_listings", ["product_id"])
    op.create_index("ix_store_listings_store_id", "store_listings", ["store_id"])

    op.create_table(
        "raw_extractions",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("listing_id", sa.Integer(), sa.ForeignKey("store_listings.id", ondelete="SET NULL"), nullable=True),
        sa.Column("store_id", sa.String(64), nullable=False),
        sa.Column("raw_payload", sa.JSON(), nullable=False),
        sa.Column("http_status", sa.Integer(), nullable=True),
        sa.Column("captured_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("retention_until", sa.DateTime(timezone=True), nullable=True),
    )

    op.create_table(
        "price_observations",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("listing_id", sa.Integer(), sa.ForeignKey("store_listings.id", ondelete="CASCADE"), nullable=False),
        sa.Column("observed_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("price", sa.Float(), nullable=False),
        sa.Column("mrp", sa.Float(), nullable=True),
        sa.Column("currency", sa.String(8), nullable=False, server_default="INR"),
        sa.Column("availability", sa.String(32), nullable=False, server_default="in_stock"),
        sa.Column("extraction_method", sa.String(64), nullable=False, server_default="structured_data"),
        sa.Column("source_tier", sa.Integer(), nullable=False, server_default="2"),
        sa.Column("evidence_id", sa.Integer(), sa.ForeignKey("raw_extractions.id", ondelete="SET NULL"), nullable=True),
    )
    op.create_index("ix_price_obs_listing_time", "price_observations", ["listing_id", "observed_at"])

    op.create_table(
        "bank_offers",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("store_id", sa.String(64), sa.ForeignKey("stores.id", ondelete="CASCADE"), nullable=False),
        sa.Column("listing_id", sa.Integer(), sa.ForeignKey("store_listings.id", ondelete="CASCADE"), nullable=True),
        sa.Column("product_id", sa.Integer(), sa.ForeignKey("products.id", ondelete="CASCADE"), nullable=True),
        sa.Column("bank", sa.String(64), nullable=False),
        sa.Column("card_type", sa.String(32), nullable=False, server_default="credit"),
        sa.Column("network", sa.String(32), nullable=True),
        sa.Column("discount_type", sa.String(32), nullable=False),
        sa.Column("discount_value", sa.Float(), nullable=False),
        sa.Column("max_discount_cap", sa.Float(), nullable=True),
        sa.Column("min_transaction", sa.Float(), nullable=True),
        sa.Column("is_deterministic", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("terms_text", sa.Text(), nullable=False),
        sa.Column("valid_from", sa.DateTime(timezone=True), nullable=True),
        sa.Column("valid_to", sa.DateTime(timezone=True), nullable=True),
        sa.Column("source_url", sa.String(1024), nullable=True),
        sa.Column("source_tier", sa.Integer(), nullable=False, server_default="2"),
        sa.Column("observed_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("is_active", sa.Boolean(), nullable=False, server_default=sa.true()),
    )

    op.create_table(
        "discovery_tasks",
        sa.Column("id", sa.String(64), primary_key=True),
        sa.Column("query_hash", sa.String(64), nullable=False),
        sa.Column("raw_query", sa.String(512), nullable=False),
        sa.Column("normalized_query", sa.String(512), nullable=False),
        sa.Column("status", sa.String(32), nullable=False, server_default="pending"),
        sa.Column("requested_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("completed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("per_store_progress", sa.JSON(), nullable=False),
        sa.Column("result_counts", sa.JSON(), nullable=False),
        sa.Column("error_summary", sa.Text(), nullable=True),
    )

    op.create_table(
        "scrape_runs",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("job_type", sa.String(64), nullable=False),
        sa.Column("domain", sa.String(128), nullable=False),
        sa.Column("tier", sa.Integer(), nullable=False, server_default="2"),
        sa.Column("attempts", sa.Integer(), nullable=False, server_default="1"),
        sa.Column("status", sa.String(32), nullable=False),
        sa.Column("duration_ms", sa.Integer(), nullable=True),
        sa.Column("http_status", sa.Integer(), nullable=True),
        sa.Column("error_class", sa.String(128), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("finished_at", sa.DateTime(timezone=True), nullable=True),
    )

    op.create_table(
        "domain_state",
        sa.Column("domain", sa.String(128), primary_key=True),
        sa.Column("status", sa.String(32), nullable=False, server_default="CLOSED"),
        sa.Column("consecutive_restrictions", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("paused_until", sa.DateTime(timezone=True), nullable=True),
        sa.Column("last_restriction_reason", sa.String(255), nullable=True),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
    )

    op.create_table(
        "match_review_queue",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("listing_id", sa.Integer(), sa.ForeignKey("store_listings.id", ondelete="CASCADE"), nullable=False),
        sa.Column("candidate_product_id", sa.Integer(), sa.ForeignKey("products.id", ondelete="CASCADE"), nullable=False),
        sa.Column("confidence", sa.Float(), nullable=False),
        sa.Column("reason", sa.String(255), nullable=True),
        sa.Column("status", sa.String(32), nullable=False, server_default="pending"),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
    )

    op.create_table(
        "categories",
        sa.Column("slug", sa.String(64), primary_key=True),
        sa.Column("display_name", sa.String(128), nullable=False),
        sa.Column("icon", sa.String(32), nullable=True),
        sa.Column("queries_json", sa.JSON(), nullable=False),
    )

    op.create_table(
        "subscribers",
        sa.Column("chat_id", sa.String(64), primary_key=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
    )

    op.create_table(
        "telegram_users",
        sa.Column("chat_id", sa.String(64), primary_key=True),
        sa.Column("tier", sa.String(32), nullable=False, server_default="free"),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
    )

    op.create_table(
        "price_alerts",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("chat_id", sa.String(64), nullable=False),
        sa.Column("product_id", sa.Integer(), sa.ForeignKey("products.id", ondelete="CASCADE"), nullable=False),
        sa.Column("target_price", sa.Float(), nullable=False),
        sa.Column("active", sa.Boolean(), nullable=False, server_default=sa.true()),
        sa.Column("last_alerted_price", sa.Float(), nullable=True),
        sa.Column("last_alerted_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
    )

    op.create_table(
        "deal_alert_dedup",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("chat_id", sa.String(64), nullable=False),
        sa.Column("listing_id", sa.Integer(), sa.ForeignKey("store_listings.id", ondelete="CASCADE"), nullable=False),
        sa.Column("last_sent_price", sa.Float(), nullable=False),
        sa.Column("sent_at", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint("chat_id", "listing_id", name="uq_alert_dedup_chat_listing"),
    )


def downgrade() -> None:
    for tbl in (
        "deal_alert_dedup",
        "price_alerts",
        "telegram_users",
        "subscribers",
        "categories",
        "match_review_queue",
        "domain_state",
        "scrape_runs",
        "discovery_tasks",
        "bank_offers",
        "price_observations",
        "raw_extractions",
        "store_listings",
        "products",
        "stores",
    ):
        op.drop_table(tbl)
