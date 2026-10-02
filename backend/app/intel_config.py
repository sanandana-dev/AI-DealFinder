"""
Centralized configuration for Deal Investigation, Deal Scoring, and Decision Engine.
Every threshold and weight is defined here as a named constant with a clear rationale.
"""
from __future__ import annotations

# ==============================================================================
# DEAL SCORE BASE WEIGHTS (Sum exactly to 1.00)
# ==============================================================================
SCORE_WEIGHT_PRICE_POSITION = 0.20        # Core "is it cheap now" signal vs offer's own-store 30-day average
SCORE_WEIGHT_HISTORY_RANGE = 0.20         # Position in observed 90-day historical range protects against inflated baselines
SCORE_WEIGHT_CROSS_STORE = 0.15           # Same product available elsewhere in-stock is the most direct comparative evidence
SCORE_WEIGHT_DISCOUNT_CREDIBILITY = 0.15  # Credibility of advertised savings penalized by unusual MRP movements
SCORE_WEIGHT_AVAILABILITY = 0.10          # Out-of-stock or unverified listing cannot be an actionable deal
SCORE_WEIGHT_MATCH_CONFIDENCE = 0.08      # Inexact or mismatched product identity makes score unreliable
SCORE_WEIGHT_FRESHNESS = 0.07             # Stale price quotes mislead buyer expectations
SCORE_WEIGHT_SELLER_QUALITY = 0.05        # Seller rating is rarely verifiable, so given conservative weight

# ==============================================================================
# DEAL SCORE CAPS & COVERAGE
# ==============================================================================
SCORE_CAP_NO_PRICE_HISTORY = 65.0         # Cap deal score at 65 when both 30-day average (P) and 90-day range (H) are missing
SCORE_CAP_LOW_COVERAGE = 80.0             # Cap deal score at 80 when total component coverage is below 0.60
SCORE_MIN_COVERAGE_THRESHOLD = 0.60       # Minimum component coverage required to qualify for an uncapped score
DISCOUNT_SCORE_UNVERIFIED_CAP = 60.0      # Cap discount component score at 60 when history is insufficient to verify MRP

# ==============================================================================
# DEAL SCORE BANDS
# ==============================================================================
SCORE_BAND_EXCELLENT = 85.0               # Exceptional price point verified against long-term historical floor
SCORE_BAND_GOOD = 70.0                    # Favorable deal beating standard market averages
SCORE_BAND_FAIR = 50.0                    # Standard market retail price without notable discount
# Below 50.0 is categorized as Poor

# ==============================================================================
# AVAILABILITY COMPONENT SCORING (0-100)
# ==============================================================================
AVAILABILITY_IN_STOCK_SCORE = 100.0       # Readily purchasable and immediately deliverable
AVAILABILITY_LIMITED_SCORE = 70.0         # Low stock warning adds minor fulfillment friction
AVAILABILITY_PREORDER_SCORE = 50.0        # Delayed delivery and price fluctuation risk
AVAILABILITY_OUT_OF_STOCK_SCORE = 0.0     # Unfulfillable listing cannot be recommended

# ==============================================================================
# PRICE HISTORY & WINDOWS
# ==============================================================================
HISTORY_MIN_OBSERVED_DAYS_SUFFICIENT = 3  # Minimum distinct calendar days required to trust historical statistics
HISTORY_MIN_DAYS_FOR_TREND = 7            # Minimum distinct calendar days required to compute linear regression slope
HISTORY_TREND_FLAT_SLOPE_THRESHOLD = 0.003 # Daily slope magnitude below 0.3% of mean price is considered flat
HISTORY_WINDOWS = (7, 30, 90, 180)        # Standard evaluation windows in calendar days

# ==============================================================================
# MRP & DISCOUNT ANOMALY THRESHOLDS
# ==============================================================================
MRP_INCREASE_NOTICE_PCT = 10.0            # MRP increased by >= 10% vs earlier observed day (notice severity)
MRP_INCREASE_WARNING_PCT = 20.0           # MRP increased by >= 20% vs earlier observed day (warning severity)
MRP_MIN_CHANGE_AMOUNT = 100.0             # Minimum absolute INR difference required to avoid flagging small price fluctuations
MRP_DECREASE_NOTICE_PCT = 10.0            # MRP decreased by >= 10% vs earlier observed day (notice severity)
DISCOUNT_UNUSUALLY_HIGH_POINTS = 10.0     # Current discount exceeds 90th percentile of observed discounts by 10 points
DISCOUNT_UNUSUALLY_HIGH_MIN_DAYS = 5      # Minimum days with displayed discounts required to compute 90th percentile
DISCOUNT_HIGH_INFO_PCT = 70.0             # Informational notice when advertised discount >= 70% but history is insufficient
PRICE_NEAR_NORMAL_DISCOUNT_PCT = 20.0     # Minimum advertised discount to check whether price is actually near normal
PRICE_NEAR_NORMAL_MIN_DAYS = 7            # Minimum history depth required to establish normal 30-day baseline
PRICE_NEAR_NORMAL_THRESHOLD_PCT = 98.0    # Price >= 98% of 30-day average reveals illusory advertised discount
UNUSUAL_PRICE_MRP_MIN_DAYS = 14           # Minimum history depth required to check top 5% price position
UNUSUAL_PRICE_MRP_PERCENTILE = 0.95       # Price positioned in top 5% of 90-day range while advertising >= 20% discount

