"""
SQLAlchemy 2.x ORM Models for DealFinder PostgreSQL Schema (Phase 2).

All deals displayed on the site are derived from `store_listings` and
append-only `price_observations` — never independently authored.
"""
from __future__ import annotations

from datetime import datetime, timezone
from typing import Any, Dict, List, Optional

from sqlalchemy import (
    JSON,
    Boolean,
    DateTime,
    Float,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from .db_pg import Base


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


class Store(Base):
    __tablename__ = "stores"

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    name: Mapped[str] = mapped_column(String(128), nullable=False)
    tier: Mapped[int] = mapped_column(Integer, default=2, nullable=False)
    source_type: Mapped[str] = mapped_column(String(64), default="http", nullable=False)
    enabled: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    base_url: Mapped[str] = mapped_column(String(512), nullable=False)
    compliance_notes: Mapped[Optional[str]] = mapped_column(Text, nullable=True)


class Product(Base):
    __tablename__ = "products"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    variant_key: Mapped[str] = mapped_column(String(255), unique=True, nullable=False, index=True)
    brand: Mapped[Optional[str]] = mapped_column(String(128), nullable=True, index=True)
    model: Mapped[Optional[str]] = mapped_column(String(255), nullable=True, index=True)
    category: Mapped[Optional[str]] = mapped_column(String(128), nullable=True, index=True)
    canonical_title: Mapped[str] = mapped_column(String(512), nullable=False)
    normalized_specs: Mapped[Dict[str, Any]] = mapped_column(JSON, default=dict, nullable=False)
    gtin_ean: Mapped[Optional[str]] = mapped_column(String(64), nullable=True, index=True)
    canonical_image: Mapped[Optional[str]] = mapped_column(String(1024), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=_utcnow, onupdate=_utcnow, nullable=False
    )

    listings: Mapped[List["StoreListing"]] = relationship(back_populates="product")


class StoreListing(Base):
    __tablename__ = "store_listings"
    __table_args__ = (
        UniqueConstraint("store_id", "product_url", name="uq_listing_store_url"),
        UniqueConstraint("store_id", "store_sku", name="uq_listing_store_sku"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    product_id: Mapped[Optional[int]] = mapped_column(
        ForeignKey("products.id", ondelete="SET NULL"), nullable=True, index=True
    )
    store_id: Mapped[str] = mapped_column(
        ForeignKey("stores.id", ondelete="CASCADE"), nullable=False, index=True
    )
    product_url: Mapped[str] = mapped_column(String(1024), nullable=False)
    store_sku: Mapped[Optional[str]] = mapped_column(String(128), nullable=True)
    source_title: Mapped[str] = mapped_column(String(512), nullable=False)
    seller_name: Mapped[Optional[str]] = mapped_column(String(255), nullable=True)
    seller_rating: Mapped[Optional[float]] = mapped_column(Float, nullable=True)
    image_url: Mapped[Optional[str]] = mapped_column(String(1024), nullable=True)
    first_seen_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow, nullable=False)
    last_seen_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow, nullable=False)
    active: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)

    product: Mapped[Optional["Product"]] = relationship(back_populates="listings")
    observations: Mapped[List["PriceObservation"]] = relationship(back_populates="listing")


class RawExtraction(Base):
    __tablename__ = "raw_extractions"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    listing_id: Mapped[Optional[int]] = mapped_column(
        ForeignKey("store_listings.id", ondelete="SET NULL"), nullable=True, index=True
    )
    store_id: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    raw_payload: Mapped[Dict[str, Any]] = mapped_column(JSON, default=dict, nullable=False)
    http_status: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    captured_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow, nullable=False)
    retention_until: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True, index=True)


class PriceObservation(Base):
    """Append-only price observation per listing per scrape (never per user search)."""

    __tablename__ = "price_observations"
    __table_args__ = (
        Index("ix_price_obs_listing_time", "listing_id", "observed_at"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    listing_id: Mapped[int] = mapped_column(
        ForeignKey("store_listings.id", ondelete="CASCADE"), nullable=False
    )
    observed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow, nullable=False, index=True)
    price: Mapped[float] = mapped_column(Float, nullable=False)
    mrp: Mapped[Optional[float]] = mapped_column(Float, nullable=True)
    currency: Mapped[str] = mapped_column(String(8), default="INR", nullable=False)
    availability: Mapped[str] = mapped_column(String(32), default="in_stock", nullable=False)
    extraction_method: Mapped[str] = mapped_column(String(64), default="structured_data", nullable=False)
    source_tier: Mapped[int] = mapped_column(Integer, default=2, nullable=False)
    evidence_id: Mapped[Optional[int]] = mapped_column(
        ForeignKey("raw_extractions.id", ondelete="SET NULL"), nullable=True
    )

    listing: Mapped["StoreListing"] = relationship(back_populates="observations")


class BankOffer(Base):
    __tablename__ = "bank_offers"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    store_id: Mapped[str] = mapped_column(ForeignKey("stores.id", ondelete="CASCADE"), nullable=False, index=True)
    listing_id: Mapped[Optional[int]] = mapped_column(
        ForeignKey("store_listings.id", ondelete="CASCADE"), nullable=True, index=True
    )
    product_id: Mapped[Optional[int]] = mapped_column(
        ForeignKey("products.id", ondelete="CASCADE"), nullable=True, index=True
    )
    bank: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    card_type: Mapped[str] = mapped_column(String(32), default="credit", nullable=False)  # credit | debit | emi
    network: Mapped[Optional[str]] = mapped_column(String(32), nullable=True)
    discount_type: Mapped[str] = mapped_column(String(32), nullable=False)  # flat | percent | cashback | no_cost_emi
    discount_value: Mapped[float] = mapped_column(Float, nullable=False)
    max_discount_cap: Mapped[Optional[float]] = mapped_column(Float, nullable=True)
    min_transaction: Mapped[Optional[float]] = mapped_column(Float, nullable=True)
    is_deterministic: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    terms_text: Mapped[str] = mapped_column(Text, nullable=False)
    valid_from: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    valid_to: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True, index=True)
    source_url: Mapped[Optional[str]] = mapped_column(String(1024), nullable=True)
    source_tier: Mapped[int] = mapped_column(Integer, default=2, nullable=False)
    observed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow, nullable=False)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False, index=True)


