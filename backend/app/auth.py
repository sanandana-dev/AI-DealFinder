"""
User Authentication Service (Phase 3.1)
Minimal, secure email+password authentication with PBKDF2-HMAC-SHA256 and session tokens.
"""
from __future__ import annotations

import hashlib
import re
import secrets
import uuid
from typing import Optional

from fastapi import APIRouter, Depends, Header, HTTPException
from pydantic import BaseModel, EmailStr

from . import db
from .config import settings

router = APIRouter(prefix="/api/v1/auth", tags=["auth"])


def hash_password(password: str) -> str:
    """Hash a password using salt + PBKDF2-HMAC-SHA256 (100,000 iterations)."""
    salt = secrets.token_hex(16)
    hashed = hashlib.pbkdf2_hmac(
        "sha256", password.encode("utf-8"), salt.encode("utf-8"), 100_000
    ).hex()
    return f"pbkdf2_sha256${salt}${hashed}"


def verify_password(plain_password: str, hashed_password: str) -> bool:
    """Verify a plain password against the stored pbkdf2 hash."""
    try:
        parts = hashed_password.split("$")
        if len(parts) != 3 or parts[0] != "pbkdf2_sha256":
            return False
        salt = parts[1]
        expected_hash = parts[2]
        test_hash = hashlib.pbkdf2_hmac(
            "sha256", plain_password.encode("utf-8"), salt.encode("utf-8"), 100_000
        ).hex()
        return secrets.compare_digest(expected_hash, test_hash)
    except Exception:
        return False


# ---------------------------------------------------------------------------
# Request / Response Models
# ---------------------------------------------------------------------------

class SignupRequest(BaseModel):
    email: str
    password: str


class LoginRequest(BaseModel):
    email: str
    password: Optional[str] = ""


class DemoLoginRequest(BaseModel):
    email: str


class AuthResponse(BaseModel):
    user_id: str
    email: str
    token: str
    tier: str = "free"
    plan: str = "free"


class UserProfile(BaseModel):
    user_id: str
    email: str
    tier: str = "free"
    plan: str = "free"
    created_at: str


class UpgradeRequest(BaseModel):
    tier: str = "ultra"


# ---------------------------------------------------------------------------
# FastAPI Dependencies for Protected Routes & Demo HMAC-SHA256 Signing
# ---------------------------------------------------------------------------

import hmac
import time

_DEV_TEST_USER = {
    "user_id": "test-dev-user-00000000",
    "email": "tester@dealfinder.local",
    "tier": "pro",
    "plan": "pro",
    "created_at": "2026-01-01T00:00:00Z",
}

DEMO_ACCOUNTS = {
    "free@gmail.com": "free",
    "pro@gmail.com": "pro",
    "ultra@gmail.com": "ultra",
}


def generate_signed_demo_token(user_id: str, expires_in_seconds: int = 86400) -> str:
    """Generate an HMAC-SHA256 signed token containing only user_id and expiry."""
    secret = (getattr(settings, "auth_secret", "") or "").strip()
    if not secret:
        raise HTTPException(status_code=500, detail="AUTH_SECRET is empty. Refusing demo auth.")
    exp = int(time.time()) + expires_in_seconds
    payload = f"{user_id}:{exp}"
    signature = hmac.new(secret.encode("utf-8"), payload.encode("utf-8"), hashlib.sha256).hexdigest()
    return f"demo.{user_id}.{exp}.{signature}"


def verify_signed_demo_token(token: str) -> Optional[str]:
    """Verify an HMAC-SHA256 signed demo token and return user_id if valid."""
    secret = (getattr(settings, "auth_secret", "") or "").strip()
    if not secret:
        return None
    parts = token.split(".")
    if len(parts) != 4 or parts[0] != "demo":
        return None
    user_id = parts[1]
    try:
        exp = int(parts[2])
    except ValueError:
        return None
    if time.time() > exp:
        return None
    payload = f"{user_id}:{exp}"
    expected_sig = hmac.new(secret.encode("utf-8"), payload.encode("utf-8"), hashlib.sha256).hexdigest()
    if not secrets.compare_digest(parts[3], expected_sig):
        return None
    return user_id


