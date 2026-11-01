"""
Security tests for the ULTRA Buyer Intelligence API surface.

Invariants under test:
  * Unauthenticated callers -> 401 on every /api/ultra route.
  * Authenticated FREE/PRO callers -> exact 403 payload on every route.
  * Client-supplied plan signals (x-user-plan header, ?plan= query, JSON body)
    are never trusted - a PRO caller stays FORBIDDEN even when faking ULTRA.
  * Authenticated ULTRA callers -> 200.
"""
import uuid

import pytest
from fastapi.testclient import TestClient

from app import db
from app.main import app

client = TestClient(app)

FORBIDDEN = {
    "error": "FORBIDDEN",
    "message": "Ultra subscription required to access Buyer Intelligence features.",
    "upgrade_url": "/pricing",
}

ROUTES = [
    ("GET", "/api/ultra/intelligence/product/nope"),
    ("GET", "/api/ultra/savings/nope"),
    ("POST", "/api/ultra/cart/optimize"),
    ("GET", "/api/ultra/profile"),
    ("PUT", "/api/ultra/profile"),
    ("POST", "/api/ultra/profile/reset"),
    ("PATCH", "/api/ultra/profile/toggle"),
]

_PLAN_USERS = {
    "free": "free@gmail.com",
    "pro": "pro@gmail.com",
    "ultra": "ultra@gmail.com",
}


@pytest.fixture()
def seeded_user():
    tag = uuid.uuid4().hex[:8]
    created = {}

    def _seed(plan: str):
        email = _PLAN_USERS[plan]
        user = db.get_user_by_email(email)
        if not user:
            user = db.create_user(
                user_id=f"ultra-sec-{tag}-{plan}",
                email=email,
                password_hash="test",
                tier=plan,
            )
        else:
            db.update_user_tier(user["user_id"], plan)
            user = db.get_user_by_email(email)
        created[plan] = user
        return user

    yield _seed

    for user in created.values():
        try:
            db.delete_user(user["user_id"])
        except Exception:
            pass


def _login(email: str) -> str:
    resp = client.post("/api/v1/auth/login", json={"email": email})
    assert resp.status_code == 200, resp.text
    return resp.json()["token"]


def _call(method: str, path: str, headers=None, json_body=None):
    return client.request(
        method,
        path,
        headers=headers or {},
        json=json_body,
    )


@pytest.mark.parametrize("method,path", ROUTES)
def test_unauthenticated_is_401(seeded_user, method, path):
    resp = _call(method, path)
    assert resp.status_code == 401, (method, path, resp.text)


@pytest.mark.parametrize("plan", ["free", "pro"])
@pytest.mark.parametrize("method,path", ROUTES)
def test_non_ultra_forbidden_exact_payload(seeded_user, plan, method, path):
    seeded_user(plan)
    token = _login(_PLAN_USERS[plan])
    headers = {"Authorization": f"Bearer {token}"}
    body = (
        {"target_budget": 50000, "items": [{"product_id": "x"}]}
        if method == "POST" and path.endswith("cart/optimize")
        else ({"enabled": True} if method == "PATCH" else (
            {"preferred_brands": ["Dell"]} if method == "PUT" else None))
    )
    resp = _call(method, path, headers=headers, json_body=body)
    assert resp.status_code == 403, (method, path, resp.text)
    assert resp.json() == FORBIDDEN


@pytest.mark.parametrize("method,path", ROUTES)
def test_client_plan_signals_never_trusted(seeded_user, method, path):
    """A PRO caller remains FORBIDDEN even when forging x-user-plan/?plan=."""
    seeded_user("pro")
    token = _login("pro@gmail.com")

    calls = [
        ("fake_header", {"x-user-plan": "ultra"}),
        ("fake_query", {"x-user-plan": "ultra"}),
    ]
    for _name, extra in calls:
        headers = {"Authorization": f"Bearer {token}", **extra}
        qs = "?plan=ultra" if method == "GET" else ""
        body = (
            {"target_budget": 1, "items": [{"product_id": "x"}],
             "plan": "ultra"}
            if method == "POST" and path.endswith("cart/optimize") else
            ({"enabled": True, "plan": "ultra"} if method == "PATCH" else (
                {"preferred_brands": [], "plan": "ultra"} if method == "PUT" else None))
        )
        resp = _call(method, path + qs, headers=headers, json_body=body)
        assert resp.status_code == 403, (method, path, _name, resp.text)
        assert resp.json() == FORBIDDEN


def test_ultra_user_reaches_endpoints(seeded_user):
    seeded_user("ultra")
    token = _login("ultra@gmail.com")
    headers = {"Authorization": f"Bearer {token}"}

    resp = _call("GET", "/api/ultra/profile", headers=headers)
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["budget_sensitivity"] == "medium"
    assert body["personalization_enabled"] is True

    resp = _call(
        "PUT",
        "/api/ultra/profile",
        headers=headers,
        json_body={"preferred_brands": ["Asus", "Lenovo"]},
    )
    assert resp.status_code == 200, resp.text
    assert "Asus" in resp.json()["profile"]["preferred_brands"]

    resp = _call("POST", "/api/ultra/profile/reset", headers=headers)
    assert resp.status_code == 200
    assert resp.json()["profile"]["preferred_brands"] == []

    resp = _call(
        "PATCH", "/api/ultra/profile/toggle", headers=headers,
        json_body={"enabled": False},
    )
    assert resp.status_code == 200
    assert resp.json()["personalization_enabled"] is False

    resp = _call(
        "POST",
        "/api/ultra/cart/optimize",
        headers=headers,
        json_body={
            "target_budget": 100000,
            "strategy": "balanced",
            "items": [{"product_id": "some-product", "listed_price": 50000}],
        },
    )
    # product does not exist in catalog -> chosen item may still be packed using
    # listed_price; API must not 500.
    assert resp.status_code == 200, resp.text

    resp = _call("GET", "/api/ultra/savings/nope", headers=headers)
    assert resp.status_code == 200, resp.text
    assert resp.json()["status"] == "DATA_UNAVAILABLE"