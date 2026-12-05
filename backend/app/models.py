"""
Core data contracts for the deal search engine.

Every stage of the pipeline (adapters -> normalizer -> matcher -> scorer -> API)
speaks these types, so a store adapter written against real HTTP endpoints can
be dropped in without touching anything downstream.
"""
from __future__ import annotations

from datetime import datetime, timezone
from enum import Enum
import hashlib
from typing import Any, Dict, List, Optional

from pydantic import BaseModel, Field, model_validator


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


class StoreStatus(str, Enum):
    SUCCESS = "SUCCESS"
    BLOCKED = "BLOCKED"
    RATE_LIMITED = "RATE_LIMITED"
    CAPTCHA = "CAPTCHA"
    PARSER_ERROR = "PARSER_ERROR"
    NO_RESULTS = "NO_RESULTS"
    TIMEOUT = "TIMEOUT"
    NETWORK_ERROR = "NETWORK_ERROR"
    DISALLOWED = "DISALLOWED"


class Availability(str, Enum):
    IN_STOCK = "in_stock"
    OUT_OF_STOCK = "out_of_stock"
    PREORDER = "preorder"
    UNKNOWN = "unknown"


class ExtractionMethod(str, Enum):
    """How confident we are in *how* a field was pulled off the page.

    This literally determines part of the confidence score later, so a real
    adapter must report this honestly rather than always claiming the best tier.
    """
    STRUCTURED_DATA = "structured_data"      # JSON-LD / schema.org, microdata
    CSS_SELECTOR = "css_selector"             # stable selector, regex-verified
    FALLBACK_TEXT = "fallback_text"           # best-effort text scraping


class RawOffer(BaseModel):
    """What a store adapter hands back. Nothing here is assumed true yet —
    the normalizer and matcher are responsible for turning this into
    something the scoring engine can trust."""

    store_id: str
    store_name: str
    source_title: str
    url: str

    raw_price: Optional[float] = None
    price_basis: str = "unknown"  # "structured" | "currency_marked" | "unknown"
    mrp: Optional[float] = None
    currency: str = "INR"
    shipping_cost: Optional[float] = None
    shipping_status: str = "unknown"

    availability: Availability = Availability.UNKNOWN
    seller_name: Optional[str] = None
    seller_rating: Optional[float] = None
    rating: Optional[float] = None
    product_rating: Optional[float] = None
    review_count: Optional[int] = None

    brand: Optional[str] = None
    model: Optional[str] = None
    sku: Optional[str] = None
    gtin_ean: Optional[str] = None
    image_url: Optional[str] = None

    # Freeform attributes as scraped, pre-normalization (e.g. "128 GB", "16gb ram")
    raw_specs: Dict[str, str] = Field(default_factory=dict)

    extraction_method: ExtractionMethod = ExtractionMethod.FALLBACK_TEXT
    checked_at: datetime = Field(default_factory=utcnow)


class ScrapeResult(BaseModel):
    store_id: str
    status: StoreStatus
    offers: List[RawOffer] = Field(default_factory=list)
    error_message: Optional[str] = None
    response_time_ms: int = 0


class SourceResult(BaseModel):
    store_id: str
    store_name: str
    status: StoreStatus
    offers_count: int = 0
    response_ms: int = 0
    fetched_at: Optional[datetime] = None
    from_cache: bool = False
    error: Optional[str] = None


class NormalizedSpecs(BaseModel):
    """Attributes normalized into a canonical form. Two offers must agree on
    every field here (when both are known) before they're allowed to merge."""

    brand: Optional[str] = None
    model: Optional[str] = None
    storage: Optional[str] = None       # "128GB"
    storage_type: Optional[str] = None  # "SSD" | "HDD" | "eMMC" | "UFS" | "ROM"
    secondary_storage: Optional[str] = None
    secondary_storage_type: Optional[str] = None
    ram: Optional[str] = None           # "16GB"
    color: Optional[str] = None         # normalized color family
    color_raw: Optional[str] = None     # original marketing name, e.g. "Midnight"
    screen_size: Optional[str] = None   # '15.6"'
    gpu: Optional[str] = None           # "RTX 4050"
    cpu: Optional[str] = None
    condition: Optional[str] = None
    generation: Optional[str] = None
    bundle: Optional[str] = None
    product_type: Optional[str] = None
    gender: Optional[str] = None
    fashion_fit: Optional[str] = None
    fashion_style: Optional[str] = None
    fashion_size: Optional[str] = None
    fashion_age_min: Optional[int] = None
    fashion_age_max: Optional[int] = None

    spec_sources: Dict[str, str] = Field(default_factory=dict)
    variant_key_version: int = 2

    def variant_key(self) -> str:
        parts = [
            f"v{self.variant_key_version}",
            (self.brand or "").lower().strip(),
            (self.model or "").lower().strip(),
            (self.storage or "none").lower().strip(),
            (self.ram or "none").lower().strip(),
            (self.color or "none").lower().strip(),
            (self.gpu or "none").lower().strip(),
            (self.cpu or "none").lower().strip(),
            (self.screen_size or "none").lower().strip(),
            (self.generation or "none").lower().strip(),
            (self.bundle or "none").lower().strip(),
            (self.product_type or "none").lower().strip(),
            (self.gender or "none").lower().strip(),
            (self.fashion_size or "none").lower().strip(),
        ]
        return "|".join(parts)


