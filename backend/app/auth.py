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
    password: str


class AuthResponse(BaseModel):
    user_id: str
    email: str
    token: str
    tier: str = "free"


class UserProfile(BaseModel):
    user_id: str
    email: str
    tier: str = "free"
    created_at: str


class UpgradeRequest(BaseModel):
    tier: str = "ultra"


# ---------------------------------------------------------------------------
# FastAPI Dependency for Protected Routes
# ---------------------------------------------------------------------------

def get_current_user(authorization: Optional[str] = Header(None)) -> dict:
    """Extract and validate session token from Authorization: Bearer <token> header."""
    if not authorization:
        raise HTTPException(status_code=401, detail="Missing Authorization header")
    parts = authorization.strip().split()
    if len(parts) != 2 or parts[0].lower() != "bearer":
        raise HTTPException(status_code=401, detail="Invalid Authorization header format (expected 'Bearer <token>')")
    token = parts[1]
    user = db.get_user_by_token(token)
    if not user:
        raise HTTPException(status_code=401, detail="Invalid or expired session token")
    return user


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

    return AuthResponse(user_id=user["user_id"], email=user["email"], token=token, tier=user.get("tier", "free"))


@router.post("/login", response_model=AuthResponse)
def login(req: LoginRequest):
    email = req.email.strip().lower()
    user = db.get_user_by_email(email)
    if not user or not verify_password(req.password, user["password_hash"]):
        raise HTTPException(status_code=401, detail="Invalid email or password")

    token = secrets.token_urlsafe(32)
    db.create_session(token=token, user_id=user["user_id"])

    return AuthResponse(user_id=user["user_id"], email=user["email"], token=token, tier=user.get("tier", "free"))


@router.get("/me", response_model=UserProfile)
def get_me(user: dict = Depends(get_current_user)):
    return UserProfile(
        user_id=user["user_id"],
        email=user["email"],
        tier=user.get("tier", "free"),
        created_at=user.get("created_at", ""),
    )


@router.post("/upgrade")
def upgrade_tier(req: UpgradeRequest, user: dict = Depends(get_current_user)):
    new_tier = req.tier.lower().strip()
    if new_tier not in ("free", "pro", "ultra"):
        raise HTTPException(status_code=400, detail="Invalid tier. Choose 'free', 'pro', or 'ultra'.")
    db.update_user_tier(user["user_id"], new_tier)
    return {"status": "success", "tier": new_tier, "message": f"Account membership upgraded to {new_tier.upper()}."}


@router.post("/logout")
def logout(authorization: Optional[str] = Header(None)):
    """Invalidate session token on logout."""
    if authorization:
        parts = authorization.strip().split()
        if len(parts) == 2 and parts[0].lower() == "bearer":
            db.delete_session(parts[1])
    return {"status": "success", "message": "Logged out successfully"}
