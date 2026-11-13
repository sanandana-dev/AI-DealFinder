"""
Comparison Service Pydantic Data Contracts & Schemas.
Every nullable field contains a machine-readable reason code.
"""

from __future__ import annotations

from datetime import datetime
from enum import Enum
from typing import Any, Dict, List, Optional
from pydantic import BaseModel, Field


class VerdictState(str, Enum):
    WINNER = "winner"
    TOO_CLOSE_TO_CALL = "too_close_to_call"
    INSUFFICIENT_DATA = "insufficient_data"


class ConfidenceLevel(str, Enum):
    HIGH = "high"
    MEDIUM = "medium"
    LOW = "low"


class MarginalValueBand(str, Enum):
    CLEARLY_WORTH_IT = "clearly_worth_it"
    MARGINAL = "marginal"
    NOT_WORTH_IT = "not_worth_it"
    CANNOT_ASSESS = "cannot_assess"


class NullableValue(BaseModel):
    value: Optional[Any] = None
    reason: Optional[str] = None  # e.g. "not_collected", "insufficient_history", "conflicting_sources"


class StoreOfferLadderItem(BaseModel):
    store_id: str
    store_name: str
    price: float
    mrp: Optional[float] = None
    url: str
    availability: str = "in_stock"
    seller_name: Optional[str] = None
    seller_rating: Optional[float] = None
    product_rating: Optional[float] = None
    product_rating_count: Optional[int] = None


class ProductComparisonSummary(BaseModel):
    product_id: str
    variant_key: str
    title: str
    brand: Optional[str] = None
    category: str
    image_url: Optional[str] = None
    in_stock: bool = True
    best_offer: Optional[StoreOfferLadderItem] = None
    all_store_offers: List[StoreOfferLadderItem] = Field(default_factory=list)
    price_intel: Optional[Any] = None
    review_intel: Optional[Any] = None
    seller_intel: Optional[Any] = None
    spec_score: Optional[float] = None
    composite_score: Optional[float] = None
    is_winner: Optional[bool] = None


class PriceWindowStats(BaseModel):
    available: bool
    reason: Optional[str] = None
    avg: Optional[float] = None
    low: Optional[float] = None
    high: Optional[float] = None
    median: Optional[float] = None


class ProductPriceIntel(BaseModel):
    current_price: float
    displayed_mrp: Optional[float] = None
    displayed_discount_pct: Optional[float] = None
    verified_discount_pct: Optional[float] = None
    is_fake_discount: bool = False
    fake_discount_reason: Optional[str] = None
    history_days_available: int = 0
    span_start: Optional[str] = None
    span_end: Optional[str] = None
    lowest_recorded: Optional[float] = None
    highest_recorded: Optional[float] = None
    average_recorded: Optional[float] = None
    windows: Dict[str, PriceWindowStats] = Field(default_factory=dict)  # "30d", "90d", "180d"


class AlignedPricePoint(BaseModel):
    date: str
    prices: Dict[str, Optional[float]] = Field(default_factory=dict)  # variant_key -> price


class PriceComparisonBlock(BaseModel):
    date_aligned_series: List[AlignedPricePoint] = Field(default_factory=list)
    stats_per_product: Dict[str, ProductPriceIntel] = Field(default_factory=dict)
    history_days_available_min: int = 0
    history_days_available_max: int = 0


class SpecRowItem(BaseModel):
    key: str
    label: str
    group: str
    unit: Optional[str] = None
    direction: str = "none"  # "higher_better" | "lower_better" | "none"
    importance: str = "core"  # "core" | "secondary"
    values: List[Optional[str]] = Field(default_factory=list)
    raw_values: List[Optional[Any]] = Field(default_factory=list)
    winner_index: Optional[int] = None
    is_difference: bool = False
    has_conflict: bool = False
    missing_indices: List[int] = Field(default_factory=list)
    why_it_matters: Optional[str] = None


class SpecGroupBlock(BaseModel):
    group_name: str
    rows: List[SpecRowItem] = Field(default_factory=list)


class SpecsComparisonBlock(BaseModel):
    groups: List[SpecGroupBlock] = Field(default_factory=list)
    rows: List[SpecRowItem] = Field(default_factory=list)
    coverages: List[float] = Field(default_factory=list)


class ProductSubScores(BaseModel):
    price_value: NullableValue
    spec: NullableValue
    review: NullableValue
    seller: NullableValue
    availability_freshness: NullableValue


class ProductScoreDetail(BaseModel):
    sub_scores: ProductSubScores
    weights_used: Dict[str, float]
    data_coverage: float
    overall: float
    confidence: ConfidenceLevel
    confidence_score: float


class ScoresBlock(BaseModel):
    per_product: Dict[str, ProductScoreDetail]
    not_like_for_like: bool = False


class VerdictBlock(BaseModel):
    state: VerdictState
    winner_key: Optional[str] = None
    winner_index: Optional[int] = None
    margin: float = 0.0
    reasons: List[str] = Field(default_factory=list)
    headline: str
    subtitle: str


class DifferenceItem(BaseModel):
    type: str  # "spec" | "price" | "discount" | "rating"
    title: str
    summary: str
    advantage_index: Optional[int] = None
    advantage_key: Optional[str] = None
    badge: str
    why_it_matters: Optional[str] = None


class MarginalValueBlock(BaseModel):
    evaluated: bool = False
    band: MarginalValueBand = MarginalValueBand.CANNOT_ASSESS
    cheaper_key: Optional[str] = None
    pricier_key: Optional[str] = None
    extra_cost: Optional[float] = None
    extra_score: Optional[float] = None
    points_per_1000_inr: Optional[float] = None
    explanation: str
    tangible_upgrades: List[str] = Field(default_factory=list)


class PersonaPick(BaseModel):
    persona_id: str
    persona_name: str
    description: str
    recommended_key: str
    recommended_index: int
    recommended_title: str
    score: float
    rationale: str
    weights_used: Dict[str, float]


class DataGapItem(BaseModel):
    product_key: str
    product_title: str
    missing_fields: List[str] = Field(default_factory=list)
    impact: str


class ComparisonResponse(BaseModel):
    success: bool = True
    profile_version: str = "1.0"
    generated_at: str
    category: str
    cross_category_warning: Optional[str] = None
    products: List[ProductComparisonSummary] = Field(default_factory=list)
    price: Optional[PriceComparisonBlock] = None
    specs: Optional[SpecsComparisonBlock] = None
    spec_table: Optional[Dict[str, Any]] = None
    scores: Optional[ScoresBlock] = None
    scoring: Optional[Any] = None
    verdict: Optional[VerdictBlock] = None
    differences: List[DifferenceItem] = Field(default_factory=list)
    key_differences: List[DifferenceItem] = Field(default_factory=list)
    marginal_value: Optional[MarginalValueBlock] = None
    personas: List[PersonaPick] = Field(default_factory=list)
    data_gaps: List[DataGapItem] = Field(default_factory=list)
    error: Optional[str] = None
    per_key_errors: List[Dict[str, str]] = Field(default_factory=list)

    def __getitem__(self, item: str) -> Any:
        return getattr(self, item)

    def get(self, item: str, default: Any = None) -> Any:
        return getattr(self, item, default)

    def __contains__(self, item: str) -> bool:
        return hasattr(self, item) and getattr(self, item) is not None