class NormalizedOffer(BaseModel):
    offer_id: str
    store_id: str
    store_name: str
    url: str
    source_title: str

    price: float
    mrp: Optional[float] = None
    currency: str = "INR"
    shipping_cost: Optional[float] = None
    shipping_status: str = "unknown"
    final_price: float = 0.0

    availability: Availability
    seller_name: Optional[str] = None
    seller_rating: Optional[float] = None
    rating: Optional[float] = None
    product_rating: Optional[float] = None
    review_count: Optional[int] = None

    specs: NormalizedSpecs
    gtin_ean: Optional[str] = None
    sku: Optional[str] = None
    image_url: Optional[str] = None

    extraction_method: ExtractionMethod
    match_confidence: float = 0.0
    match_method: str = "unmatched"

    checked_at: datetime
    verified_discount_pct: Optional[float] = 0.0
    discount_pct: Optional[float] = 0.0


class PricePoint(BaseModel):
    price: float
    mrp: Optional[float] = None
    observed_at: datetime
    store_id: Optional[str] = None
    store_name: Optional[str] = None
    availability: str = "in_stock"
    seller_name: Optional[str] = None
    date: Optional[str] = None

    def model_post_init(self, __context: Any) -> None:
        if not self.date and self.observed_at:
            self.date = self.observed_at.strftime("%Y-%m-%d")


class HistoryStats(BaseModel):
    sufficient: bool = False
    days_of_data: int
    observed_days: Optional[int] = None
    observation_days: Optional[int] = None
    span_days: Optional[int] = None
    scope: Optional[str] = None
    avg_30d: Optional[float] = None
    avg_90d: Optional[float] = None
    low_90d: Optional[float] = None
    high_90d: Optional[float] = None
    median_90d: Optional[float] = None
    q1_90d: Optional[float] = None
    q3_90d: Optional[float] = None
    trend: str = "insufficient_data"   # "rising", "falling", "flat", "insufficient_data"
    std_90d: Optional[float] = None

    @model_validator(mode="before")
    @classmethod
    def _default_sufficient(cls, data: Any) -> Any:
        if isinstance(data, dict):
            if "sufficient" not in data or data["sufficient"] is None:
                days = data.get("days_of_data", 0)
                has_data = any(data.get(k) is not None for k in ("avg_30d", "low_90d", "avg_90d"))
                data["sufficient"] = bool(days >= 7 and has_data)
        return data

    # Multi-store and market-wide empirical metrics (Phase 5)
    store_stats: Dict[str, Dict[str, Any]] = Field(default_factory=dict)
    market_current_min: Optional[float] = None
    market_current_median: Optional[float] = None
    market_90d_min: Optional[float] = None
    market_90d_median: Optional[float] = None
    volatility: float = 0.0
    distinct_stores: int = 0


class FakeDiscountFlag(BaseModel):
    is_fake_discount: bool
    advertised_discount_pct: float
    real_discount_vs_30d_pct: Optional[float] = None
    warning_message: Optional[str] = None


class ConfidenceBreakdown(BaseModel):
    freshness_weight: float
    extraction_weight: float
    match_weight: float
    source_status_weight: float
    overall: float


class DealVerdict(str, Enum):
    EXCELLENT_DEAL = "EXCELLENT_DEAL"
    GOOD_DEAL = "GOOD_DEAL"
    FAIR_PRICE = "FAIR_PRICE"
    NOT_A_GREAT_DEAL = "NOT_A_GREAT_DEAL"
    INSUFFICIENT_DATA = "INSUFFICIENT_DATA"
    BUY = "BUY"
    WAIT = "WAIT"
    AVOID = "AVOID"


