"""
FastAPI router for Anywhere Virtual Try-On API.

Mounts:
- POST   /api/v1/tryon/garments/resolve
- POST   /api/v1/tryon/person
- POST   /api/v1/tryon/jobs
- GET    /api/v1/tryon/jobs/{id}
- GET    /api/v1/tryon/result/{id}.jpg
- DELETE /api/v1/tryon/person/{id}

Plus existing backwards-compatible endpoints:
- GET    /api/v1/tryon/health
- GET    /api/v1/tryon/verify-access
- GET    /api/v1/tryon/garment-transparent
- GET    /api/v1/tryon/jobs/{id}/events
- GET    /api/v1/tryon/jobs/{id}/result
- POST   /api/v1/tryon/jobs/{id}/cancel
"""
from __future__ import annotations

import base64
import logging
import uuid
from typing import Optional
from fastapi import APIRouter, Cookie, File, Header, HTTPException, Request, Response, UploadFile
from fastapi.responses import FileResponse, StreamingResponse
from pydantic import BaseModel, Field

from ..config import settings
from ..services.rate_limit import limiter
from ..services.tryon.garment import GarmentProcessor, resolve_garment
from ..services.tryon.jobs import cancel_job, get_job, get_result_bytes, submit_job
from ..services.tryon.person import delete_person, save_person_image
from ..services.tryon.provider import TryOnError

# Legacy services for full backward compatibility
from ..services.tryon.manager import tryon_job_manager
from ..services.tryon.pipeline import inference_worker
from ..services.tryon.storage import storage_manager
from ..services.tryon.models import TryOnJobRequest, TryOnJobResponse, TryOnHealthResponse

logger = logging.getLogger("dealfinder.routes.tryon")

router = APIRouter(prefix="/api/v1/tryon", tags=["tryon"])


# ==============================================================================
# Request & Response Schemas
# ==============================================================================

class GarmentResolveRequest(BaseModel):
    deal_id: Optional[int] = None
    variant_key: Optional[str] = None
    product_url: Optional[str] = None
    image_b64: Optional[str] = None
    category_hint: Optional[str] = None


class GarmentResolveResponse(BaseModel):
    garment_id: str
    category: str
    colors: Optional[str] = None
    source_url: Optional[str] = None
    deal_id: Optional[int] = None
    variant_key: Optional[str] = None
    affiliate_url: Optional[str] = None
    width: int
    height: int


class PersonUploadResponse(BaseModel):
    person_id: str
    width: int
    height: int


class JobSubmissionBody(BaseModel):
    person_id: Optional[str] = None
    garment_id: Optional[str] = None
    category: Optional[str] = "tops"
    quality: Optional[str] = "high"
    provider: Optional[str] = None

    # Backward compatibility with existing TryOnJobRequest fields
    person_image: Optional[str] = None
    person_image_b64: Optional[str] = None
    garment_image_url: Optional[str] = None
    product_id: Optional[str] = None
    deal_key: Optional[str] = None
    product_title: Optional[str] = None
    mode: Optional[str] = None


# ==============================================================================
# Session & Guard Dependencies
# ==============================================================================

def get_or_create_session(request: Request) -> str:
    """Extracts session identifier from header or cookie; falls back to client IP."""
    x_session_id = request.headers.get("x-session-id")
    if x_session_id and len(x_session_id.strip()) >= 8:
        return x_session_id.strip()
    tryon_session = request.cookies.get("tryon_session")
    if tryon_session and len(tryon_session.strip()) >= 8:
        return tryon_session.strip()
    client_host = request.client.host if request.client else "unknown_client"
    return f"sess_{client_host}"


