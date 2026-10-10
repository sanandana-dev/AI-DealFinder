"""
Data models and contracts for the Ask DealFinder service.
Defines rich structured schema supporting AI synthesis and deterministic fallbacks.
"""
from __future__ import annotations

from datetime import datetime, timezone
import hashlib
from typing import Any, Dict, List, Optional
from pydantic import BaseModel, Field


def utcnow_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


class ShoppingRequirements(BaseModel):
    """Extracted shopping intent, constraints, and criteria from natural language."""
    intent: str = "purchase"
    product_type: str = "general"
    category: Optional[str] = None
    sub_category: Optional[str] = None
    category_confidence: float = 1.0
    gender: Optional[str] = None
    fit: Optional[str] = None
    style: Optional[str] = None
    color: Optional[str] = None
    budget_max: Optional[float] = None
    budget_min: Optional[float] = None
    currency: str = "INR"
    primary_requirement: Optional[str] = None
    requirements: Dict[str, Any] = Field(default_factory=dict)
    required_specs: Dict[str, str] = Field(default_factory=dict)
    ram_min_gb: Optional[int] = None
    storage_min_gb: Optional[int] = None
    storage_type: Optional[str] = None
    use_case: List[str] = Field(default_factory=list)
    preferences: List[str] = Field(default_factory=list)
    brand_preferences: List[str] = Field(default_factory=list)
    priority_weights: Dict[str, str] = Field(default_factory=dict)  # e.g. {"gaming": "high", "coding": "medium"}
    priority_order: List[str] = Field(default_factory=list)
    removed_constraints: List[str] = Field(default_factory=list)
    accessory_allowed: bool = False
    explicit_accessory_filter: Optional[bool] = None
    excluded_product_types: List[str] = Field(default_factory=list)
    clean_search_query: str = ""


class ShoppingGoal(BaseModel):
    """Structured user buying goal derived strictly from request without hallucinations."""
    category: str
    product_type: str
    main_use: str = ""
    use_cases: List[str] = Field(default_factory=list)
    budget: Optional[float] = None
    budget_display: str = "Not specified"
    priorities: List[str] = Field(default_factory=list)
    constraints: List[str] = Field(default_factory=list)
    preferences: List[str] = Field(default_factory=list)


class DealTruthAnalysis(BaseModel):
    """Truth verification layer examining listed MRP, current pricing, discount legitimacy, and history."""
    current_price: float
    listed_price: Optional[float] = None
    historical_price: Optional[float] = None
    displayed_discount: Optional[float] = None
    status: str = "INSUFFICIENT DATA"  # "VERIFIED" | "LIKELY GENUINE" | "SUSPICIOUS" | "INSUFFICIENT DATA"
    status_label: str = "Insufficient verified data"
    deal_confidence: int = 50
    confidence_score: Optional[int] = None
    listed_mrp: Optional[float] = None
    is_suspicious_mrp: bool = False
    warning: Optional[str] = None
    explanation: str = ""

    def model_post_init(self, __context: Any) -> None:
        if self.confidence_score is None:
            self.confidence_score = self.deal_confidence
        if self.listed_mrp is None:
            self.listed_mrp = self.listed_price



class RequirementFitCheck(BaseModel):
    label: str
    status: str  # "STRONG FIT" | "VERIFIED" | "NOT VERIFIED" | "WITHIN BUDGET" | "LIMITATION"
    verified: bool
    detail: str = ""


class RequirementFitAnalysis(BaseModel):
    score: int  # 0 to 100
    checks: List[RequirementFitCheck] = Field(default_factory=list)
    main_limitation: Optional[str] = None
    explanation: str = ""


class WinnerPick(BaseModel):
    archetype: str  # "BEST FOR YOU" | "BEST BUDGET PICK" | "BEST DEAL" | "BEST VALUE" | "BEST PERFORMANCE"
    badge: str
    product_id: str
    name: str
    price: float
    store: str
    url: str
    image_url: Optional[str] = None
    reason: str
    score: Optional[float] = None


