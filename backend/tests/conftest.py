"""
Pytest configuration for DealFinder test suite.
"""
from datetime import datetime, timezone
from pathlib import Path
import socket
import pytest

from app.config import settings
from app import db as db_module


@pytest.fixture(autouse=True)
def isolated_db(tmp_path, monkeypatch):
    """Provide a pristine isolated SQLite database for tests touching the DB."""
    db_file = tmp_path / "test_isolated.db"
    monkeypatch.setattr(db_module, "DB_PATH", db_file)
    db_module.init_db()
    yield db_file


@pytest.fixture(autouse=True)
def block_external_network(request, monkeypatch):
    """Autouse fixture that fails any test attempting real network access unless marked live."""
    if "live" in request.keywords:
        yield
        return

    orig_connect = socket.socket.connect

    def guarded_connect(self, address):
        host = address[0] if isinstance(address, tuple) and len(address) > 0 else None
        if host in ("127.0.0.1", "localhost", "::1", "0.0.0.0"):
            return orig_connect(self, address)
        raise RuntimeError(f"Real external network access disabled during tests: attempted connect to {address}")

    monkeypatch.setattr(socket.socket, "connect", guarded_connect)
    yield


@pytest.fixture(autouse=True)
def _setup_test_env(monkeypatch, request):
    """
    Configure test environment.
    Enforces auth_required by default, and supplies Pro user context for legacy unit tests
    (like test_ask_dealfinder.py and test_phase4.py) that test algorithms without explicit auth.
    """
    monkeypatch.setattr(settings, "auth_required", True)

    test_file = request.node.fspath.basename if hasattr(request.node, "fspath") else ""
    if test_file in ("test_ask_dealfinder.py", "test_phase4.py", "test_conversational_advisor.py", "test_ask_actions.py"):
        from app.auth import get_current_user_or_guest
        from app.main import app
        app.dependency_overrides[get_current_user_or_guest] = lambda: {
            "user_id": "test-pro-user",
            "email": "pro@gmail.com",
            "tier": "pro",
            "plan": "pro",
        }
        yield
        app.dependency_overrides.pop(get_current_user_or_guest, None)
    else:
        yield