def check_tryon_guards(request: Request, session_id: str) -> None:
    """Enforces TRYON_ENABLED gate, rate limits, and session/global quotas."""
    tryon_active = (
        getattr(settings, "tryon_enabled", False)
        or getattr(settings, "tryon_enable_mock_inference", False)
        or getattr(settings, "virtual_tryon_dev_mode", False)
        or (getattr(settings, "tryon_mode", "") == "local_gpu")
    )
    if not tryon_active:
        raise HTTPException(
            status_code=403,
            detail={
                "error_code": "FEATURE_DISABLED",
                "message": "Virtual Try-On is currently disabled.",
            },
        )

    client_ip = request.client.host if request.client else "127.0.0.1"

    # 1. Per-minute rate limit
    per_minute = getattr(settings, "tryon_rate_limit_per_minute", 10)
    if not limiter.check_rate_limit(f"ip:{client_ip}", limit=per_minute):
        raise HTTPException(
            status_code=429,
            detail={
                "error_code": TryOnError.QUOTA_EXCEEDED.value,
                "message": "Rate limit exceeded. Please wait a moment before trying again.",
            },
        )

    # 2. Per-session daily limit
    daily_session_limit = getattr(settings, "tryon_daily_limit_per_session", 15)
    if not limiter.check_session_daily_limit(session_id, limit=daily_session_limit):
        raise HTTPException(
            status_code=429,
            detail={
                "error_code": TryOnError.QUOTA_EXCEEDED.value,
                "message": f"Daily session limit of {daily_session_limit} try-ons reached. Please return tomorrow.",
            },
        )

    # 3. Global daily ceiling
    global_limit = getattr(settings, "tryon_global_daily_limit", 200)
    if not limiter.check_global_daily_limit(limit=global_limit):
        raise HTTPException(
            status_code=503,
            detail={
                "error_code": TryOnError.PROVIDER_BUSY.value,
                "message": "Global daily try-on capacity reached. Please check back tomorrow.",
            },
        )


# ==============================================================================
# Phase 3 API Endpoints
# ==============================================================================

@router.post("/garments/resolve", response_model=GarmentResolveResponse)
async def api_resolve_garment(req: GarmentResolveRequest, request: Request):
    """Resolves and extracts a clean garment from a deal ID, variant key, product URL, or image."""
    session_id = get_or_create_session(request)
    check_tryon_guards(request, session_id)

    if req.product_url and not getattr(settings, "tryon_url_import_enabled", False):
        raise HTTPException(
            status_code=403,
            detail={
                "error_code": "FEATURE_DISABLED",
                "message": "Product URL import is currently disabled. Please paste image URL or upload garment image directly.",
            },
        )

    raw_bytes: Optional[bytes] = None
    if req.image_b64:
        try:
            b64_str = req.image_b64.split(",")[-1]
            raw_bytes = base64.b64decode(b64_str)
        except Exception as e:
            raise HTTPException(
                status_code=400,
                detail={"error_code": TryOnError.INVALID_IMAGE.value, "message": f"Invalid base64 image: {e}"},
            )

    try:
        resolved = await resolve_garment(
            deal_id=req.deal_id,
            variant_key=req.variant_key,
            product_url=req.product_url,
            image_bytes=raw_bytes,
            category_hint=req.category_hint,
        )
        return GarmentResolveResponse(
            garment_id=resolved["garment_id"],
            category=resolved["category"],
            colors=resolved.get("colors"),
            source_url=resolved.get("source_url"),
            deal_id=resolved.get("deal_id"),
            variant_key=resolved.get("variant_key"),
            affiliate_url=resolved.get("affiliate_url"),
            width=resolved["width"],
            height=resolved["height"],
        )
    except ValueError as ve:
        err_msg = str(ve)
        err_code = TryOnError.GARMENT_IMAGE_UNAVAILABLE.value if "not found" in err_msg.lower() else TryOnError.INVALID_IMAGE.value
        raise HTTPException(status_code=400, detail={"error_code": err_code, "message": err_msg})
    except Exception as exc:
        logger.exception("Garment resolution error: %s", exc)
        raise HTTPException(
            status_code=500,
            detail={"error_code": TryOnError.INTERNAL_ERROR.value, "message": "Failed to resolve garment."},
        )