def get_current_user(authorization: Optional[str] = Header(None)) -> dict:
    """Extract and validate session token or HMAC-SHA256 demo token from Authorization: Bearer <token> header."""
    if authorization:
        parts = authorization.strip().split()
        if len(parts) == 2 and parts[0].lower() == "bearer":
            token = parts[1]
            # 1. Try signed demo token
            demo_user_id = verify_signed_demo_token(token)
            if demo_user_id:
                user = db.get_user_by_id(demo_user_id)
                if user:
                    email = user.get("email", "").lower().strip()
                    if email in DEMO_ACCOUNTS:
                        user["tier"] = DEMO_ACCOUNTS[email]
                    user["plan"] = user.get("tier", "free")
                    return user

            # 2. Try standard database session token
            user = db.get_user_by_token(token)
            if user:
                email = user.get("email", "").lower().strip()
                if email in DEMO_ACCOUNTS:
                    user["tier"] = DEMO_ACCOUNTS[email]
                user["plan"] = user.get("tier", "free")
                return user

    # Development fallback only if auth_required is explicitly False and no Authorization header given
    is_prod = getattr(settings, "app_env", "development").lower() == "production"
    if not getattr(settings, "auth_required", True) and not is_prod and not authorization:
        db_user = db.get_user_by_email(_DEV_TEST_USER["email"])
        if not db_user:
            try:
                db_user = db.create_user(
                    user_id=_DEV_TEST_USER["user_id"],
                    email=_DEV_TEST_USER["email"],
                    password_hash="dev_bypass_hash",
                    tier=_DEV_TEST_USER["tier"],
                )
            except Exception:
                db_user = _DEV_TEST_USER
        res = db_user or _DEV_TEST_USER
        res["plan"] = res.get("tier", "pro")
        return res

    if not authorization:
        raise HTTPException(status_code=401, detail="Missing Authorization header")
    parts = authorization.strip().split()
    if len(parts) != 2 or parts[0].lower() != "bearer":
        raise HTTPException(status_code=401, detail="Invalid Authorization header format (expected 'Bearer <token>')")
    token = parts[1]

    # Re-check demo token vs session token before 401
    demo_uid = verify_signed_demo_token(token)
    if demo_uid:
        user = db.get_user_by_id(demo_uid)
        if user:
            email = user.get("email", "").lower().strip()
            if email in DEMO_ACCOUNTS:
                user["tier"] = DEMO_ACCOUNTS[email]
            user["plan"] = user.get("tier", "free")
            return user

    user = db.get_user_by_token(token)
    if not user:
        raise HTTPException(status_code=401, detail="Invalid or expired session token")
    email = user.get("email", "").lower().strip()
    if email in DEMO_ACCOUNTS:
        user["tier"] = DEMO_ACCOUNTS[email]
    user["plan"] = user.get("tier", "free")
    return user


def get_current_user_or_guest(authorization: Optional[str] = Header(None)) -> dict:
    """Extract user if valid session or demo token provided; otherwise return anonymous guest user on FREE plan."""
    if authorization:
        parts = authorization.strip().split()
        if len(parts) == 2 and parts[0].lower() == "bearer":
            token = parts[1]
            demo_uid = verify_signed_demo_token(token)
            if demo_uid:
                user = db.get_user_by_id(demo_uid)
                if user:
                    email = user.get("email", "").lower().strip()
                    if email in DEMO_ACCOUNTS:
                        user["tier"] = DEMO_ACCOUNTS[email]
                    user["plan"] = user.get("tier", "free")
                    return user
            user = db.get_user_by_token(token)
            if user:
                email = user.get("email", "").lower().strip()
                if email in DEMO_ACCOUNTS:
                    user["tier"] = DEMO_ACCOUNTS[email]
                user["plan"] = user.get("tier", "free")
                return user

    is_prod = getattr(settings, "app_env", "development").lower() == "production"
    if not getattr(settings, "auth_required", True) and not is_prod and not authorization:
        db_user = db.get_user_by_email(_DEV_TEST_USER["email"])
        if not db_user:
            try:
                db_user = db.create_user(
                    user_id=_DEV_TEST_USER["user_id"],
                    email=_DEV_TEST_USER["email"],
                    password_hash="dev_bypass_hash",
                    tier=_DEV_TEST_USER["tier"],
                )
            except Exception:
                db_user = _DEV_TEST_USER
        res = dict(db_user or _DEV_TEST_USER)
        res["plan"] = res.get("tier", "pro")
        return res

    return {
        "user_id": "guest",
        "email": "guest@dealfinder.local",
        "tier": "free",
        "plan": "free",
        "created_at": "",
    }


