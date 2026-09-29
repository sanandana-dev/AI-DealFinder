"""
Virtual Try-On job state machine, concurrency control, in-flight deduplication, and timeout reaper.
"""
from __future__ import annotations

import asyncio
import hashlib
import logging
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Dict, Optional, Tuple

from ... import db
from ...config import settings
from .fashn import FashnProvider
from .person import get_person_bytes
from .provider import ProviderStatus, TryOnError, TryOnProvider

logger = logging.getLogger("dealfinder.tryon.jobs")

RESULT_DIR = Path(__file__).resolve().parent.parent.parent / "data" / "tryon" / "results"
RESULT_DIR.mkdir(parents=True, exist_ok=True)

# Provider registry
_PROVIDERS: Dict[str, TryOnProvider] = {
    "fashn": FashnProvider(),
}

# Global semaphore initialized lazily with event loop
_SEMAPHORE: Optional[asyncio.Semaphore] = None
# In-flight task references: job_id -> asyncio.Task
_ACTIVE_TASKS: Dict[str, asyncio.Task] = {}
# In-flight dedup: cache_key -> job_id
_IN_FLIGHT_CACHE_KEYS: Dict[str, str] = {}


def get_semaphore() -> asyncio.Semaphore:
    global _SEMAPHORE
    if _SEMAPHORE is None:
        max_c = getattr(settings, "tryon_max_concurrent", 2)
        _SEMAPHORE = asyncio.Semaphore(max(1, max_c))
    return _SEMAPHORE


def compute_cache_key(
    person_hash: str,
    garment_hash: str,
    category: str,
    provider: str = "fashn",
    quality: str = "high",
) -> str:
    """Deterministic cache key for duplicate request suppression."""
    raw = f"{person_hash}:{garment_hash}:{category.lower().strip()}:{provider.lower().strip()}:{quality}"
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def get_provider(name: Optional[str] = None) -> TryOnProvider:
    prov_name = (name or getattr(settings, "tryon_provider", "fashn")).lower().strip()
    if prov_name not in _PROVIDERS:
        prov_name = "fashn"
    return _PROVIDERS[prov_name]


async def submit_job(
    session_id: str,
    person_id: str,
    garment_id: str,
    category: str = "tops",
    provider_name: Optional[str] = None,
    quality: str = "high",
) -> Dict:
    """Submits or attaches to an existing try-on job."""
    prov = get_provider(provider_name)
    prov_name = prov.name

    # Retrieve person and garment records
    person_rec = db.get_tryon_person(person_id)
    if not person_rec:
        raise ValueError(f"Person record '{person_id}' not found or expired.")

    garment_rec = db.get_tryon_garment(garment_id)
    if not garment_rec:
        raise ValueError(f"Garment record '{garment_id}' not found.")

    person_hash = person_rec["person_hash"]
    garment_hash = garment_rec["garment_hash"]
    cache_key = compute_cache_key(person_hash, garment_hash, category, prov_name, quality)

    # 1. Check existing finished cached job in DB
    cached_job = db.get_tryon_job_by_cache_key(cache_key)
    if cached_job and cached_job["status"] == "done":
        # Check if result file still exists on disk
        res_file = RESULT_DIR / f"{cached_job['id']}.jpg"
        if res_file.exists():
            return cached_job

    # 2. Check in-flight duplicate
    if cache_key in _IN_FLIGHT_CACHE_KEYS:
        in_flight_id = _IN_FLIGHT_CACHE_KEYS[cache_key]
        existing = db.get_tryon_job(in_flight_id)
        if existing and existing["status"] in ("queued", "preparing", "generating"):
            return existing

    job_id = f"job_{uuid.uuid4().hex}"
    now_iso = datetime.now(timezone.utc).isoformat()
    ttl_minutes = getattr(settings, "tryon_result_ttl_minutes", 60)
    expires_at = (datetime.now(timezone.utc) + timedelta(minutes=ttl_minutes)).isoformat()

    job_dict = {
        "id": job_id,
        "session_id": session_id,
        "cache_key": cache_key,
        "person_id": person_id,
        "garment_id": garment_id,
        "category": category,
        "provider": prov_name,
        "status": ProviderStatus.QUEUED.value,
        "progress_pct": 0,
        "cost_units": 1.0,
        "created_at": now_iso,
        "updated_at": now_iso,
        "expires_at": expires_at,
    }
    db.save_tryon_job(job_dict)

    _IN_FLIGHT_CACHE_KEYS[cache_key] = job_id

    # Spawn background worker task
    task = asyncio.create_task(_run_job_lifecycle(job_id, prov, person_id, garment_id, category, cache_key))
    _ACTIVE_TASKS[job_id] = task

    return job_dict


