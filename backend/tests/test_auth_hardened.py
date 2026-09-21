import pytest
from datetime import datetime, timedelta, timezone
from fastapi.testclient import TestClient
from app.main import app
from app import db


@pytest.fixture(autouse=True)
def isolated_db(tmp_path, monkeypatch):
    monkeypatch.setattr(db, "DB_PATH", tmp_path / "test_auth_hard.db")
    db.init_db()
    yield


def test_auth_lifecycle():
    """Verify signup, login, protected /me route, and logout."""
    client = TestClient(app)

    # 1. Signup
    signup_res = client.post(
        "/api/v1/auth/signup",
        json={"email": "buyer@example.com", "password": "securepassword123"},
    )
    assert signup_res.status_code == 200
    data = signup_res.json()
    token = data["token"]
    assert token

    # 2. Access protected route
    me_res = client.get("/api/v1/auth/me", headers={"Authorization": f"Bearer {token}"})
    assert me_res.status_code == 200
    assert me_res.json()["email"] == "buyer@example.com"

    # 3. Invalid password
    bad_login = client.post(
        "/api/v1/auth/login",
        json={"email": "buyer@example.com", "password": "wrongpassword"},
    )
    assert bad_login.status_code == 401

    # 4. Logout invalidates session
    logout_res = client.post("/api/v1/auth/logout", headers={"Authorization": f"Bearer {token}"})
    assert logout_res.status_code == 200

    # 5. Token is now invalid
    me_after_logout = client.get("/api/v1/auth/me", headers={"Authorization": f"Bearer {token}"})
    assert me_after_logout.status_code == 401


def test_session_expiration():
    """Verify that expired sessions are rejected."""
    # Create user
    user = db.create_user("u1", "expired@example.com", "hash")
    # Create session expired 1 hour ago
    expired_token = "expired_tok_123"
    db.create_session(expired_token, "u1", duration_days=-1)

    # get_user_by_token should return None
    assert db.get_user_by_token(expired_token) is None
