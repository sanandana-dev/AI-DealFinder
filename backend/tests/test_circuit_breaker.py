from datetime import datetime, timedelta, timezone
import pytest

from app import db
from app.services.circuit_breaker import is_adapter_available, record_adapter_result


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