class DiscountStatus(str, Enum):
    REAL_DROP = "real_drop"
    GENUINE_CLEARANCE = "genuine_clearance"
    INFLATED_MRP = "inflated_mrp"
    UNVERIFIED = "unverified"
    STABLE = "stable"


class ScoredOffer(BaseModel):
    offer: NormalizedOffer
    history: HistoryStats
    fake_discount: FakeDiscountFlag
    confidence: ConfidenceBreakdown
    deal_score: Optional[float] = None
    verdict: DealVerdict
    explanation: str
    recommendation: Optional[str] = None
    confidence_level: Optional[str] = None
    confidence_score: Optional[float] = None
    subscores: Optional[Dict[str, Any]] = None
    evidence: Optional[Dict[str, Any]] = None
    summary_rationale: Optional[str] = None
    empirical_deal_score: Optional[int] = None
    requirement_match_score: Optional[float] = None
    use_case_fit_score: Optional[float] = None
    deal_quality_score: Optional[float] = None
    value_score: Optional[float] = None
    overall_value: Optional[float] = None
    data_confidence: Optional[str] = None
    discount_status: Optional[str] = None
    age_match: Optional[str] = None
    gender_match: Optional[str] = None
    price_explanation: Optional[Dict[str, Any]] = None
    hbpr_score: Optional[float] = None
    recommendation_badge: Optional[str] = None
    badge_label: Optional[str] = None
    attribution_text: Optional[str] = None
    hbpr_subscores: Optional[Dict[str, float]] = None

    def __getattr__(self, name: str) -> Any:
        # Delegate unknown attribute lookups to nested offer for backward compatibility
        offer = object.__getattribute__(self, "__dict__").get("offer")
        if offer is not None and hasattr(offer, name):
            return getattr(offer, name)
        raise AttributeError(f"'{type(self).__name__}' object has no attribute '{name}'")


class SpecRequirement(BaseModel):
    field: str
    op: str = "gte"  # "gte" | "lte" | "eq"
    value_canonical: Any  # e.g. 16 as int for GB
    mandatory: bool = True
    source: str = "query"  # "query" | "profile"


class VariantResult(BaseModel):
    variant_key: str
    product_id: Optional[str] = None
    canonical_title: str
    specs: NormalizedSpecs
    image_url: Optional[str] = None
    category: Optional[str] = None

    best_offer: ScoredOffer
    all_offers: List[ScoredOffer]

    total_offers: int
    sources_checked: int
    requirement_match_score: Optional[float] = None
    use_case_fit_score: Optional[float] = None
    deal_quality_score: Optional[float] = None
    value_score: Optional[float] = None
    overall_value: Optional[float] = None
    data_confidence: Optional[str] = None
    discount_status: Optional[str] = None
    unverified_fields: List[str] = Field(default_factory=list)
    eligibility: str = "QUALIFIED"