@router.post("/person", response_model=PersonUploadResponse)
async def api_upload_person(
    request: Request,
    response: Response,
    file: UploadFile = File(...),
):
    """Accepts a user selfie or snapshot for virtual fitting. Validates size, format, and pixels."""
    session_id = get_or_create_session(request)
    check_tryon_guards(request, session_id)

    # Set cookie if new session
    response.set_cookie(key="tryon_session", value=session_id, max_age=86400, httponly=True, samesite="lax")

    # Validate file size
    max_mb = getattr(settings, "tryon_max_upload_mb", 8)
    max_bytes = max_mb * 1024 * 1024

    content = await file.read()
    if len(content) > max_bytes:
        raise HTTPException(
            status_code=413,
            detail={
                "error_code": TryOnError.INVALID_IMAGE.value,
                "message": f"Uploaded file exceeds maximum limit of {max_mb} MB.",
            },
        )

    # Validate content-type
    allowed_types = {"image/jpeg", "image/png", "image/webp", "image/jpg"}
    if file.content_type and file.content_type.lower() not in allowed_types:
        raise HTTPException(
            status_code=415,
            detail={
                "error_code": TryOnError.INVALID_IMAGE.value,
                "message": f"Unsupported media type '{file.content_type}'. Must be JPEG, PNG, or WebP.",
            },
        )

    try:
        person_id, _, w, h = save_person_image(content, session_id=session_id)
        return PersonUploadResponse(person_id=person_id, width=w, height=h)
    except ValueError as ve:
        raise HTTPException(
            status_code=400,
            detail={"error_code": TryOnError.INVALID_IMAGE.value, "message": str(ve)},
        )
    except Exception as exc:
        logger.exception("Person upload failed: %s", exc)
        raise HTTPException(
            status_code=500,
            detail={"error_code": TryOnError.INTERNAL_ERROR.value, "message": "Failed to process photo."},
        )


@router.post("/jobs")
async def api_submit_job(body: JobSubmissionBody, request: Request, response: Response):
    """Submits a try-on generation job with deduplication and state machine tracking."""
    # Check hardware guard for local_gpu mode
    if getattr(settings, "tryon_mode", "") == "local_gpu" and not getattr(settings, "tryon_enable_mock_inference", False):
        if not inference_worker.is_cuda_available():
            raise HTTPException(
                status_code=503,
                detail="Hardware constraint: Local GPU inference requires an NVIDIA GPU with at least 8 GB VRAM. Zero-cost browser-only mode is available.",
            )

    session_id = get_or_create_session(request)
    check_tryon_guards(request, session_id)

    response.set_cookie(key="tryon_session", value=session_id, max_age=86400, httponly=True, samesite="lax")

    person_img = body.person_image or body.person_image_b64

    # If direct image payload without person_id / garment_id, use legacy tryon_job_manager
    if person_img and body.garment_image_url and not body.garment_id and not body.person_id:
        legacy_req = TryOnJobRequest(
            person_image=person_img,
            person_image_b64=person_img,
            garment_image_url=body.garment_image_url,
            product_id=body.product_id or "deal_legacy",
            deal_key=body.deal_key or "deal_legacy",
            product_title=body.product_title or "Apparel",
            category=body.category or "tops",
            mode=body.mode or "balanced",
        )
        return await tryon_job_manager.create_job(legacy_req)

    # Support legacy TryOnJobRequest if person_image is supplied directly
    if person_img and not body.person_id:
        try:
            b64_data = person_img.split(",")[-1]
            raw_p = base64.b64decode(b64_data)
            body.person_id, _, _, _ = save_person_image(raw_p, session_id=session_id)
        except Exception as e:
            raise HTTPException(
                status_code=400,
                detail={"error_code": TryOnError.INVALID_IMAGE.value, "message": f"Invalid person image payload: {e}"},
            )

    if body.garment_image_url and not body.garment_id:
        try:
            resolved = await resolve_garment(product_url=body.garment_image_url, category_hint=body.category)
            body.garment_id = resolved["garment_id"]
        except Exception as e:
            raise HTTPException(
                status_code=400,
                detail={"error_code": TryOnError.GARMENT_IMAGE_UNAVAILABLE.value, "message": str(e)},
            )

    if not body.person_id or not body.garment_id:
        # Fall back to legacy manager if existing schema
        legacy_req = TryOnJobRequest(
            person_image=person_img or "",
            person_image_b64=person_img or "",
            garment_image_url=body.garment_image_url or "",
            product_id=body.product_id or "deal_legacy",
            deal_key=body.deal_key or "deal_legacy",
            product_title=body.product_title or "Apparel",
            category=body.category or "tops",
            mode=body.mode or "balanced",
        )
        return await tryon_job_manager.create_job(legacy_req)

    try:
        job = await submit_job(
            session_id=session_id,
            person_id=body.person_id,
            garment_id=body.garment_id,
            category=body.category or "tops",
            provider_name=body.provider,
            quality=body.quality or "high",
        )
        limiter.record_usage(session_id)
        return {
            "id": job["id"],
            "job_id": job["id"],  # backward compatibility alias
            "status": job["status"],
            "progress_pct": job.get("progress_pct", 0),
            "result_url": job.get("result_url"),
            "cost_units": job.get("cost_units", 1.0),
            "created_at": job["created_at"],
            "expires_at": job.get("expires_at"),
        }
    except ValueError as ve:
        err_msg = str(ve)
        err_code = TryOnError.CONTENT_REJECTED.value if "rejected" in err_msg.lower() else TryOnError.INVALID_IMAGE.value
        raise HTTPException(status_code=400, detail={"error_code": err_code, "message": err_msg})
    except Exception as exc:
        logger.exception("Failed submitting Try-On job: %s", exc)
        raise HTTPException(
            status_code=500,
            detail={"error_code": TryOnError.INTERNAL_ERROR.value, "message": "Failed to start Try-On job."},
        )