class WinnerArchetypes(BaseModel):
    best_for_you: Optional[WinnerPick] = None
    best_budget: Optional[WinnerPick] = None
    best_deal: Optional[WinnerPick] = None
    best_value: Optional[WinnerPick] = None
    best_performance: Optional[WinnerPick] = None

    @property
    def best_budget_pick(self) -> Optional[WinnerPick]:
        return self.best_budget


class TradeOffItem(BaseModel):
    gains: List[str] = Field(default_factory=list)
    sacrifices: List[str] = Field(default_factory=list)
    cost_difference: float = 0.0
    comparison_product_name: str = ""
    comparison_product_price: float = 0.0
    why_it_matters: str = ""
    decision: str = ""


class TradeOffAnalysis(BaseModel):
    summary: str
    vs_cheapest: Optional[TradeOffItem] = None
    vs_alternative: Optional[TradeOffItem] = None


class GuardianCheck(BaseModel):
    item: str
    verified: bool
    status_text: str


class BuyerGuardian(BaseModel):
    buying_confidence: int  # 0 to 100
    checks: List[GuardianCheck] = Field(default_factory=list)
    verdict: str = ""


class RecommendationChallenge(BaseModel):
    can_beat: bool = False
    current_product_name: str
    current_product_price: float
    challenger_product_id: Optional[str] = None
    challenger_product_name: str
    challenger_product_price: float
    price_difference: float
    gains: List[str] = Field(default_factory=list)
    sacrifices: List[str] = Field(default_factory=list)
    decision: str
    explanation: str


class BudgetTier(BaseModel):
    tier_name: str
    price: float
    product_name: str
    capability: str


class BudgetOptimizer(BaseModel):
    stated_budget: Optional[float] = None
    tiers: List[BudgetTier] = Field(default_factory=list)
    question: str = ""
    recommendation: str = ""


class DecisionMeter(BaseModel):
    product_fit_score: int       # 0 - 100
    deal_quality_score: int      # 0 - 100
    value_score: int             # 0 - 100
    data_confidence_score: int   # 0 - 100
    verdict: str                 # "BUY NOW" | "CONSIDER BUYING" | "CONSIDER WAITING" | "CONSIDER ALTERNATIVE" | "AVOID"
    verdict_badge: str           # "🟢 BUY NOW" | "🟡 CONSIDER BUYING" | "🟠 CONSIDER WAITING" | "🔵 CONSIDER ALTERNATIVE" | "🔴 AVOID"
    why: str


class WhatChangedDelta(BaseModel):
    has_changes: bool = False
    before: Dict[str, Any] = Field(default_factory=dict)
    after: Dict[str, Any] = Field(default_factory=dict)
    changed: List[str] = Field(default_factory=list)
    unchanged: List[str] = Field(default_factory=list)


class ConversationState(BaseModel):
    """Structured, persistent conversation state for multi-turn shopping context."""
    conversation_id: str
    turn_number: int = 1
    current_intent: str = "purchase"
    category: Optional[str] = None
    subcategory: Optional[str] = None
    budget_min: Optional[float] = None
    budget_max: Optional[float] = None
    currency: str = "INR"
    required_specs: Dict[str, Any] = Field(default_factory=dict)
    use_cases: List[str] = Field(default_factory=list)
    preferred_brands: List[str] = Field(default_factory=list)
    excluded_brands: List[str] = Field(default_factory=list)
    priority_order: List[str] = Field(default_factory=list)
    explicit_requirements: List[str] = Field(default_factory=list)
    current_products: List[Dict[str, Any]] = Field(default_factory=list)
    current_product_ids: List[str] = Field(default_factory=list)
    current_recommendation: Optional[Dict[str, Any]] = None
    current_recommendation_id: Optional[str] = None
    current_product_index_map: Dict[str, str] = Field(default_factory=dict)
    product_index_map: Dict[str, str] = Field(default_factory=dict)
    previous_query: Optional[str] = None
    current_query: str = ""
    filters: Dict[str, Any] = Field(default_factory=dict)
    active_filters: Dict[str, Any] = Field(default_factory=dict)
    sort: Optional[str] = None
    active_sort: Optional[str] = None
    previous_answer: Optional[str] = None
    conversation_history: List[Dict[str, Any]] = Field(default_factory=list)


