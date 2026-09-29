"""
Short-lived person image management with TTL auto-purge and explicit deletion.
"""
from __future__ import annotations

import logging
import os
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Optional, Tuple

from ... import db
from ...config import settings
from ..image_pipeline import process_image

logger = logging.getLogger("dealfinder.tryon.person")

PERSON_DIR = Path(__file__).resolve().parent.parent.parent / "data" / "tryon" / "persons"
PERSON_DIR.mkdir(parents=True, exist_ok=True)


def save_person_image(
    raw_data: bytes,
    session_id: str = "default",
    ttl_minutes: Optional[int] = None,
) -> Tuple[str, str, int, int]:
    """Processes, sanitizes, and persists a person photo.

    Returns:
        (person_id, person_hash, width, height)
    """
    ttl = ttl_minutes or getattr(settings, "tryon_person_ttl_minutes", 30)
    # Sanitize and downscale person image to max 1024px long side
    sanitized_bytes, p_hash, w, h = process_image(
        raw_data,
        max_long_side=1024,
        min_short_side=384,
        output_format="JPEG",
        quality=90,
    )

    person_id = f"p_{uuid.uuid4().hex}"
    file_path = PERSON_DIR / f"{person_id}.jpg"
    file_path.write_bytes(sanitized_bytes)

    now = datetime.now(timezone.utc)
    expires_at = now + timedelta(minutes=ttl)

    # Persist in DB
    db.save_tryon_person(
        person_id=person_id,
        session_id=session_id,
        person_hash=p_hash,
        image_path=str(file_path),
        width=w,
        height=h,
        created_at=now.isoformat(),
        expires_at=expires_at.isoformat(),
    )

    return person_id, p_hash, w, h


def get_person_bytes(person_id: str) -> Optional[bytes]:
    """Retrieves sanitized person bytes if not expired."""
    purge_expired_persons()
    rec = db.get_tryon_person(person_id)
    if not rec:
        return None
    file_path = Path(rec["image_path"])
    if file_path.exists():
        return file_path.read_bytes()
    return None


def delete_person(person_id: str) -> bool:
    """Explicitly deletes a stored person photo and DB record."""
    rec = db.get_tryon_person(person_id)
    if rec:
        file_path = Path(rec["image_path"])
        if file_path.exists():
            try:
                file_path.unlink()
            except OSError as e:
                logger.warning("Failed to remove person file %s: %s", file_path, e)
    return db.delete_tryon_person(person_id)


def purge_expired_persons() -> int:
    """Deletes all person images whose TTL has passed."""
    expired_rows = db.get_expired_tryon_persons()
    count = 0
    for row in expired_rows:
        path = Path(row["image_path"])
        if path.exists():
            try:
                path.unlink()
            except OSError:
                pass
        db.delete_tryon_person(row["id"])
        count += 1
    return count