class DiscoveryTask(Base):
    __tablename__ = "discovery_tasks"

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    query_hash: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    raw_query: Mapped[str] = mapped_column(String(512), nullable=False)
    normalized_query: Mapped[str] = mapped_column(String(512), nullable=False)
    status: Mapped[str] = mapped_column(String(32), default="pending", nullable=False, index=True)
    requested_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow, nullable=False)
    completed_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    per_store_progress: Mapped[Dict[str, Any]] = mapped_column(JSON, default=dict, nullable=False)
    result_counts: Mapped[Dict[str, Any]] = mapped_column(JSON, default=dict, nullable=False)
    error_summary: Mapped[Optional[str]] = mapped_column(Text, nullable=True)


class ScrapeRun(Base):
    __tablename__ = "scrape_runs"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    job_type: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    domain: Mapped[str] = mapped_column(String(128), nullable=False, index=True)
    tier: Mapped[int] = mapped_column(Integer, default=2, nullable=False)
    attempts: Mapped[int] = mapped_column(Integer, default=1, nullable=False)
    status: Mapped[str] = mapped_column(String(32), nullable=False, index=True)
    duration_ms: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    http_status: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    error_class: Mapped[Optional[str]] = mapped_column(String(128), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow, nullable=False)
    finished_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)


class DomainState(Base):
    __tablename__ = "domain_state"

    domain: Mapped[str] = mapped_column(String(128), primary_key=True)
    status: Mapped[str] = mapped_column(String(32), default="CLOSED", nullable=False)  # CLOSED | PAUSED | HALF_OPEN
    consecutive_restrictions: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    paused_until: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    last_restriction_reason: Mapped[Optional[str]] = mapped_column(String(255), nullable=True)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=_utcnow, onupdate=_utcnow, nullable=False
    )


class MatchReviewItem(Base):
    """Borderline product-to-listing matches queued for review instead of risky auto-merges."""

    __tablename__ = "match_review_queue"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    listing_id: Mapped[int] = mapped_column(
        ForeignKey("store_listings.id", ondelete="CASCADE"), nullable=False, index=True
    )
    candidate_product_id: Mapped[int] = mapped_column(
        ForeignKey("products.id", ondelete="CASCADE"), nullable=False, index=True
    )
    confidence: Mapped[float] = mapped_column(Float, nullable=False)
    reason: Mapped[Optional[str]] = mapped_column(String(255), nullable=True)
    status: Mapped[str] = mapped_column(String(32), default="pending", nullable=False, index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow, nullable=False)


class Category(Base):
    __tablename__ = "categories"

    slug: Mapped[str] = mapped_column(String(64), primary_key=True)
    display_name: Mapped[str] = mapped_column(String(128), nullable=False)
    icon: Mapped[Optional[str]] = mapped_column(String(32), nullable=True)
    queries_json: Mapped[List[str]] = mapped_column(JSON, default=list, nullable=False)


class Subscriber(Base):
    __tablename__ = "subscribers"

    chat_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow, nullable=False)


class TelegramUser(Base):
    __tablename__ = "telegram_users"

    chat_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    tier: Mapped[str] = mapped_column(String(32), default="free", nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow, nullable=False)


class PriceAlert(Base):
    __tablename__ = "price_alerts"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    chat_id: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    product_id: Mapped[int] = mapped_column(ForeignKey("products.id", ondelete="CASCADE"), nullable=False, index=True)
    target_price: Mapped[float] = mapped_column(Float, nullable=False)
    active: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    last_alerted_price: Mapped[Optional[float]] = mapped_column(Float, nullable=True)
    last_alerted_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow, nullable=False)


class DealAlertDedup(Base):
    __tablename__ = "deal_alert_dedup"
    __table_args__ = (UniqueConstraint("chat_id", "listing_id", name="uq_alert_dedup_chat_listing"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    chat_id: Mapped[str] = mapped_column(String(64), nullable=False)
    listing_id: Mapped[int] = mapped_column(ForeignKey("store_listings.id", ondelete="CASCADE"), nullable=False)
    last_sent_price: Mapped[float] = mapped_column(Float, nullable=False)
    sent_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow, nullable=False)