class ParsedIntent(BaseModel):
    model_config = {"protected_namespaces": ()}

    raw_query: str
    normalized_query: Optional[str] = None
    category: Optional[str] = None
    subcategory: Optional[str] = None
    sub_category: Optional[str] = None
    product_type: Optional[str] = None
    category_confidence: float = 1.0
    brand: Optional[str] = None
    model_terms: List[str] = Field(default_factory=list)
    gender: Optional[str] = None
    age_min: Optional[int] = None
    age_max: Optional[int] = None
    budget_min: Optional[float] = None
    budget_max: Optional[float] = None
    min_price: Optional[float] = None
    max_price: Optional[float] = None
    currency: str = "INR"
    size: Optional[str] = None
    color: Optional[str] = None
    material: Optional[str] = None
    network: Optional[str] = None
    clean_query: Optional[str] = None
    keywords: List[str] = Field(default_factory=list)
    constraints: Dict[str, Any] = Field(default_factory=dict)
    generated_store_queries: List[str] = Field(default_factory=list)

    required_specs: Dict[str, str] = Field(default_factory=dict)  # storage/ram/gpu/screen
    requirements: List[SpecRequirement] = Field(default_factory=list)
    excluded_brands: List[str] = Field(default_factory=list)
    excluded_product_types: List[str] = Field(default_factory=list)
    clean_search_query: Optional[str] = None
    parse_warnings: List[str] = Field(default_factory=list)
    ram_min_gb: Optional[int] = None
    storage_min_gb: Optional[int] = None
    storage_type: Optional[str] = None
    use_case: List[str] = Field(default_factory=list)

    requested_product_type: Optional[str] = None
    accessory_allowed: bool = False
    primary_requirement: Optional[str] = None
    secondary_requirements: List[str] = Field(default_factory=list)
    style: Optional[str] = None
    fit: Optional[str] = None
    garment_type: Optional[str] = None
    fashion_attributes: Dict[str, str] = Field(default_factory=dict)

    def canonical_cache_key(self) -> str:
        """Deterministic normalized intent hash key for caching equivalent searches."""
        parts = [
            str(self.category or "none").lower(),
            str(self.product_type or self.requested_product_type or "none").lower(),
            str(self.brand or "none").lower(),
            str(self.gender or "none").lower(),
            str(self.age_min) if self.age_min is not None else "none",
            str(self.age_max) if self.age_max is not None else "none",
            str(round(self.max_price, 2)) if self.max_price is not None else "none",
            str(round(self.min_price, 2)) if self.min_price is not None else "none",
            str(self.color or "none").lower(),
            str(self.material or "none").lower(),
            str(self.network or "none").lower(),
            str(self.ram_min_gb) if self.ram_min_gb is not None else "none",
            str(self.storage_min_gb) if self.storage_min_gb is not None else "none",
            str(self.storage_type or "none").lower(),
            ";".join(
                f"{k}={str(v).lower()}"
                for k, v in sorted((self.required_specs or {}).items())
            ) or "none",
            str(self.clean_query or self.raw_query or "").lower().strip(),
        ]
        return "search_intent:" + hashlib.sha256(":".join(parts).encode()).hexdigest()[:24]


class UnifiedProductOffer(BaseModel):
    store: str
    store_id: str
    price: float
    mrp: Optional[float] = None
    discount_percent: Optional[float] = None
    store_url: str
    affiliate_url: Optional[str] = None
    availability: str = "in_stock"
    seller_name: Optional[str] = None
    seller_rating: Optional[float] = None
    last_checked: str
    match_confidence: Optional[float] = None
    match_method: Optional[str] = None
    displayed_discount_pct: Optional[float] = None
    verified_discount_pct: Optional[float] = None
    verified_discount_basis: Optional[str] = None
    offer_id: Optional[str] = None
    retailer_name: Optional[str] = None
    currency: str = "INR"
    in_stock: bool = True
    verification_status: str = "CACHED"
    data_freshness: Optional[str] = None

    def model_post_init(self, __context: Any) -> None:
        if not self.retailer_name:
            self.retailer_name = self.store
        if self.availability:
            self.in_stock = (self.availability == "in_stock")


class UnifiedProductItem(BaseModel):
    title: str
    brand: Optional[str] = None
    model: Optional[str] = None
    variant_key: Optional[str] = None
    product_id: Optional[str] = None
    offer_id: Optional[str] = None
    image_url: Optional[str] = None
    price: float
    mrp: Optional[float] = None
    discount_percent: Optional[float] = None
    currency: str = "INR"
    store: str
    store_url: str
    availability: str = "in_stock"
    rating: Optional[float] = None
    reviews: Optional[int] = None
    deal_score: Optional[float] = None
    price_confidence: float = 0.0
    last_checked: str
    source: str
    stores_compared: int = 1
    best_price: float
    all_store_offers: List[UnifiedProductOffer] = Field(default_factory=list)
    recommendation: Optional[str] = "INSUFFICIENT_DATA"
    confidence_level: Optional[str] = "NONE"
    confidence_score: Optional[float] = 0.0
    subscores: Optional[Dict[str, Any]] = None
    evidence: Optional[Dict[str, Any]] = None
    summary_rationale: Optional[str] = None
    score_updated_at: Optional[str] = None
    match_confidence: Optional[float] = None
    match_method: Optional[str] = None
    displayed_discount_pct: Optional[float] = None
    verified_discount_pct: Optional[float] = None
    verified_discount_basis: Optional[str] = None
    cheapest_elsewhere_savings: Optional[float] = None
    cheapest_elsewhere_store: Optional[str] = None
    requirement_match_score: Optional[float] = None
    deal_quality_score: Optional[float] = None
    value_score: Optional[float] = None
    age_match: Optional[str] = None
    gender_match: Optional[str] = None
    price_explanation: Optional[Dict[str, Any]] = None
    hbpr_score: Optional[float] = None
    recommendation_badge: Optional[str] = None
    badge_label: Optional[str] = None
    attribution_text: Optional[str] = None
    hbpr_subscores: Optional[Dict[str, float]] = None