async def _run_job_lifecycle(
    job_id: str,
    provider: TryOnProvider,
    person_id: str,
    garment_id: str,
    category: str,
    cache_key: str,
) -> None:
    timeout_seconds = getattr(settings, "tryon_timeout_seconds", 60.0)
    sem = get_semaphore()

    try:
        async with asyncio.timeout(timeout_seconds):
            async with sem:
                # Preparing phase
                _update_status(job_id, ProviderStatus.PREPARING, progress_pct=15)

                p_bytes = get_person_bytes(person_id)
                if not p_bytes:
                    _fail_job(job_id, TryOnError.INVALID_IMAGE, "Person image could not be loaded or expired.")
                    return

                garment_rec = db.get_tryon_garment(garment_id)
                if not garment_rec or not Path(garment_rec["image_path"]).exists():
                    _fail_job(job_id, TryOnError.GARMENT_IMAGE_UNAVAILABLE, "Garment asset not found on disk.")
                    return

                g_bytes = Path(garment_rec["image_path"]).read_bytes()

                # Submit to provider
                _update_status(job_id, ProviderStatus.GENERATING, progress_pct=30)
                try:
                    prov_job_id = await provider.submit(p_bytes, g_bytes, category)
                except ValueError as ve:
                    err_msg = str(ve)
                    err_code = TryOnError.CONTENT_REJECTED if "content" in err_msg.lower() else TryOnError.INTERNAL_ERROR
                    _fail_job(job_id, err_code, err_msg)
                    return

                # Poll provider until completion or failure
                poll_interval = 1.0
                while True:
                    await asyncio.sleep(poll_interval)
                    res = await provider.poll(prov_job_id)

                    if res.status == ProviderStatus.DONE and res.result_bytes:
                        # Write result image to disk
                        res_file = RESULT_DIR / f"{job_id}.jpg"
                        res_file.write_bytes(res.result_bytes)
                        res_hash = hashlib.sha256(res.result_bytes).hexdigest()
                        res_url = f"/api/v1/tryon/result/{job_id}.jpg"

                        now_iso = datetime.now(timezone.utc).isoformat()
                        db.update_tryon_job(
                            job_id,
                            {
                                "status": ProviderStatus.DONE.value,
                                "progress_pct": 100,
                                "result_url": res_url,
                                "result_hash": res_hash,
                                "completed_at": now_iso,
                                "updated_at": now_iso,
                                "cost_units": res.cost_units,
                            },
                        )
                        break

                    elif res.status == ProviderStatus.FAILED:
                        _fail_job(
                            job_id,
                            res.error_code or TryOnError.INTERNAL_ERROR,
                            res.error_message or "Try-On generation failed at provider.",
                        )
                        break

                    else:
                        pct = max(30, min(95, res.progress_pct))
                        _update_status(job_id, ProviderStatus.GENERATING, progress_pct=pct)

    except asyncio.TimeoutError:
        logger.warning("Try-On job %s exceeded timeout of %.1fs", job_id, timeout_seconds)
        _fail_job(job_id, TryOnError.PROVIDER_TIMEOUT, f"Job timed out after {timeout_seconds} seconds.")
    except Exception as exc:
        logger.exception("Unexpected exception running Try-On job %s: %s", job_id, exc)
        _fail_job(job_id, TryOnError.INTERNAL_ERROR, f"Internal processing error: {exc}")
    finally:
        _ACTIVE_TASKS.pop(job_id, None)
        _IN_FLIGHT_CACHE_KEYS.pop(cache_key, None)


def _update_status(job_id: str, status: ProviderStatus, progress_pct: int) -> None:
    now_iso = datetime.now(timezone.utc).isoformat()
    db.update_tryon_job(
        job_id,
        {
            "status": status.value,
            "progress_pct": progress_pct,
            "updated_at": now_iso,
        },
    )


def _fail_job(job_id: str, error_code: TryOnError, error_message: str) -> None:
    now_iso = datetime.now(timezone.utc).isoformat()
    db.update_tryon_job(
        job_id,
        {
            "status": ProviderStatus.FAILED.value,
            "error_code": error_code.value,
            "error_message": error_message,
            "updated_at": now_iso,
        },
    )


def cancel_job(job_id: str) -> bool:
    task = _ACTIVE_TASKS.get(job_id)
    if task and not task.done():
        task.cancel()
    now_iso = datetime.now(timezone.utc).isoformat()
    db.update_tryon_job(
        job_id,
        {
            "status": ProviderStatus.CANCELLED.value,
            "error_code": "CANCELLED",
            "error_message": "Job was cancelled by user.",
            "updated_at": now_iso,
        },
    )
    return True


def get_job(job_id: str) -> Optional[Dict]:
    return db.get_tryon_job(job_id)


def get_result_bytes(job_id: str) -> Optional[bytes]:
    res_file = RESULT_DIR / f"{job_id}.jpg"
    if res_file.exists():
        return res_file.read_bytes()
    return None