# ==============================================================================
# SANITY & INTEGRITY CHECKS
# ==============================================================================
SANITY_MAX_PRICE = 10_000_000.0           # Maximum plausible INR listing price to reject scraping artifacts
SANITY_MAX_MRP_RATIO = 10.0               # MRP more than 10x current price indicates corrupted catalog metadata

# ==============================================================================
# DECISION ENGINE RULES (Precedence 0 -> 1 -> 2 -> 3 -> 4)
# ==============================================================================
# Avoid Triggers:
AVOID_A1_PRICE_RATIO = 0.85               # Alternative SAME offer costs <= 85% of this listing
AVOID_A1_SAVINGS_INR = 500.0              # Alternative SAME offer must save at least INR 500
AVOID_A1_MIN_CONFIDENCE = 0.85            # Alternative SAME offer must meet strict match confidence
AVOID_A2_MIN_DAYS = 14                    # Observation depth needed to confirm buying near peak
AVOID_A2_HIGH_RATIO = 0.97                # Current price >= 97% of 90-day observed high
AVOID_A2_AVG_RATIO = 1.05                 # Current price >= 105% of 30-day average
AVOID_A3_WARNING_COUNT = 2                # Two or more warning-level MRP findings indicates systematic price manipulation
AVOID_A4_MAX_RATING = 2.8                 # Product rating at or below 2.8 indicates poor product quality
AVOID_A4_MIN_REVIEWS = 100                # Minimum review volume required to trigger rating-based AVOID

# Wait Triggers:
WAIT_W2_MIN_DAYS = 7                      # Minimum observation days to detect mild price inflation
WAIT_W2_AVG_MIN_RATIO = 1.03              # Price at least 103% of 30-day average
WAIT_W2_AVG_MAX_RATIO = 1.08              # Price up to 108% of 30-day average
WAIT_W3_MIN_DAYS = 7                      # Minimum observation days to verify falling price trend
WAIT_W3_SLOPE_THRESHOLD = -0.004          # Daily slope <= -0.4% of mean per day demonstrates falling trend
WAIT_W3_LOW_RATIO = 1.05                  # Current price > 105% of 90-day low indicates further drop expected
WAIT_W6_MIN_SCORE = 50.0                  # Lower bound of WAIT deal score bracket
WAIT_W6_MAX_SCORE = 69.9                  # Upper bound of WAIT deal score bracket

# Buy Now Triggers:
BUY_B1_MIN_SCORE = 75.0                   # Minimum deal score required for history-backed BUY NOW
BUY_B1_AVG_RATIO = 0.97                   # Price <= 97% of 30-day average represents verified savings
BUY_B1_LOW_RATIO = 1.03                   # Price <= 103% of 90-day low represents near all-time low
BUY_B2_MIN_SCORE = 70.0                   # Minimum deal score for cross-store comparison BUY NOW
BUY_B2_MIN_STORES = 2                     # Minimum other SAME in-stock stores required for comparison-only BUY NOW
BUY_B2_MAX_CONFIDENCE = 60.0              # Maximum confidence score permitted when lacking historical data

# ==============================================================================
# ACCESSORY GUARD & MATCHING THRESHOLDS
# ==============================================================================
ACCESSORY_MIN_PRICE_RATIO = 0.35          # Candidate price below 35% of source price suggests an accessory (case/cable)
ACCESSORY_MAX_PRICE_RATIO = 3.00          # Candidate price above 300% of source price suggests an accessory bundle/different tier
MATCH_SAME_THRESHOLD = 0.85               # Minimum match confidence required for SAME product classification
MATCH_SIMILAR_THRESHOLD = 0.75            # Lower bound for SIMILAR product classification

ACCESSORY_KEYWORDS = (
    "case", "cover", "protector", "tempered", "screen guard", "charger",
    "cable", "strap", "stand", "skin", "sleeve", "adapter", "refill", "spare"
)
