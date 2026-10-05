"""
Pytest configuration for DealFinder test suite.
"""
import pytest
from app.config import settings


@pytest.fixture(autouse=True)
def _setup_test_env(monkeypatch, request):
    """
    Configure test environment.
    Enforces auth_required by default, and supplies Pro user context for legacy unit tests
    (like test_ask_dealfinder.py and test_phase4.py) that test algorithms without explicit auth.
    """
    monkeypatch.setattr(settings, "auth_required", True)

    test_file = request.node.fspath.basename if hasattr(request.node, "fspath") else ""
    if test_file in ("test_ask_dealfinder.py", "test_phase4.py", "test_conversational_advisor.py"):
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