class NormalizedProduct(BaseModel):
    """Common product structure for AI consumption and frontend display."""
    id: str = ""
    name: str
    brand: Optional[str] = None
    category: Optional[str] = None
    product_type: Optional[str] = None
    is_accessory: bool = False
    price: float
    currency: str = "INR"
    original_price: Optional[float] = None
    discount_percent: Optional[float] = None
    store: str
    url: str
    image_url: Optional[str] = None
    rating: Optional[float] = None
    review_count: Optional[int] = None
    availability: Optional[str] = None
    specifications: Dict[str, Any] = Field(default_factory=dict)
    source: str = "search"
    scraped_at: str = Field(default_factory=utcnow_iso)
    deal_score: Optional[float] = None
    variant_key: Optional[str] = None
    requirement_match_score: Optional[float] = None
    deal_quality_score: Optional[float] = None
    value_score: Optional[float] = None
    final_score: Optional[float] = None
    feature_scores: Dict[str, Any] = Field(default_factory=dict)
    use_case_scores: Dict[str, float] = Field(default_factory=dict)
    why_selected: Optional[str] = None
    why_recommended: Optional[str] = None
    why_not_cheapest: Optional[str] = None
    what_you_get: List[str] = Field(default_factory=list)
    what_you_sacrifice: List[str] = Field(default_factory=list)
    budget_utilization: Optional[Dict[str, Any]] = None
    display_index: Optional[int] = None
    deal_truth: Optional[DealTruthAnalysis] = None
    requirement_fit: Optional[RequirementFitAnalysis] = None
    buyer_guardian: Optional[BuyerGuardian] = None
    # Mandatory-requirement verdict (deterministic, produced by the ranker).
    is_match: Optional[bool] = None
    match_status: Optional[str] = None  # "MATCH" | "VIOLATION" | "BELOW_THRESHOLD"
    requirement_evaluation: Optional[Dict[str, Any]] = None

    def model_post_init(self, __context: Any) -> None:
        if not self.id:
            seed = f"{self.store}|{self.name}|{self.url}"
            self.id = f"prod_{hashlib.sha256(seed.encode('utf-8')).hexdigest()[:10]}"



class AIAnalysisResult(BaseModel):
    """Structured response contract generated by the AI Gateway or deterministic fallback."""
    summary: str = ""
    best_match: Any = ""  # string title or Dict[str, Any]
    recommendation: Optional[Dict[str, Any]] = None
    buy_now: Any = Field(default_factory=list)  # list of strings or Dict with show/reason
    consider_waiting: Optional[Dict[str, Any]] = None
    wait: List[str] = Field(default_factory=list)
    alternatives: List[Dict[str, Any]] = Field(default_factory=list)
    comparison: List[Dict[str, Any]] = Field(default_factory=list)
    deal_analysis: Optional[Dict[str, Any]] = None
    limitations: List[str] = Field(default_factory=list)
    warnings: List[str] = Field(default_factory=list)
    products: List[Dict[str, Any]] = Field(default_factory=list)
    reasoning: str = ""
    why_recommended: str = ""
    what_you_get: List[str] = Field(default_factory=list)
    what_you_sacrifice: List[str] = Field(default_factory=list)
    personalized_decision: Optional[Dict[str, Any]] = None


class AskDealFinderRequest(BaseModel):
    query: Optional[str] = None
    message: Optional[str] = None
    session_id: Optional[str] = None
    conversation_id: Optional[str] = None

    def get_query(self) -> str:
        return (self.query or self.message or "").strip()

    def get_session_id(self) -> Optional[str]:
        return self.session_id or self.conversation_id