class SearchResponse(BaseModel):
    query: str
    status: str = "success"
    search_time_ms: int = 0
    stores_compared: int = 0
    best_price: Optional[float] = None
    products: List[UnifiedProductItem] = Field(default_factory=list)
    parsed_intent: ParsedIntent
    sources_checked: int
    sources_successful: int
    source_errors: List[str] = Field(default_factory=list)
    total_matches: int
    results: List[VariantResult]
    unverified_results: List[VariantResult] = Field(default_factory=list)
    excluded_summary: List[Dict[str, Any]] = Field(default_factory=list)
    top_result: Optional[VariantResult] = None
    warnings: List[str] = Field(default_factory=list)
    source_results: List[SourceResult] = Field(default_factory=list)
    cache_status: Optional[str] = None
    last_updated: Optional[str] = None
    canonical_query: Optional[str] = None
    discovery: Optional[Dict[str, Any]] = None
    data_freshness: Optional[str] = None


class VerifiedDiscount(BaseModel):
    displayed_discount_pct: Optional[float] = None
    verified_discount_pct: Optional[float] = None
    basis: str
    discount_tier: Optional[str] = None


class DealRecord(BaseModel):
    id: Optional[int] = None
    variant_key: str
    product_title: str
    brand: Optional[str] = None
    category: Optional[str] = None
    store_id: str
    store_name: str
    url: str
    affiliate_url: Optional[str] = None
    has_affiliate_link: bool = False
    current_price: float
    mrp: Optional[float] = None
    displayed_discount_pct: Optional[float] = None
    verified_discount_pct: Optional[float] = None
    deal_score: float
    confidence: float
    discount_tier: Optional[str] = None
    availability: str
    is_suspicious_discount: bool = False
    source: str
    image_url: Optional[str] = None
    first_seen_at: datetime = Field(default_factory=utcnow)
    last_seen_at: datetime = Field(default_factory=utcnow)
    telegram_sent: bool = False
    telegram_sent_at: Optional[datetime] = None
    recommendation: Optional[str] = None
    confidence_level: Optional[str] = None
    confidence_score: Optional[float] = None
    median_90d: Optional[float] = None
    min_90d: Optional[float] = None
    max_90d: Optional[float] = None
    q1_price: Optional[float] = None
    q3_price: Optional[float] = None
    historical_position_score: Optional[float] = None
    cross_store_score: Optional[float] = None
    reference_price_score: Optional[float] = None
    score_updated_at: Optional[str] = None


class SchedulerStatus(BaseModel):
    # Live runtime state (Task 8)
    scheduler_running: bool = False
    interval_seconds: int = 3600
    last_started_at: Optional[str] = None
    last_completed_at: Optional[str] = None
    last_success: Optional[bool] = None
    next_run_at: Optional[str] = None
    last_error: Optional[str] = None

    # Backwards-compatible fields
    enabled: bool = False
    interval_minutes: int = 60
    last_run: Optional[str] = None
    next_run: Optional[str] = None
    last_run_status: str = "never_run"  # "success" | "partial" | "failed" | "never_run"
    stores_checked: int = 0
    stores_successful: int = 0
    stores_failed: int = 0
    stores_rate_limited: int = 0
    deals_found: int = 0
    qualified_deals: int = 0
    telegram_sent: int = 0

    # 3-Tier Observability Fields
    plan_tier: str = "pro"
    products_checked: int = 0
    prices_updated: int = 0
    new_deals: int = 0
    failures: int = 0
    pro_interval_minutes: int = 60
    free_interval_hours: int = 24

    # Dedicated-worker heartbeat observability
    worker_online: bool = False
    status: str = "offline"  # "online" | "offline" | "scanning"
    worker_id: Optional[str] = None
    worker_pid: Optional[int] = None
    last_heartbeat_at: Optional[str] = None
    started_at: Optional[str] = None
    last_scan_started_at: Optional[str] = None
    last_scan_completed_at: Optional[str] = None
    last_scan_status: Optional[str] = None
    next_scan_at: Optional[str] = None
    timezone: str = "Asia/Kolkata"


