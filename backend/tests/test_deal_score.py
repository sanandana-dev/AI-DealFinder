from datetime import datetime, timedelta, timezone
import pytest

from app.services.price_intelligence import price_intelligence_engine


def test_deal_score_sparse_observations_building_history():
    """
    Test Step 7 Directive 3:
    - Products with 1, 2, and 4 observations spanning 3 days:
      Assert deal_score is None.
      Assert status_text == "Building History".
      Assert warning regarding longitudinal data.
    """
    now = datetime.now(timezone.utc)

    # 1 Observation
    obs_1 = [{"observed_at": now.isoformat(), "selling_price": 24999.0, "mrp": 34999.0}]
    res_1 = price_intelligence_engine.evaluate_observations(obs_1)
    assert res_1["deal_score"] is None
    assert res_1["status_text"] == "Building History"
    assert "Insufficient longitudinal data" in res_1["warning"]

    # 2 Observations spanning 2 days
    obs_2 = [
        {"observed_at": (now - timedelta(days=2)).isoformat(), "selling_price": 25999.0, "mrp": 34999.0},
        {"observed_at": now.isoformat(), "selling_price": 24999.0, "mrp": 34999.0},
    ]
    res_2 = price_intelligence_engine.evaluate_observations(obs_2)
    assert res_2["deal_score"] is None
    assert res_2["status_text"] == "Building History"
    assert "Insufficient longitudinal data" in res_2["warning"]

    # 4 Observations spanning 3 days (N < 5 and span < 14 days)
    obs_4 = [
        {"observed_at": (now - timedelta(days=3)).isoformat(), "selling_price": 26999.0, "mrp": 34999.0},
        {"observed_at": (now - timedelta(days=2)).isoformat(), "selling_price": 25999.0, "mrp": 34999.0},
        {"observed_at": (now - timedelta(days=1)).isoformat(), "selling_price": 25499.0, "mrp": 34999.0},
        {"observed_at": now.isoformat(), "selling_price": 24999.0, "mrp": 34999.0},
    ]
    res_4 = price_intelligence_engine.evaluate_observations(obs_4)
    assert res_4["deal_score"] is None
    assert res_4["status_text"] == "Building History"
    assert "Insufficient longitudinal data" in res_4["warning"]


def test_deal_score_sufficient_observations_returns_valid_score():
    """
    Test Step 7 Directive 3:
    - Product with 10 observations spanning 30 days:
      Assert valid integer Deal Score between 0 and 100 is returned.
      Assert status_text is not "Building History".
    """
    now = datetime.now(timezone.utc)
    obs_10 = []

    # 10 observations spanning 30 days (1 observation every 3 days)
    for i in range(10, 0, -1):
        # Baseline price ~45,000, current price drops to 39,999 on day 0
        p = 45000.0 if i > 1 else 39999.0
        obs_10.append({
            "observed_at": (now - timedelta(days=i * 3)).isoformat(),
            "selling_price": p,
            "mrp": 54999.0,
        })
    obs_10.append({
        "observed_at": now.isoformat(),
        "selling_price": 39999.0,
        "mrp": 54999.0,
    })

    res = price_intelligence_engine.evaluate_observations(obs_10)

    assert res["deal_score"] is not None
    assert isinstance(res["deal_score"], int)
    assert 0 <= res["deal_score"] <= 100
    assert res["status_text"] in ("Genuine Deal", "Good Deal", "Average Deal")
    assert res["confidence"]["observation_count"] >= 5
    assert res["confidence"]["history_span_days"] >= 14