@router.get("/jobs/{job_id}")
async def api_get_job(job_id: str):
    """Retrieves current job status, progress, and result URL."""
    job = get_job(job_id)
    if job:
        return {
            "id": job["id"],
            "job_id": job["id"],
            "status": job["status"],
            "progress_pct": job.get("progress_pct", 0),
            "result_url": job.get("result_url"),
            "error_code": job.get("error_code"),
            "error_message": job.get("error_message"),
            "cost_units": job.get("cost_units", 1.0),
            "created_at": job["created_at"],
            "completed_at": job.get("completed_at"),
        }

    # Fall back to legacy manager
    legacy_job = tryon_job_manager.get_job(job_id)
    if legacy_job:
        return legacy_job

    raise HTTPException(status_code=404, detail="Try-on job not found or expired.")


@router.get("/result/{job_id}.jpg")
async def api_get_result_image(job_id: str):
    """Serves high-resolution result image with HTTP caching headers."""
    content = get_result_bytes(job_id)
    if not content:
        # Check legacy storage
        legacy_path = storage_manager.get_path(f"{job_id}_result.jpg")
        if legacy_path and legacy_path.exists():
            return FileResponse(str(legacy_path), media_type="image/jpeg")
        raise HTTPException(status_code=404, detail="Result image not ready or expired.")

    ttl_seconds = int(getattr(settings, "tryon_result_ttl_minutes", 60) * 60)
    return Response(
        content=content,
        media_type="image/jpeg",
        headers={
            "Cache-Control": f"public, max-age={ttl_seconds}, immutable",
        },
    )


@router.delete("/person/{person_id}")
async def api_delete_person(person_id: str):
    """Explicitly deletes a stored person photo for privacy and data retention compliance."""
    success = delete_person(person_id)
    return {"status": "deleted" if success else "not_found", "person_id": person_id}


# ==============================================================================
# Existing Backward-Compatible Endpoints (Preserved Exactly)
# ==============================================================================

@router.get("/health", response_model=TryOnHealthResponse)
def get_tryon_health():
    """Inspect current host hardware, GPU VRAM, queue depth, and licensing compliance."""
    hw = inference_worker.inspect_hardware()
    active_count = tryon_job_manager.get_active_count()
    queue_depth = tryon_job_manager.get_queue_depth()

    return TryOnHealthResponse(
        status="ready",
        configured_mode=hw["configured_mode"],
        recommended_mode=hw["recommended_mode"],
        cuda_available=hw["cuda_available"],
        gpu_name=hw["gpu_name"],
        vram_total_gb=hw["vram_total_gb"],
        vram_free_gb=hw["vram_free_gb"],
        system_ram_gb=hw["system_ram_gb"],
        active_jobs=active_count,
        queue_depth=queue_depth,
        max_queue_size=15,
        fashn_installed=hw["fashn_installed"],
        weights_present=hw["weights_present"],
        retention_policy_minutes=settings.tryon_retention_minutes,
        licensing_compliance=hw["licensing_compliance"],
    )