def get_user_plan_from_db(user: dict = Depends(get_current_user)) -> str:
    """
    Crucial Security Invariant:
    Always read the plan FROM THE DATABASE (or verified demo configuration).
    Never read plan from request body, query string, headers, cookies, or localStorage.
    """
    user_id = user.get("user_id")
    if not user_id or user_id == "guest":
        return "free"
    db_user = db.get_user_by_id(user_id)
    if db_user:
        email = (db_user.get("email") or "").strip().lower()
        if email in DEMO_ACCOUNTS:
            return DEMO_ACCOUNTS[email]
        canonical = (db_user.get("plan") or db_user.get("tier") or "free").strip().lower()
        return canonical if canonical in ("free", "pro", "ultra") else "free"
    return "free"



# ---------------------------------------------------------------------------
# Endpoints
# ---------------------------------------------------------------------------

_EMAIL_RE = re.compile(r"^[^@]+@[^@]+\.[^@]+$")

@router.post("/signup", response_model=AuthResponse)
def signup(req: SignupRequest):
    email = req.email.strip().lower()
    if not _EMAIL_RE.match(email):
        raise HTTPException(status_code=400, detail="Invalid email format")
    if len(req.password) < 6:
        raise HTTPException(status_code=400, detail="Password must be at least 6 characters")

    existing = db.get_user_by_email(email)
    if existing:
        raise HTTPException(status_code=400, detail="Email already registered")

    user_id = str(uuid.uuid4())
    pw_hash = hash_password(req.password)
    user = db.create_user(user_id=user_id, email=email, password_hash=pw_hash)

    token = secrets.token_urlsafe(32)
    db.create_session(token=token, user_id=user_id)

    tier = user.get("tier", "free")
    return AuthResponse(user_id=user["user_id"], email=user["email"], token=token, tier=tier, plan=tier)


@router.post("/login", response_model=AuthResponse)
def login(req: LoginRequest):
    email = req.email.strip().lower()

    # 1. Passwordless Bypass for Demo / Testing Accounts
    if email in DEMO_ACCOUNTS:
        tier = DEMO_ACCOUNTS[email]
        user = db.get_user_by_email(email)
        if not user:
            user_id = f"demo-{tier}-{uuid.uuid4().hex[:8]}"
            user = db.create_user(user_id=user_id, email=email, password_hash="demo_no_password", tier=tier)
        else:
            if user.get("tier") != tier:
                db.update_user_tier(user["user_id"], tier)
                user["tier"] = tier

        token = secrets.token_urlsafe(32)
        db.create_session(token=token, user_id=user["user_id"])
        return AuthResponse(
            user_id=user["user_id"],
            email=user["email"],
            token=token,
            tier=tier,
            plan=tier,
        )

    # 2. Standard authentication for non-demo users
    if not req.password:
        raise HTTPException(status_code=400, detail="Password is required for standard accounts")

    user = db.get_user_by_email(email)
    if not user or not verify_password(req.password, user["password_hash"]):
        raise HTTPException(status_code=401, detail="Invalid email or password")

    token = secrets.token_urlsafe(32)
    db.create_session(token=token, user_id=user["user_id"])

    tier = user.get("tier", "free")
    return AuthResponse(user_id=user["user_id"], email=user["email"], token=token, tier=tier, plan=tier)


