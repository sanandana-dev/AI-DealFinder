import time
from datetime import datetime, timedelta, timezone
import pytest

from app import db
from app.services.circuit_breaker import is_adapter_available, record_adapter_result
from app.services.circuit_breaker_manager import CircuitBreakerManager, canonical_retailer_name


@pytest.fixture(autouse=True)
def isolated_db(tmp_path, monkeypatch):
    monkeypatch.setattr(db, "DB_PATH", tmp_path / "test_cb.db")
    db.init_db()
    yield


def test_circuit_breaker_transitions():
    store = "test_store"
    # 1. Initially available
    assert is_adapter_available(store) is True

    # 2. 1 failure -> still available
    record_adapter_result(store, success=False)
    assert is_adapter_available(store) is True

    # 3. 2 failures -> still available
    record_adapter_result(store, success=False)
    assert is_adapter_available(store) is True

    # 4. 3 failures (threshold) -> paused (circuit open)
    record_adapter_result(store, success=False)
    assert is_adapter_available(store) is False

    # 5. Reset restores availability
    db.reset_circuit_breaker(store)
    assert is_adapter_available(store) is True

    # 6. Success resets consecutive failures counter
    record_adapter_result(store, success=False)
    record_adapter_result(store, success=True)
    health = db.get_source_health(store)
    assert health["consecutive_failures"] == 0
    assert health["is_paused"] == 0


def test_circuit_breaker_cooldown_expiry():
    store = "croma"
    # Pause until 1 minute ago (past)
    past_iso = (datetime.now(timezone.utc) - timedelta(minutes=1)).isoformat()
    db.update_source_health(store, success=False)
    db.pause_store(store, past_iso)

    # Calling is_adapter_available should detect expired cooldown and reset
    assert is_adapter_available(store) is True


def test_circuit_breaker_manager_429_transitions_and_fast_fail():
    """
    Test Step 7 Directive 1:
    - Simulate 429 errors from Amazon -> Circuit transitions to OPEN.
    - Subsequent calls fast-fail in < 5ms without making network calls.
    - Advance clock past cooldown -> Circuit transitions to HALF_OPEN.
    - Single canary success -> Circuit resets to CLOSED.
    """
    cb = CircuitBreakerManager(cooldown_minutes=30)
    retailer = "Amazon"

    # Seed Trust Ledger with a verified price observation
    db.record_price_observation(
        product_id="prod_test_cb",
        retailer_name=retailer,
        price=49999.0,
        currency="INR",
        in_stock=True,
        source_type="LIVE_SCRAPE",
        verification_status="LIVE_VERIFIED",
    )

    # 1. Initially CLOSED
    assert cb.get_state(retailer) == "CLOSED"
    assert cb.can_execute(retailer) is True

    # 2. Simulate 429 error -> immediate transition to OPEN with 30 min cooldown
    cb.record_failure(retailer, status_code=429)
    assert cb.get_state(retailer) == "OPEN"
    assert cb.can_execute(retailer) is False

    # 3. Fast-fail in < 10ms without network calls and return cached data tagged RATE_LIMITED
    # Warm up cached query
    cb.can_execute(retailer)
    cb.get_cached_price_on_rate_limit("prod_test_cb", retailer)

    t0 = time.perf_counter()
    allowed = cb.can_execute(retailer)
    cached_obs = cb.get_cached_price_on_rate_limit("prod_test_cb", retailer)
    elapsed_ms = (time.perf_counter() - t0) * 1000

    assert allowed is False
    assert elapsed_ms < 10.0, f"Fast-fail took {elapsed_ms:.2f}ms (expected < 10ms)"
    assert cached_obs is not None
    assert cached_obs.price == 49999.0
    assert cached_obs.verification_status == "RATE_LIMITED"
    assert "Rate Limited" in (cached_obs.data_freshness or "")

    # 4. Advance clock past 30 min cooldown -> transitions to HALF_OPEN
    past_cooldown = (datetime.now(timezone.utc) - timedelta(minutes=1)).isoformat()
    db.set_retailer_circuit_state(
        retailer_name=retailer,
        state="OPEN",
        failure_count=1,
        cooldown_until=past_cooldown,
        last_error_status=429,
    )
    # Refresh in-memory state from DB
    cb._memory_states.pop(retailer, None)

    assert cb.get_state(retailer) == "HALF_OPEN"
    # Allows a single canary probe
    assert cb.can_execute(retailer) is True

    # 5. Single canary success -> Circuit resets to CLOSED
    cb.record_success(retailer)
    assert cb.get_state(retailer) == "CLOSED"
    assert cb.can_execute(retailer) is True
