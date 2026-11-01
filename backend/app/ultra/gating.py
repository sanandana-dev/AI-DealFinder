"""
ULTRA-tier gating and unified 403 error contract.

Security invariants:
  * Plan is resolved server-side only - never from query string, headers
    (x-user-plan), request body, or client storage.
  * Unauthenticated callers receive 401 (raised by `get_current_user`).
  * Authenticated non-ULTRA callers receive the exact 403 payload defined below.

The payload shape is intentionally distinct from FastAPI's default
{"detail": ...} so frontends can branch on it unambiguously.
"""
from __future__ import annotations

from typing import Any, Callable, Dict, Optional

from fastapi import Depends, Request
from fastapi.responses import JSONResponse

from ..auth import get_current_user, get_user_plan_from_db
from ..plans import PLAN_ULTRA

UPGRADE_URL = "/pricing"
ULTRA_FORBIDDEN_PAYLOAD = {
    "error": "FORBIDDEN",
    "message": "Ultra subscription required to access Buyer Intelligence features.",
    "upgrade_url": UPGRADE_URL,
}


class UltraAccessError(Exception):
    """Raised whenever a non-ULTRA caller touches a Buyer Intelligence feature."""

    def __init__(self, message: Optional[str] = None):
        self.message = message
        super().__init__(message or ULTRA_FORBIDDEN_PAYLOAD["message"])


async def ultra_access_exception_handler(
    request: Request, exc: UltraAccessError
) -> JSONResponse:
    return JSONResponse(status_code=403, content=ULTRA_FORBIDDEN_PAYLOAD)


def require_ultra(user: Dict[str, Any] = Depends(get_current_user)) -> Dict[str, Any]:
    """FastAPI dependency: authenticated caller MUST hold the ULTRA plan."""
    plan = get_user_plan_from_db(user)
    if plan != PLAN_ULTRA:
        raise UltraAccessError()

    # Check subscription expiration if present on user record
    expires_at = user.get("plan_expires_at") or user.get("tier_expires_at")
    if expires_at:
        try:
            from datetime import datetime, timezone
            dt = datetime.fromisoformat(str(expires_at).replace("Z", "+00:00"))
            if dt.tzinfo is None:
                dt = dt.replace(tzinfo=timezone.utc)
            if datetime.now(timezone.utc) > dt:
                raise UltraAccessError("Ultra subscription has expired.")
        except UltraAccessError:
            raise
        except Exception:
            pass

    return user


def register_ultra_handlers(app) -> None:
    app.add_exception_handler(UltraAccessError, ultra_access_exception_handler)