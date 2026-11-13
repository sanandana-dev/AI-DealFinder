export const BENCHMARK_SCENARIOS = {
  "synth_asus_vivobook_16x": {
    "history": {
      "product_id": "synth_asus_vivobook_16x",
      "title": "ASUS Vivobook 16X (16GB RAM, 512GB SSD, RTX 3050)",
      "currency": "INR",
      "series": [
        {
          "marketplace_slug": "amazon-in",
          "marketplace_name": "Amazon India",
          "external_id": "B0C7R9XYZ1",
          "observations": [
            {
              "observed_at": "2026-10-11T17:24:53.631449+00:00",
              "selling_price": 60000.0,
              "mrp": 75000.0,
              "effective_price": 60000.0,
              "in_stock": true,
              "shipping_charge": 0.0,
              "coupon_discount": 0.0
            },
            {
              "observed_at": "2026-10-15T17:24:53.631449+00:00",
              "selling_price": 59000.0,
              "mrp": 75000.0,
              "effective_price": 59000.0,
              "in_stock": true,
              "shipping_charge": 0.0,
              "coupon_discount": 0.0
            },
            {
              "observed_at": "2026-10-20T17:24:53.631449+00:00",
              "selling_price": 65000.0,
              "mrp": 75000.0,
              "effective_price": 65000.0,
              "in_stock": true,
              "shipping_charge": 0.0,
              "coupon_discount": 0.0
            },
            {
              "observed_at": "2026-10-25T17:24:53.631449+00:00",
              "selling_price": 69000.0,
              "mrp": 80000.0,
              "effective_price": 69000.0,
              "in_stock": true,
              "shipping_charge": 0.0,
              "coupon_discount": 0.0
            },
            {
              "observed_at": "2026-10-30T17:24:53.631449+00:00",
              "selling_price": 60000.0,
              "mrp": 80000.0,
              "effective_price": 60000.0,
              "in_stock": true,
              "shipping_charge": 0.0,
              "coupon_discount": 0.0
            },
            {
              "observed_at": "2026-11-04T17:24:53.631449+00:00",
              "selling_price": 59500.0,
              "mrp": 80000.0,
              "effective_price": 59500.0,
              "in_stock": true,
              "shipping_charge": 0.0,
              "coupon_discount": 0.0
            }
          ]
        }
      ]
    },
    "analysis": {
      "product_id": "synth_asus_vivobook_16x",
      "marketplace_slug": "amazon-in",
      "deal_score": 6,
      "deal_classification": "Potentially Misleading Discount",
      "confidence": {
        "level": "MEDIUM",
        "score": 51.1,
        "observation_count": 6,
        "history_span_days": 24,
        "explanation": "Based on 6 verified price observations over 24 days."
      },
      "metrics": {
        "current_selling_price": 59500.0,
        "current_mrp": 80000.0,
        "avg_7d": 59750.0,
        "avg_30d": 62083.33,
        "avg_90d": 62083.33,
        "avg_180d": null,
        "historical_min": 59000.0,
        "historical_max": 69000.0,
        "median_price": 60000.0,
        "advertised_discount_pct": 25.62,
        "true_discount_vs_median_pct": 0.83,
        "true_discount_vs_90d_pct": 4.16
      },
      "trap_flags": [
        {
          "code": "PRE_SALE_PRICE_INFLATION",
          "severity": "HIGH",
          "title": "Temporary Price Hike Before Discount",
          "explanation": "Price was raised to \u20b969,000 on Oct 25 before dropping to \u20b959,500. The current price is virtually identical (-0.83%) to its historical median of \u20b960,000.",
          "buyer_action": "Do not buy based on this 'sale'. The price was temporarily marked up right before discounting. Wait for a genuine drop below \u20b955,200.",
          "financial_impact": "You save \u20b90 vs normal days. The seller artificially inflated the pre-sale price by +15%.",
          "metrics": {
            "peak_price": 69000.0,
            "baseline_price": 60000.0,
            "current_price": 59500.0,
            "hike_pct": 15.0
          }
        },
        {
          "code": "SUDDEN_MRP_INFLATION",
          "severity": "MEDIUM",
          "title": "Advertised MRP Increased",
          "explanation": "Listed MRP rose from \u20b975,000 to \u20b980,000 (+6.67%), inflating the advertised discount to 25.62% without lowering the actual selling price.",
          "buyer_action": "Ignore the '25.62% off' claim. The discount was artificially magnified by raising the MRP anchor.",
          "financial_impact": "The advertised discount is inflated by +5.0% due to phantom MRP hike.",
          "metrics": {
            "previous_mrp": 75000.0,
            "current_mrp": 80000.0,
            "mrp_hike_pct": 6.67
          }
        }
      ],
      "score_breakdown": {
        "baseline_savings_points": 16,
        "historical_range_points": 24,
        "authenticity_adjustment_points": -44,
        "cross_marketplace_points": 10
      },
      "buyer_guidance": {
        "recommendation": "DONT_BUY_TRAP",
        "badge_text": "\ud83d\udea8 PRICE TRAP DETECTED \u2014 DO NOT BUY",
        "headline": "Don't buy now: Temporary Price Hike Before Discount",
        "plain_summary": "This 'deal' is misleading. Price was raised to \u20b969,000 on Oct 25 before dropping to \u20b959,500. The current price is virtually identical (-0.83%) to its historical median of \u20b960,000. Real savings vs normal price is \u20b9500 (retailer claims \u20b920,500).",
        "target_buy_price": 55200.0,
        "potential_savings_by_waiting": 4300.0,
        "advertised_savings_rupees": 20500.0,
        "real_savings_rupees": 500.0,
        "overpaying_rupees": 0.0,
        "is_overpaying": false,
        "risk_level": "HIGH",
        "risk_score": 90,
        "action_steps": [
          "Wait for the price to drop back to around \u20b955,200 (saves \u20b94,300).",
          "Do not buy based on this 'sale'. The price was temporarily marked up right before discounting. Wait for a genuine drop below \u20b955,200."
        ],
        "fair_price_range": {
          "low": 59000.0,
          "typical": 60000.0,
          "high": 69000.0
        }
      },
      "buyer_friendly_summary": "This 'deal' is misleading. Price was raised to \u20b969,000 on Oct 25 before dropping to \u20b959,500. The current price is virtually identical (-0.83%) to its historical median of \u20b960,000. Real savings vs normal price is \u20b9500 (retailer claims \u20b920,500)."
    }
  },
  "synth_sony_xm5_black": {
    "history": {
      "product_id": "synth_sony_xm5_black",
      "title": "Sony WH-1000XM5 Wireless Noise Cancelling Headphones (Black)",
      "currency": "INR",
      "series": [
        {
          "marketplace_slug": "amazon-in",
          "marketplace_name": "Amazon India",
          "external_id": "B09XS7JWHH",
          "observations": [
            {
              "observed_at": "2026-08-06T17:24:53.631449+00:00",
              "selling_price": 34990.0,
              "mrp": 38990.0,
              "effective_price": 34990.0,
              "in_stock": true,
              "shipping_charge": 0.0,
              "coupon_discount": 0.0
            },
            {
              "observed_at": "2026-08-11T17:24:53.631449+00:00",
              "selling_price": 34990.0,
              "mrp": 38990.0,
              "effective_price": 34990.0,
              "in_stock": true,
              "shipping_charge": 0.0,
              "coupon_discount": 0.0
            },
            {
              "observed_at": "2026-08-16T17:24:53.631449+00:00",
              "selling_price": 34990.0,
              "mrp": 38990.0,
              "effective_price": 34990.0,
              "in_stock": true,
              "shipping_charge": 0.0,
              "coupon_discount": 0.0
            },
            {
              "observed_at": "2026-08-21T17:24:53.631449+00:00",
              "selling_price": 34990.0,
              "mrp": 38990.0,
              "effective_price": 34990.0,
              "in_stock": true,
              "shipping_charge": 0.0,
              "coupon_discount": 0.0
            },
            {
              "observed_at": "2026-08-26T17:24:53.631449+00:00",
              "selling_price": 34990.0,
              "mrp": 38990.0,
              "effective_price": 34990.0,
              "in_stock": true,
              "shipping_charge": 0.0,
              "coupon_discount": 0.0
            },
            {
              "observed_at": "2026-08-31T17:24:53.631449+00:00",
              "selling_price": 34990.0,
              "mrp": 38990.0,
              "effective_price": 34990.0,
              "in_stock": true,
              "shipping_charge": 0.0,
              "coupon_discount": 0.0
            },
            {
              "observed_at": "2026-09-05T17:24:53.631449+00:00",
              "selling_price": 34990.0,
              "mrp": 38990.0,
              "effective_price": 34990.0,
              "in_stock": true,
              "shipping_charge": 0.0,
              "coupon_discount": 0.0
            },
            {
              "observed_at": "2026-09-10T17:24:53.631449+00:00",
              "selling_price": 34990.0,
              "mrp": 38990.0,
              "effective_price": 34990.0,
              "in_stock": true,
              "shipping_charge": 0.0,
              "coupon_discount": 0.0
            },
            {
              "observed_at": "2026-09-15T17:24:53.631449+00:00",
              "selling_price": 34990.0,
              "mrp": 38990.0,
              "effective_price": 34990.0,
              "in_stock": true,
              "shipping_charge": 0.0,
              "coupon_discount": 0.0
            },
            {
              "observed_at": "2026-09-20T17:24:53.631449+00:00",
              "selling_price": 34990.0,
              "mrp": 38990.0,
              "effective_price": 34990.0,
              "in_stock": true,
              "shipping_charge": 0.0,
              "coupon_discount": 0.0
            },
            {
              "observed_at": "2026-09-25T17:24:53.631449+00:00",
              "selling_price": 34990.0,
              "mrp": 38990.0,
              "effective_price": 34990.0,
              "in_stock": true,
              "shipping_charge": 0.0,
              "coupon_discount": 0.0
            },
            {
              "observed_at": "2026-09-30T17:24:53.631449+00:00",
              "selling_price": 34990.0,
              "mrp": 38990.0,
              "effective_price": 34990.0,
              "in_stock": true,
              "shipping_charge": 0.0,
              "coupon_discount": 0.0
            },
            {
              "observed_at": "2026-10-05T17:24:53.631449+00:00",
              "selling_price": 34990.0,
              "mrp": 38990.0,
              "effective_price": 34990.0,
              "in_stock": true,
              "shipping_charge": 0.0,
              "coupon_discount": 0.0
            },
            {
              "observed_at": "2026-10-10T17:24:53.631449+00:00",
              "selling_price": 34990.0,
              "mrp": 38990.0,
              "effective_price": 34990.0,
              "in_stock": true,
              "shipping_charge": 0.0,
              "coupon_discount": 0.0
            },
            {
              "observed_at": "2026-10-15T17:24:53.631449+00:00",
              "selling_price": 34990.0,
              "mrp": 38990.0,
              "effective_price": 34990.0,
              "in_stock": true,
              "shipping_charge": 0.0,
              "coupon_discount": 0.0
            },
            {
              "observed_at": "2026-10-20T17:24:53.631449+00:00",
              "selling_price": 34990.0,
              "mrp": 38990.0,
              "effective_price": 34990.0,
              "in_stock": true,
              "shipping_charge": 0.0,
              "coupon_discount": 0.0
            },
            {
              "observed_at": "2026-10-25T17:24:53.631449+00:00",
              "selling_price": 34990.0,
              "mrp": 38990.0,
              "effective_price": 34990.0,
              "in_stock": true,
              "shipping_charge": 0.0,
              "coupon_discount": 0.0
            },
            {
              "observed_at": "2026-10-30T17:24:53.631449+00:00",
              "selling_price": 34990.0,
              "mrp": 38990.0,
              "effective_price": 34990.0,
              "in_stock": true,
              "shipping_charge": 0.0,
              "coupon_discount": 0.0
            },
            {
              "observed_at": "2026-11-04T17:24:53.631449+00:00",
              "selling_price": 26990.0,
              "mrp": 38990.0,
              "effective_price": 26990.0,
              "in_stock": true,
              "shipping_charge": 0.0,
              "coupon_discount": 0.0
            }
          ]
        }
      ]
    },
    "analysis": {
      "product_id": "synth_sony_xm5_black",
      "marketplace_slug": "amazon-in",
      "deal_score": 95,
      "deal_classification": "Genuine Deal",
      "confidence": {
        "level": "HIGH",
        "score": 100.0,
        "observation_count": 19,
        "history_span_days": 90,
        "explanation": "Based on 19 verified price observations over 90 days."
      },
      "metrics": {
        "current_selling_price": 26990.0,
        "current_mrp": 38990.0,
        "avg_7d": 30990.0,
        "avg_30d": 33847.14,
        "avg_90d": 34568.95,
        "avg_180d": 34568.95,
        "historical_min": 26990.0,
        "historical_max": 34990.0,
        "median_price": 34990.0,
        "advertised_discount_pct": 30.78,
        "true_discount_vs_median_pct": 22.86,
        "true_discount_vs_90d_pct": 21.92
      },
      "trap_flags": [],
      "score_breakdown": {
        "baseline_savings_points": 45,
        "historical_range_points": 25,
        "authenticity_adjustment_points": 15,
        "cross_marketplace_points": 10
      },
      "buyer_guidance": {
        "recommendation": "BUY_GENUINE_DEAL",
        "badge_text": "\u2705 VERIFIED REAL DEAL \u2014 SAFE TO BUY",
        "headline": "Authentic discount: You save \u20b98,000 vs typical price.",
        "plain_summary": "Clean price history with zero manipulation flags. Current price is 22.9% below the 90-day typical price and near its historical low.",
        "target_buy_price": 26990.0,
        "potential_savings_by_waiting": 0.0,
        "advertised_savings_rupees": 12000.0,
        "real_savings_rupees": 8000.0,
        "overpaying_rupees": 0.0,
        "is_overpaying": false,
        "risk_level": "SAFE",
        "risk_score": 5,
        "action_steps": [
          "This is an authentic deal. Safe to purchase at this price.",
          "You are saving an actual \u20b98,000 compared to what normal buyers pay."
        ],
        "fair_price_range": {
          "low": 26990.0,
          "typical": 34990.0,
          "high": 34990.0
        }
      },
      "buyer_friendly_summary": "Clean price history with zero manipulation flags. Current price is 22.9% below the 90-day typical price and near its historical low."
    }
  },
  "synth_noise_pulse_2": {
    "history": {
      "product_id": "synth_noise_pulse_2",
      "title": "Noise ColorFit Pulse 2 Max Smart Watch (1.85 Inch, Jet Black)",
      "currency": "INR",
      "series": [
        {
          "marketplace_slug": "amazon-in",
          "marketplace_name": "Amazon India",
          "external_id": "B0B4PR5678",
          "observations": [
            {
              "observed_at": "2026-09-05T17:24:53.631449+00:00",
              "selling_price": 1499.0,
              "mrp": 5999.0,
              "effective_price": 1499.0,
              "in_stock": true,
              "shipping_charge": 0.0,
              "coupon_discount": 0.0
            },
            {
              "observed_at": "2026-09-11T17:24:53.631449+00:00",
              "selling_price": 1699.0,
              "mrp": 5999.0,
              "effective_price": 1699.0,
              "in_stock": true,
              "shipping_charge": 0.0,
              "coupon_discount": 0.0
            },
            {
              "observed_at": "2026-09-17T17:24:53.631449+00:00",
              "selling_price": 1499.0,
              "mrp": 5999.0,
              "effective_price": 1499.0,
              "in_stock": true,
              "shipping_charge": 0.0,
              "coupon_discount": 0.0
            },
            {
              "observed_at": "2026-09-23T17:24:53.631449+00:00",
              "selling_price": 1699.0,
              "mrp": 5999.0,
              "effective_price": 1699.0,
              "in_stock": true,
              "shipping_charge": 0.0,
              "coupon_discount": 0.0
            },
            {
              "observed_at": "2026-09-29T17:24:53.631449+00:00",
              "selling_price": 1499.0,
              "mrp": 5999.0,
              "effective_price": 1499.0,
              "in_stock": true,
              "shipping_charge": 0.0,
              "coupon_discount": 0.0
            },
            {
              "observed_at": "2026-10-05T17:24:53.631449+00:00",
              "selling_price": 1699.0,
              "mrp": 5999.0,
              "effective_price": 1699.0,
              "in_stock": true,
              "shipping_charge": 0.0,
              "coupon_discount": 0.0
            },
            {
              "observed_at": "2026-10-11T17:24:53.631449+00:00",
              "selling_price": 1499.0,
              "mrp": 5999.0,
              "effective_price": 1499.0,
              "in_stock": true,
              "shipping_charge": 0.0,
              "coupon_discount": 0.0
            },
            {
              "observed_at": "2026-10-17T17:24:53.631449+00:00",
              "selling_price": 1699.0,
              "mrp": 5999.0,
              "effective_price": 1699.0,
              "in_stock": true,
              "shipping_charge": 0.0,
              "coupon_discount": 0.0
            },
            {
              "observed_at": "2026-10-23T17:24:53.631449+00:00",
              "selling_price": 1499.0,
              "mrp": 5999.0,
              "effective_price": 1499.0,
              "in_stock": true,
              "shipping_charge": 0.0,
              "coupon_discount": 0.0
            },
            {
              "observed_at": "2026-10-29T17:24:53.631449+00:00",
              "selling_price": 1699.0,
              "mrp": 5999.0,
              "effective_price": 1699.0,
              "in_stock": true,
              "shipping_charge": 0.0,
              "coupon_discount": 0.0
            }
          ]
        }
      ]
    },
    "analysis": {
      "product_id": "synth_noise_pulse_2",
      "marketplace_slug": "amazon-in",
      "deal_score": 0,
      "deal_classification": "Potentially Misleading Discount",
      "confidence": {
        "level": "HIGH",
        "score": 81.2,
        "observation_count": 10,
        "history_span_days": 54,
        "explanation": "Based on 10 verified price observations over 54 days."
      },
      "metrics": {
        "current_selling_price": 1699.0,
        "current_mrp": 5999.0,
        "avg_7d": 1599.0,
        "avg_30d": 1599.0,
        "avg_90d": 1599.0,
        "avg_180d": null,
        "historical_min": 1499.0,
        "historical_max": 1699.0,
        "median_price": 1599.0,
        "advertised_discount_pct": 71.68,
        "true_discount_vs_median_pct": -6.25,
        "true_discount_vs_90d_pct": -6.25
      },
      "trap_flags": [
        {
          "code": "PHANTOM_MRP_ANCHOR",
          "severity": "MEDIUM",
          "title": "Permanent Phantom MRP Discount",
          "explanation": "Advertised at 71.7% off MRP (\u20b95,999), but the highest recorded selling price is \u20b91,699. Current price (\u20b91,699) is at or above its typical selling price.",
          "buyer_action": "Don't rush to buy based on the fake 72% claim. This product has never actually sold at \u20b95,999.",
          "financial_impact": "The claimed \u20b94,300 savings is fictional. Real savings vs normal price is \u20b90.",
          "metrics": {
            "mrp": 5999.0,
            "historical_max": 1699.0,
            "typical_price": 1599.0
          }
        },
        {
          "code": "YO_YO_PROMOTIONAL_MANIPULATION",
          "severity": "MEDIUM",
          "title": "Frequent Sawtooth Price Swings",
          "explanation": "Detected 9 rapid price fluctuations (>10% change) within the last 60 days. Prices frequently alternate between promo discounts and steep markups.",
          "buyer_action": "Wait for the next periodic dip. Price oscillates frequently and regularly hits \u20b91,499.",
          "financial_impact": "Buying at the top of a swing could cost you \u20b9200 more than waiting for the next dip.",
          "metrics": {
            "swings_count": 9,
            "volatility_cv": 0.07
          }
        },
        {
          "code": "STEALTH_PRICE_CREEP",
          "severity": "MEDIUM",
          "title": "Stealth Price Inflation Trend",
          "explanation": "The selling price has quietly climbed from \u20b91,499 to \u20b91,699 (+13.3%) over the past 54 days, despite continuing to show discount marketing badges.",
          "buyer_action": "Wait or check competing brands. This item's price is actively inflating (+\u20b9200).",
          "financial_impact": "Cost has increased by \u20b9200 compared to earlier in the tracking period.",
          "metrics": {
            "early_price": 1499.0,
            "current_price": 1699.0,
            "creep_pct": 13.3,
            "creep_rupees": 200.0
          }
        },
        {
          "code": "ARTIFICIAL_URGENCY_TRAP",
          "severity": "LOW",
          "title": "Routine Price Branded as Urgent Deal",
          "explanation": "Promoted with a 'deal' badge, but this product has sold at or below \u20b91,699 for 100% of recorded history. There is no genuine time limit or scarcity.",
          "buyer_action": "Do not rush or panic buy. This is its standard everyday price, not a special limited-time bargain.",
          "financial_impact": "Zero real discount urgency. You can purchase anytime without missing out.",
          "metrics": {
            "frequency_at_or_below_pct": 100,
            "baseline_price": 1599.0
          }
        }
      ],
      "score_breakdown": {
        "baseline_savings_points": 6,
        "historical_range_points": 0,
        "authenticity_adjustment_points": -50,
        "cross_marketplace_points": 10
      },
      "buyer_guidance": {
        "recommendation": "WAIT_PRICE_DROP",
        "badge_text": "\u23f3 WAIT A FEW DAYS \u2014 PRICED ABOVE TYPICAL",
        "headline": "Priced \u20b9100 above regular typical price.",
        "plain_summary": "The advertised 72% discount is exaggerated. This product regularly sells for \u20b91,599. Buying today offers below-average value.",
        "target_buy_price": 1471.0,
        "potential_savings_by_waiting": 228.0,
        "advertised_savings_rupees": 4300.0,
        "real_savings_rupees": 0.0,
        "overpaying_rupees": 100.0,
        "is_overpaying": true,
        "risk_level": "MEDIUM",
        "risk_score": 55,
        "action_steps": [
          "Wait 7-14 days. The price routinely drops closer to \u20b91,471.",
          "Enable a price drop notification so you don't overpay."
        ],
        "fair_price_range": {
          "low": 1499.0,
          "typical": 1599.0,
          "high": 1699.0
        }
      },
      "buyer_friendly_summary": "The advertised 72% discount is exaggerated. This product regularly sells for \u20b91,599. Buying today offers below-average value."
    }
  },
  "synth_prod_8_b95f6bf2e9": {
    "history": {
      "product_id": "synth_prod_8_b95f6bf2e9",
      "title": "OnePlus 12 (16GB RAM, 512GB, Silky Black)",
      "currency": "INR",
      "series": [
        {
          "marketplace_slug": "amazon-in",
          "marketplace_name": "Amazon India",
          "external_id": "SYNTH_0008",
          "observations": [
            {
              "observed_at": "2026-10-05T17:24:53.631449+00:00",
              "selling_price": 76698.81999999999,
              "mrp": 69999.0,
              "effective_price": 76698.81999999999,
              "in_stock": true,
              "shipping_charge": 0.0,
              "coupon_discount": 0.0
            },
            {
              "observed_at": "2026-10-08T17:24:53.631449+00:00",
              "selling_price": 61749.049999999996,
              "mrp": 69999.0,
              "effective_price": 61749.049999999996,
              "in_stock": true,
              "shipping_charge": 0.0,
              "coupon_discount": 0.0
            },
            {
              "observed_at": "2026-10-11T17:24:53.631449+00:00",
              "selling_price": 76698.81999999999,
              "mrp": 69999.0,
              "effective_price": 76698.81999999999,
              "in_stock": true,
              "shipping_charge": 0.0,
              "coupon_discount": 0.0
            },
            {
              "observed_at": "2026-10-14T17:24:53.631449+00:00",
              "selling_price": 61749.049999999996,
              "mrp": 69999.0,
              "effective_price": 61749.049999999996,
              "in_stock": true,
              "shipping_charge": 0.0,
              "coupon_discount": 0.0
            },
            {
              "observed_at": "2026-10-17T17:24:53.631449+00:00",
              "selling_price": 76698.81999999999,
              "mrp": 69999.0,
              "effective_price": 76698.81999999999,
              "in_stock": true,
              "shipping_charge": 0.0,
              "coupon_discount": 0.0
            },
            {
              "observed_at": "2026-10-20T17:24:53.631449+00:00",
              "selling_price": 61749.049999999996,
              "mrp": 69999.0,
              "effective_price": 61749.049999999996,
              "in_stock": true,
              "shipping_charge": 0.0,
              "coupon_discount": 0.0
            },
            {
              "observed_at": "2026-10-23T17:24:53.631449+00:00",
              "selling_price": 76698.81999999999,
              "mrp": 69999.0,
              "effective_price": 76698.81999999999,
              "in_stock": true,
              "shipping_charge": 0.0,
              "coupon_discount": 0.0
            },
            {
              "observed_at": "2026-10-26T17:24:53.631449+00:00",
              "selling_price": 61749.049999999996,
              "mrp": 69999.0,
              "effective_price": 61749.049999999996,
              "in_stock": true,
              "shipping_charge": 0.0,
              "coupon_discount": 0.0
            },
            {
              "observed_at": "2026-10-29T17:24:53.631449+00:00",
              "selling_price": 76698.81999999999,
              "mrp": 69999.0,
              "effective_price": 76698.81999999999,
              "in_stock": true,
              "shipping_charge": 0.0,
              "coupon_discount": 0.0
            },
            {
              "observed_at": "2026-11-01T17:24:53.631449+00:00",
              "selling_price": 61749.049999999996,
              "mrp": 69999.0,
              "effective_price": 61749.049999999996,
              "in_stock": true,
              "shipping_charge": 0.0,
              "coupon_discount": 0.0
            }
          ]
        }
      ]
    },
    "analysis": {
      "product_id": "synth_prod_8_b95f6bf2e9",
      "marketplace_slug": "amazon-in",
      "deal_score": 75,
      "deal_classification": "Good Deal",
      "confidence": {
        "level": "MEDIUM",
        "score": 63.1,
        "observation_count": 10,
        "history_span_days": 27,
        "explanation": "Based on 10 verified price observations over 27 days."
      },
      "metrics": {
        "current_selling_price": 61749.049999999996,
        "current_mrp": 69999.0,
        "avg_7d": 66732.31,
        "avg_30d": 69223.93,
        "avg_90d": 69223.93,
        "avg_180d": null,
        "historical_min": 61749.049999999996,
        "historical_max": 76698.81999999999,
        "median_price": 69223.935,
        "advertised_discount_pct": 11.79,
        "true_discount_vs_median_pct": 10.8,
        "true_discount_vs_90d_pct": 10.8
      },
      "trap_flags": [
        {
          "code": "YO_YO_PROMOTIONAL_MANIPULATION",
          "severity": "MEDIUM",
          "title": "Frequent Sawtooth Price Swings",
          "explanation": "Detected 9 rapid price fluctuations (>10% change) within the last 60 days. Prices frequently alternate between promo discounts and steep markups.",
          "buyer_action": "Wait for the next periodic dip. Price oscillates frequently and regularly hits \u20b961,749.",
          "financial_impact": "Buying at the top of a swing could cost you \u20b90 more than waiting for the next dip.",
          "metrics": {
            "swings_count": 9,
            "volatility_cv": 0.11
          }
        }
      ],
      "score_breakdown": {
        "baseline_savings_points": 31,
        "historical_range_points": 25,
        "authenticity_adjustment_points": 8,
        "cross_marketplace_points": 10
      },
      "buyer_guidance": {
        "recommendation": "WAIT_PRICE_DROP",
        "badge_text": "\u23f3 WAIT A FEW DAYS \u2014 PRICED ABOVE TYPICAL",
        "headline": "Priced \u20b90 above regular typical price.",
        "plain_summary": "The advertised 12% discount is exaggerated. This product regularly sells for \u20b969,224. Buying today offers below-average value.",
        "target_buy_price": 61749.0,
        "potential_savings_by_waiting": 0.0,
        "advertised_savings_rupees": 8250.0,
        "real_savings_rupees": 7475.0,
        "overpaying_rupees": 0.0,
        "is_overpaying": false,
        "risk_level": "MEDIUM",
        "risk_score": 55,
        "action_steps": [
          "Wait 7-14 days. The price routinely drops closer to \u20b961,749.",
          "Enable a price drop notification so you don't overpay."
        ],
        "fair_price_range": {
          "low": 61749.049999999996,
          "typical": 69223.935,
          "high": 76698.81999999999
        }
      },
      "buyer_friendly_summary": "The advertised 12% discount is exaggerated. This product regularly sells for \u20b969,224. Buying today offers below-average value."
    }
  },
  "synth_prod_5_4de65f99dd": {
    "history": {
      "product_id": "synth_prod_5_4de65f99dd",
      "title": "Apple iPhone 15 (Blue, 128 GB)",
      "currency": "INR",
      "series": [
        {
          "marketplace_slug": "flipkart",
          "marketplace_name": "Flipkart",
          "external_id": "SYNTH_0005",
          "observations": [
            {
              "observed_at": "2026-09-20T17:24:53.631449+00:00",
              "selling_price": 72964.5,
              "mrp": 79900.0,
              "effective_price": 72964.5,
              "in_stock": true,
              "shipping_charge": 0.0,
              "coupon_discount": 0.0
            },
            {
              "observed_at": "2026-09-25T17:24:53.631449+00:00",
              "selling_price": 72964.5,
              "mrp": 79900.0,
              "effective_price": 72964.5,
              "in_stock": true,
              "shipping_charge": 0.0,
              "coupon_discount": 0.0
            },
            {
              "observed_at": "2026-09-30T17:24:53.631449+00:00",
              "selling_price": 72964.5,
              "mrp": 79900.0,
              "effective_price": 72964.5,
              "in_stock": true,
              "shipping_charge": 0.0,
              "coupon_discount": 0.0
            },
            {
              "observed_at": "2026-10-05T17:24:53.631449+00:00",
              "selling_price": 72964.5,
              "mrp": 79900.0,
              "effective_price": 72964.5,
              "in_stock": true,
              "shipping_charge": 0.0,
              "coupon_discount": 0.0
            },
            {
              "observed_at": "2026-10-10T17:24:53.631449+00:00",
              "selling_price": 72964.5,
              "mrp": 79900.0,
              "effective_price": 72964.5,
              "in_stock": true,
              "shipping_charge": 0.0,
              "coupon_discount": 0.0
            },
            {
              "observed_at": "2026-10-15T17:24:53.631449+00:00",
              "selling_price": 72964.5,
              "mrp": 79900.0,
              "effective_price": 72964.5,
              "in_stock": true,
              "shipping_charge": 0.0,
              "coupon_discount": 0.0
            },
            {
              "observed_at": "2026-10-20T17:24:53.631449+00:00",
              "selling_price": 72964.5,
              "mrp": 79900.0,
              "effective_price": 72964.5,
              "in_stock": true,
              "shipping_charge": 0.0,
              "coupon_discount": 0.0
            },
            {
              "observed_at": "2026-10-25T17:24:53.631449+00:00",
              "selling_price": 72964.5,
              "mrp": 79900.0,
              "effective_price": 72964.5,
              "in_stock": true,
              "shipping_charge": 0.0,
              "coupon_discount": 0.0
            },
            {
              "observed_at": "2026-10-30T17:24:53.631449+00:00",
              "selling_price": 69490.0,
              "mrp": 79900.0,
              "effective_price": 69490.0,
              "in_stock": true,
              "shipping_charge": 0.0,
              "coupon_discount": 0.0
            }
          ]
        }
      ]
    },
    "analysis": {
      "product_id": "synth_prod_5_4de65f99dd",
      "marketplace_slug": "amazon-in",
      "deal_score": 64,
      "deal_classification": "Good Deal",
      "confidence": {
        "level": "MEDIUM",
        "score": 69.3,
        "observation_count": 9,
        "history_span_days": 40,
        "explanation": "Based on 9 verified price observations over 40 days."
      },
      "metrics": {
        "current_selling_price": 69490.0,
        "current_mrp": 79900.0,
        "avg_7d": 71227.25,
        "avg_30d": 72468.14,
        "avg_90d": 72578.44,
        "avg_180d": null,
        "historical_min": 69490.0,
        "historical_max": 72964.5,
        "median_price": 72964.5,
        "advertised_discount_pct": 13.03,
        "true_discount_vs_median_pct": 4.76,
        "true_discount_vs_90d_pct": 4.26
      },
      "trap_flags": [],
      "score_breakdown": {
        "baseline_savings_points": 22,
        "historical_range_points": 25,
        "authenticity_adjustment_points": 7,
        "cross_marketplace_points": 10
      },
      "buyer_guidance": {
        "recommendation": "FAIR_EVERYDAY_PRICE",
        "badge_text": "\u2696\ufe0f FAIR STANDARD PRICE \u2014 NO RUSH",
        "headline": "Selling at standard everyday market price.",
        "plain_summary": "The item is selling at its normal typical price (\u20b972,964). No artificial price spike, but also no deep promotional discount right now.",
        "target_buy_price": 67127.0,
        "potential_savings_by_waiting": 2363.0,
        "advertised_savings_rupees": 10410.0,
        "real_savings_rupees": 3474.0,
        "overpaying_rupees": 0.0,
        "is_overpaying": false,
        "risk_level": "LOW",
        "risk_score": 25,
        "action_steps": [
          "If you need it urgently, it is safe to buy at fair market value.",
          "If you can wait, set an alert for \u20b967,127 to catch the next big sale."
        ],
        "fair_price_range": {
          "low": 69490.0,
          "typical": 72964.5,
          "high": 72964.5
        }
      },
      "buyer_friendly_summary": "The item is selling at its normal typical price (\u20b972,964). No artificial price spike, but also no deep promotional discount right now."
    }
  }
};

BENCHMARK_SCENARIOS["asus_vivobook"] = BENCHMARK_SCENARIOS["synth_asus_vivobook_16x"];
BENCHMARK_SCENARIOS["sony_xm5"] = BENCHMARK_SCENARIOS["synth_sony_xm5_black"];
BENCHMARK_SCENARIOS["noise_pulse"] = BENCHMARK_SCENARIOS["synth_noise_pulse_2"];
BENCHMARK_SCENARIOS["oneplus_12"] = BENCHMARK_SCENARIOS["synth_prod_8_b95f6bf2e9"];
BENCHMARK_SCENARIOS["iphone_15"] = BENCHMARK_SCENARIOS["synth_prod_5_4de65f99dd"];

if (typeof window !== "undefined") {
  window.BENCHMARK_SCENARIOS = BENCHMARK_SCENARIOS;
}