@router.get("/jobs/{job_id}/events")
async def stream_tryon_job_events(job_id: str):
    """Subscribe to real-time Server-Sent Events (SSE) for job progress."""
    job = tryon_job_manager.get_job(job_id)
    if not job:
        # Check new job
        new_job = get_job(job_id)
        if not new_job:
            raise HTTPException(status_code=404, detail="Try-on job not found.")

    generator = tryon_job_manager.stream_job_events(job_id)
    return StreamingResponse(
        generator,
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no",
        },
    )


@router.get("/jobs/{job_id}/result")
def get_legacy_tryon_job_result(job_id: str):
    """Serve the generated photorealistic try-on image (legacy path)."""
    # Check new result first
    content = get_result_bytes(job_id)
    if content:
        return Response(content=content, media_type="image/jpeg")

    job = tryon_job_manager.get_job(job_id)
    if not job:
        raise HTTPException(status_code=404, detail="Job not found.")

    res_path = storage_manager.get_path(f"{job_id}_result.jpg")
    if not res_path:
        raise HTTPException(status_code=404, detail="Result image not ready or has expired.")

    return FileResponse(str(res_path), media_type="image/jpeg", filename=f"dealfinder_tryon_{job_id}.jpg")


@router.post("/jobs/{job_id}/cancel")
async def api_cancel_tryon_job(job_id: str):
    """Cancel a queued or in-flight try-on task."""
    cancelled = cancel_job(job_id) or await tryon_job_manager.cancel_job(job_id)
    return {"status": "cancelled", "job_id": job_id}


@router.get("/verify-access")
def verify_tryon_access(authorization: Optional[str] = Header(None)):
    """Verify Ultra membership access for Live Mirror Virtual Fitting Room."""
    if settings.virtual_tryon_dev_mode and not authorization:
        return {
            "status": "access_granted",
            "has_access": True,
            "tier": "ultra",
            "dev_mode": True,
            "message": "Virtual Try-On development mode active: access granted without login/subscription restrictions.",
        }

    if not authorization:
        raise HTTPException(
            status_code=401,
            detail="Authentication required. Please log in to your DealFinder account to access the Virtual Fitting Room.",
        )
    parts = authorization.strip().split()
    if len(parts) != 2 or parts[0].lower() != "bearer":
        raise HTTPException(
            status_code=401,
            detail="Invalid authorization token format (expected 'Bearer <token>').",
        )
    token = parts[1]
    from .. import db
    user = db.get_user_by_token(token)
    if not user:
        raise HTTPException(
            status_code=401,
            detail="Session has expired or is invalid. Please log in again.",
        )
    tier = (user.get("tier") or "free").lower()
    if tier != "ultra" and not settings.virtual_tryon_dev_mode:
        raise HTTPException(
            status_code=403,
            detail="Virtual Fitting Room Live Mirror AR is exclusive to DealFinder ULTRA members. Upgrade your plan to unlock continuous real-time camera fitting.",
        )
    return {
        "status": "access_granted",
        "has_access": True,
        "tier": "ultra",
        "email": user["email"],
        "user_id": user["user_id"],
        "dev_mode": settings.virtual_tryon_dev_mode,
    }


@router.get("/garment-transparent")
async def get_transparent_garment(garment_url: str):
    """Fetch e-commerce product image, isolate garment, and return transparent RGBA PNG."""
    from ..services.tryon.validator import ImageValidationError
    try:
        png_bytes = await GarmentProcessor.get_transparent_garment_png(garment_url)
        return Response(
            content=png_bytes,
            media_type="image/png",
            headers={"Cache-Control": "public, max-age=86400"},
        )
    except ImageValidationError as err:
        raise HTTPException(status_code=400, detail=str(err))
    except Exception as err:
        logger.error("[GarmentTransparent] Extraction failed: %s", err)
        raise HTTPException(status_code=500, detail="Failed to process garment transparency.")