class AskDealFinderResponse(BaseModel):
    model_config = {"protected_namespaces": ()}

    success: bool = True
    session_id: str
    conversation_id: str = ""
    query: str
    summary: str = ""
    answer: str = ""
    requirements: ShoppingRequirements
    total_found: int = 0
    total_filtered: int = 0
    products: List[NormalizedProduct] = Field(default_factory=list)
    display_products: List[Dict[str, Any]] = Field(default_factory=list)
    best_match: Optional[Dict[str, Any]] = None
    recommendation: Optional[Dict[str, Any]] = None
    personalized_decision: Optional[Dict[str, Any]] = None
    why_recommended: str = ""
    what_you_get: List[str] = Field(default_factory=list)
    what_you_sacrifice: List[str] = Field(default_factory=list)
    budget_utilization: Optional[Dict[str, Any]] = None
    intent_update: Optional[Dict[str, Any]] = None
    buy_now: Optional[Dict[str, Any]] = None
    consider_waiting: Optional[Dict[str, Any]] = None
    alternatives: List[Dict[str, Any]] = Field(default_factory=list)
    comparison: List[Dict[str, Any]] = Field(default_factory=list)
    deal_analysis: Optional[Dict[str, Any]] = None
    limitations: List[str] = Field(default_factory=list)
    ai_analysis: Optional[AIAnalysisResult] = None
    ai_status: str = "success"  # "success" | "fallback_used" | "unavailable"
    ai_message: Optional[str] = None
    is_follow_up: bool = False
    provider_used: Optional[str] = None
    model_used: Optional[str] = None
    search_duration_ms: int = 0
    ai_latency_ms: int = 0
    warnings: List[str] = Field(default_factory=list)
    conversation_state: Optional[ConversationState] = None

    # Shopping Decision Engine Structured Outputs
    shopping_goal: Optional[ShoppingGoal] = None
    winner_archetypes: Optional[WinnerArchetypes] = None
    deal_truth: Optional[DealTruthAnalysis] = None
    requirement_fit: Optional[RequirementFitAnalysis] = None
    trade_off_analysis: Optional[TradeOffAnalysis] = None
    buyer_guardian: Optional[BuyerGuardian] = None
    recommendation_challenge: Optional[RecommendationChallenge] = None
    budget_optimizer: Optional[BudgetOptimizer] = None
    decision_meter: Optional[DecisionMeter] = None
    what_changed: Optional[WhatChangedDelta] = None
    # ULTRA tier only: attached server-side when the caller holds an ULTRA plan.
    ultra_intelligence: Optional[Dict[str, Any]] = None

    def model_post_init(self, __context: Any) -> None:
        if not self.conversation_id:
            self.conversation_id = self.session_id
        if not self.answer:
            self.answer = self.summary


class AskActionRequest(BaseModel):
    """Structured request contract for Ask DealFinder interactive actions."""
    action: str
    conversation_id: Optional[str] = None
    session_id: Optional[str] = None
    product_id: Optional[str] = None
    context: Dict[str, Any] = Field(default_factory=dict)

    def get_session_id(self) -> Optional[str]:
        return self.conversation_id or self.session_id


class AskActionResponse(BaseModel):
    """Structured response contract for Ask DealFinder interactive actions."""
    action: str
    conversation_id: str
    session_id: str
    current_product: Optional[NormalizedProduct] = None
    products: List[NormalizedProduct] = Field(default_factory=list)
    alternatives: List[Dict[str, Any]] = Field(default_factory=list)
    shopping_goal: Optional[ShoppingGoal] = None
    winner_archetypes: Optional[WinnerArchetypes] = None
    requirement_fit: Optional[RequirementFitAnalysis] = None
    deal_truth: Optional[DealTruthAnalysis] = None
    trade_off_analysis: Optional[TradeOffAnalysis] = None
    decision_meter: Optional[DecisionMeter] = None
    buyer_guardian: Optional[BuyerGuardian] = None
    recommendation_challenge: Optional[RecommendationChallenge] = None
    budget_optimizer: Optional[BudgetOptimizer] = None
    comparison_data: Optional[Dict[str, Any]] = None
    answer: str = ""
    summary: str = ""
    why_recommended: str = ""
    state_delta: Dict[str, Any] = Field(default_factory=dict)
    is_follow_up: bool = True

