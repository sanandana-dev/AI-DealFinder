"""
Tests for Phase 3.1: User Authentication (backend/app/auth.py).
"""
import os
import sys
import pytest
from fastapi.testclient import TestClient

sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))

from app.main import app
from app import db as db_module
from app.auth import hash_password, verify_password


@pytest.fixture(autouse=True)
def isolated_db(tmp_path, monkeypatch):
    monkeypatch.setattr(db_module, "DB_PATH", tmp_path / "test_auth.db")
    db_module.init_db()
    yield


client = TestClient(app)


def test_password_hashing_and_verification():
    pw = "SuperSecret123!"
    hashed = hash_password(pw)
    assert hashed != pw
    assert hashed.startswith("pbkdf2_sha256$")
    assert verify_password(pw, hashed) is True
    assert verify_password("WrongPassword", hashed) is False
    assert verify_password("", hashed) is False


def test_signup_success_and_duplicate_handling():
    payload = {"email": "dealhunter@example.com", "password": "password123"}
    resp = client.post("/api/v1/auth/signup", json=payload)
    assert resp.status_code == 200
    data = resp.json()
    assert data["email"] == "dealhunter@example.com"
    assert "token" in data
    assert "user_id" in data

    # Duplicate registration
    dup_resp = client.post("/api/v1/auth/signup", json=payload)
    assert dup_resp.status_code == 400
    assert "already registered" in dup_resp.json()["detail"].lower()


def test_signup_validation_rules():
    # Short password
    r1 = client.post("/api/v1/auth/signup", json={"email": "test@valid.com", "password": "123"})
    assert r1.status_code == 400
    assert "at least 6 characters" in r1.json()["detail"]

    # Invalid email
    r2 = client.post("/api/v1/auth/signup", json={"email": "not-an-email", "password": "validpassword"})
    assert r2.status_code == 400
    assert "invalid email" in r2.json()["detail"].lower()


def test_login_and_protected_me_endpoint():
    # Setup user
    signup_res = client.post(
        "/api/v1/auth/signup",
        json={"email": "member@example.com", "password": "mypassword123"},
    )
    assert signup_res.status_code == 200

    # Login with valid credentials
    login_res = client.post(
        "/api/v1/auth/login",
        json={"email": "member@example.com", "password": "mypassword123"},
    )
    assert login_res.status_code == 200
    token = login_res.json()["token"]

    # Access protected /me route
    me_res = client.get("/api/v1/auth/me", headers={"Authorization": f"Bearer {token}"})
    assert me_res.status_code == 200
    assert me_res.json()["email"] == "member@example.com"

    # Bad login
    bad_res = client.post(
        "/api/v1/auth/login",
        json={"email": "member@example.com", "password": "wrongpassword"},
    )
    assert bad_res.status_code == 401

    # Protected route with bad token
    bad_auth = client.get("/api/v1/auth/me", headers={"Authorization": "Bearer fake_token"})
    assert bad_auth.status_code == 401

    # Protected route with missing header
    no_auth = client.get("/api/v1/auth/me")
    assert no_auth.status_code == 401


def test_auth_bypass_in_development(monkeypatch):
    """Verify that when auth_required is disabled for development, endpoints are accessible without login."""
    from app.config import settings
    monkeypatch.setattr(settings, "auth_required", False)
    monkeypatch.setattr(settings, "app_env", "development")

    # 1. /api/v1/auth/me succeeds without header
    me_res = client.get("/api/v1/auth/me")
    assert me_res.status_code == 200
    assert me_res.json()["email"] == "tester@dealfinder.local"

    # 2. /api/v1/track/mine succeeds without header
    mine_res = client.get("/api/v1/track/mine")
    assert mine_res.status_code == 200
    assert "tracked" in mine_res.json()

    # 3. /api/v1/track succeeds without header
    track_res = client.post(
        "/api/v1/track",
        json={"variant_key": "apple|iphone 16|128gb|none|black|none", "target_price": 69999.0},
    )
    assert track_res.status_code == 200
    assert track_res.json()["status"] == "tracked"

