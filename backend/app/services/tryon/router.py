"""
FastAPI router endpoints for Virtual Try-On job lifecycle and hardware health.
"""
from __future__ import annotations

import logging
from typing import Optional
from fastapi import APIRouter, HTTPException, Response, Header
from fastapi.responses import FileResponse, StreamingResponse

from .models import (
    TryOnJobRequest,
    TryOnJobResponse,
    TryOnHealthResponse,
)
from .manager import tryon_job_manager
from .pipeline import inference_worker
from .storage import storage_manager

logger = logging.getLogger("dealfinder.tryon.router")

tryon_router = APIRouter(prefix="/api/v1/tryon", tags=["tryon"])


@app_router_get_health := tryon_router.get("/health", response_model=TryOnHealthResponse)
def get_tryon_health():
    """Inspect current host hardware, GPU VRAM, queue depth, and licensing compliance."""
    from ...config import settings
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


@tryon_router.post("/jobs", response_model=TryOnJobResponse)
async def create_tryon_job(req: TryOnJobRequest):
    """Submit a virtual try-on request with user selfie and e-commerce product image."""
    from ...config import settings

    if settings.tryon_mode == "local_gpu" and not settings.tryon_enable_mock_inference:
        if not inference_worker.is_cuda_available():
            raise HTTPException(
                status_code=503,
                detail="Hardware constraint: Local GPU inference requires an NVIDIA GPU with at least 8 GB VRAM. Zero-cost browser-only mode is available.",
            )

    try:
        _ = req.get_person_image_b64()
        job = await tryon_job_manager.create_job(req)
        return job
    except HTTPException:
        raise
    except ValueError as err:
        raise HTTPException(status_code=429, detail=str(err))
    except Exception as err:
        logger.error("Failed creating try-on job: %s", err)
        raise HTTPException(status_code=400, detail=f"Invalid try-on request: {err}")


@tryon_router.get("/jobs/{job_id}", response_model=TryOnJobResponse)
def get_tryon_job(job_id: str):
    """Retrieve current progress, status, or result of a try-on job."""
    job = tryon_job_manager.get_job(job_id)
    if not job:
        raise HTTPException(status_code=404, detail="Try-on job not found or expired.")
    return job


@tryon_router.get("/jobs/{job_id}/events")
async def stream_tryon_job_events(job_id: str):
    """Subscribe to real-time Server-Sent Events (SSE) for job progress."""
    job = tryon_job_manager.get_job(job_id)
    if not job:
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


@tryon_router.get("/jobs/{job_id}/result")
def get_tryon_job_result(job_id: str):
    """Serve the generated photorealistic try-on image."""
    job = tryon_job_manager.get_job(job_id)
    if not job:
        raise HTTPException(status_code=404, detail="Job not found.")

    res_path = storage_manager.get_path(f"{job_id}_result.jpg")
    if not res_path:
        raise HTTPException(status_code=404, detail="Result image not ready or has expired.")

    return FileResponse(str(res_path), media_type="image/jpeg", filename=f"dealfinder_tryon_{job_id}.jpg")


@tryon_router.post("/jobs/{job_id}/cancel")
async def cancel_tryon_job(job_id: str):
    """Cancel a queued or in-flight try-on task."""
    cancelled = await tryon_job_manager.cancel_job(job_id)
    if not cancelled:
        raise HTTPException(status_code=400, detail="Job cannot be cancelled or already finished.")
    return {"status": "cancelled", "job_id": job_id}


@tryon_router.get("/verify-access")
def verify_tryon_access(authorization: Optional[str] = Header(None)):
    """
    Verify Ultra membership access for Live Mirror Virtual Fitting Room.
    Returns 200 with access metadata for Ultra users.
    Returns 401 for unauthenticated users, or 403 Forbidden for Free/Pro users.
    When virtual_tryon_dev_mode=True, bypasses restrictions for local development testing.
    """
    from ...config import settings

    # In local development mode without token, grant immediate access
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
    from ... import db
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


@tryon_router.get("/garment-transparent")
async def get_transparent_garment(garment_url: str):
    """
    Fetch e-commerce product image, isolate garment, and return transparent RGBA PNG.
    Removes studio backdrops, white backgrounds, and floor borders with sub-pixel edge feathering.
    """
    from .garment import GarmentProcessor
    from .validator import ImageValidationError
    try:
        png_bytes = await GarmentProcessor.get_transparent_garment_png(garment_url)
        return Response(
            content=png_bytes,
            media_type="image/png",
            headers={
                "Cache-Control": "public, max-age=86400",
            },
        )
    except ImageValidationError as err:
        raise HTTPException(status_code=400, detail=str(err))
    except Exception as err:
        logger.error("[GarmentTransparent] Extraction failed: %s", err)
        raise HTTPException(status_code=500, detail="Failed to process garment transparency.")