class PricePrediction(BaseModel):
    model_config = {"protected_namespaces": ()}

    direction: str  # "buy_now" | "wait" | "avoid" | "insufficient_data"
    confidence: float
    reasoning: str
    current_price: Optional[float] = None
    forecast_7d_low: Optional[float] = None
    forecast_7d_high: Optional[float] = None
    forecast_14d_low: Optional[float] = None
    forecast_14d_high: Optional[float] = None
    trend: str = "insufficient_data"  # "rising" | "falling" | "flat" | "insufficient_data"
    volatility: float = 0.0
    forecast_confidence: str = "LOW"  # "HIGH" | "MEDIUM" | "LOW" | "UNAVAILABLE"
    model_version: str = "empirical-linear-v1"
    disclaimer: str = "This is a statistical estimate, not a guaranteed future price."


class HealthState(str, Enum):
    HEALTHY = "HEALTHY"
    DEGRADED = "DEGRADED"
    BLOCKED = "BLOCKED"
    DOWN = "DOWN"
    UNKNOWN = "UNKNOWN"


class SourceHealthDetail(BaseModel):
    store_id: str
    store_name: str
    total_requests: int = 0
    successful_requests: int = 0
    failed_requests: int = 0
    blocked_requests: int = 0
    captcha_responses: int = 0
    parser_errors: int = 0
    timeout_count: int = 0
    rate_limit_count: int = 0
    success_rate: float = 0.0
    parser_success_rate: float = 0.0
    average_latency_ms: float = 0.0
    last_successful_scan: Optional[str] = None
    last_failed_scan: Optional[str] = None
    current_health_status: HealthState = HealthState.UNKNOWN
    circuit_breaker_state: str = "CLOSED"
    is_paused: bool = False
    pause_until: Optional[str] = None
    pause_reason: Optional[str] = None
    last_error: Optional[str] = None


class CategoryInfo(BaseModel):
    slug: str
    display_name: str
    icon: str
    deal_count: int = 0
    last_updated: Optional[datetime] = None


class DealListItem(BaseModel):
    deal_id: int
    product_title: str
    brand: Optional[str] = None
    category: Optional[str] = None
    store_name: str
    url: str
    affiliate_url: Optional[str] = None
    current_price: float
    mrp: Optional[float] = None
    displayed_discount_pct: Optional[float] = None
    verified_discount_pct: Optional[float] = None
    deal_score: float
    discount_tier: Optional[str] = None
    availability: str
    is_suspicious_discount: bool
    image_url: Optional[str] = None
    last_seen_at: datetime
    recommendation: Optional[str] = None
    confidence_level: Optional[str] = None
    confidence_score: Optional[float] = None


class AdminDashboard(BaseModel):
    total_products: int
    total_offers: int
    deals_today: int
    deals_60pct_plus: int
    deals_70pct_plus: int
    deals_80pct_plus: int
    deals_90pct_plus: int
    active_stores: int
    paused_stores: int
    last_scan_at: Optional[str] = None
    next_scan_at: Optional[str] = None
    telegram_sent_today: int
    price_observations_today: int
    rejected_fake_discounts: int


class SourceHealthStatus(BaseModel):
    store_id: str
    store_name: Optional[str] = None
    is_paused: bool = False
    consecutive_failures: int = 0
    last_success_at: Optional[str] = None
    last_failure_at: Optional[str] = None


class VerificationStatus(str, Enum):
    LIVE_VERIFIED = "LIVE_VERIFIED"
    CACHED = "CACHED"
    STALE = "STALE"
    RATE_LIMITED = "RATE_LIMITED"
    UNAVAILABLE = "UNAVAILABLE"
    NOT_CHECKED = "NOT_CHECKED"


class PriceObservation(BaseModel):
    id: Optional[int] = None
    product_id: str
    retailer_name: str
    price: float
    currency: str = "INR"
    in_stock: bool = True
    source_type: str = "LIVE_SCRAPE"
    verification_status: str = "LIVE_VERIFIED"
    data_freshness: Optional[str] = None
    observed_at: str = Field(default_factory=lambda: datetime.now(timezone.utc).isoformat())


class RetailerCircuitState(BaseModel):
    retailer_name: str
    state: str = "CLOSED"  # CLOSED, OPEN, HALF_OPEN
    failure_count: int = 0
    cooldown_until: Optional[str] = None
    last_error_status: Optional[int] = None
    updated_at: Optional[str] = None