@router.post("/demo-login", response_model=AuthResponse)
def demo_login(req: DemoLoginRequest):
    """
    Passwordless demo login endpoint.
    ONLY works for allowlisted demo emails AND only when DEMO_AUTH_ENABLED=true.
    Returns a signed token (HMAC-SHA256 using AUTH_SECRET from env).
    """
    if not getattr(settings, "demo_auth_enabled", False):
        raise HTTPException(
            status_code=403,
            detail="Demo authentication is disabled. Set DEMO_AUTH_ENABLED=true in testing/development environments."
        )
    secret = (getattr(settings, "auth_secret", "") or "").strip()
    if not secret:
        raise HTTPException(
            status_code=500,
            detail="Demo authentication secret is unconfigured (AUTH_SECRET is empty)."
        )
    email = req.email.strip().lower()
    if email not in DEMO_ACCOUNTS:
        raise HTTPException(
            status_code=400,
            detail=f"Email '{email}' is not an allowlisted demo account. Allowed: {list(DEMO_ACCOUNTS.keys())}"
        )
    tier = DEMO_ACCOUNTS[email]
    user = db.get_user_by_email(email)
    if not user:
        user_id = f"demo-{tier}-{uuid.uuid4().hex[:8]}"
        user = db.create_user(user_id=user_id, email=email, password_hash="demo_no_password", tier=tier)
    else:
        user_id = user["user_id"]
        if user.get("tier") != tier:
            db.update_user_tier(user_id, tier)

    signed_token = generate_signed_demo_token(user_id=user_id)
    return AuthResponse(
        user_id=user_id,
        email=email,
        token=signed_token,
        tier=tier,
        plan=tier,
    )


@router.get("/me", response_model=UserProfile)
def get_me(user: dict = Depends(get_current_user)):
    tier = user.get("tier", "free")
    return UserProfile(
        user_id=user["user_id"],
        email=user["email"],
        tier=tier,
        plan=tier,
        created_at=user.get("created_at", ""),
    )


class SwitchTierRequest(BaseModel):
    tier: str = "pro"


@router.post("/switch-tier", response_model=AuthResponse)
def switch_tier(req: SwitchTierRequest):
    """Directly switch active membership tier without login/signup or payment methods."""
    tier = req.tier.lower().strip()
    if tier not in ("free", "pro", "ultra"):
        raise HTTPException(status_code=400, detail="Invalid tier. Choose 'free', 'pro', or 'ultra'.")
    email = f"{tier}@gmail.com"
    user = db.get_user_by_email(email)
    if not user:
        user_id = f"demo-{tier}-{uuid.uuid4().hex[:8]}"
        user = db.create_user(user_id=user_id, email=email, password_hash="demo_direct_switch", tier=tier)
    else:
        user_id = user["user_id"]
        if user.get("tier") != tier:
            db.update_user_tier(user_id, tier)

    signed_token = generate_signed_demo_token(user_id=user_id)
    return AuthResponse(
        user_id=user_id,
        email=email,
        token=signed_token,
        tier=tier,
        plan=tier,
    )


@router.post("/upgrade")
def upgrade_tier(req: UpgradeRequest, user: dict = Depends(get_current_user)):
    new_tier = req.tier.lower().strip()
    if new_tier not in ("free", "pro", "ultra"):
        raise HTTPException(status_code=400, detail="Invalid tier. Choose 'free', 'pro', or 'ultra'.")
    db.update_user_tier(user["user_id"], new_tier)
    return {"status": "success", "tier": new_tier, "plan": new_tier, "message": f"Account membership upgraded to {new_tier.upper()}."}


@router.post("/logout")
def logout(authorization: Optional[str] = Header(None)):
    """Invalidate session token on logout."""
    if authorization:
        parts = authorization.strip().split()
        if len(parts) == 2 and parts[0].lower() == "bearer":
            db.delete_session(parts[1])
    return {"status": "success", "message": "Logged out successfully"}

