"""
Asynchronous job queue manager for Virtual Try-On inference with SSE streaming.
"""
from __future__ import annotations

import asyncio
import base64
import io
import json
import logging
import time
import uuid
from datetime import datetime, timezone
from typing import Dict, Optional, AsyncGenerator

from ...config import settings
from .models import (
    TryOnCategory,
    TryOnJobRequest,
    TryOnJobResponse,
    TryOnJobStatus,
)
from .storage import storage_manager
from .validator import ImageValidator, ImageValidationError
from .garment import GarmentProcessor
from .pipeline import inference_worker, HardwareUnavailableError

logger = logging.getLogger("dealfinder.tryon.manager")


class TryOnJobManager:
    def __init__(self):
        self._jobs: Dict[str, TryOnJobResponse] = {}
        self._event_queues: Dict[str, asyncio.Queue] = {}
        self._lock = asyncio.Lock()

    def get_job(self, job_id: str) -> Optional[TryOnJobResponse]:
        return self._jobs.get(job_id)

    def get_active_count(self) -> int:
        return sum(1 for j in self._jobs.values() if j.status in (TryOnJobStatus.QUEUED, TryOnJobStatus.PREPROCESSING, TryOnJobStatus.GENERATING))

    def get_queue_depth(self) -> int:
        return sum(1 for j in self._jobs.values() if j.status == TryOnJobStatus.QUEUED)

    async def create_job(self, req: TryOnJobRequest) -> TryOnJobResponse:
        """Validate request and enqueue new tryon job."""
        if self.get_active_count() >= settings.tryon_max_queue_size:
            raise ValueError(f"Try-On worker queue is currently full ({settings.tryon_max_queue_size} concurrent jobs). Please try again in a few moments.")

        job_id = f"vton_{int(time.time())}_{uuid.uuid4().hex[:8]}"
        cat = GarmentProcessor.infer_category(req.product_title, req.category)

        job = TryOnJobResponse(
            job_id=job_id,
            status=TryOnJobStatus.QUEUED,
            created_at=datetime.now(timezone.utc).isoformat(),
            progress_percent=5,
            message="Job received and queued",
            category=cat,
            product_title=req.product_title,
            store_name=req.store_name,
        )

        async with self._lock:
            self._jobs[job_id] = job
            self._event_queues[job_id] = asyncio.Queue()

        # Trigger background processing
        asyncio.create_task(self._process_job(job_id, req, cat))
        return job

    async def cancel_job(self, job_id: str) -> bool:
        job = self._jobs.get(job_id)
        if not job:
            return False
        if job.status in (TryOnJobStatus.COMPLETED, TryOnJobStatus.FAILED, TryOnJobStatus.CANCELLED):
            return False

        job.status = TryOnJobStatus.CANCELLED
        job.message = "Job cancelled by user"
        await self._emit_event(job_id, job)
        return True

    async def _emit_event(self, job_id: str, job: TryOnJobResponse):
        q = self._event_queues.get(job_id)
        if q:
            await q.put(job.model_dump())

    async def stream_job_events(self, job_id: str) -> AsyncGenerator[str, None]:
        """Yield Server-Sent Events (SSE) as job transitions through states."""
        job = self._jobs.get(job_id)
        if not job:
            yield f"event: error\ndata: {json.dumps({'error': 'Job not found'})}\n\n"
            return

        q = self._event_queues.get(job_id)
        if not q:
            yield f"event: status\ndata: {json.dumps(job.model_dump())}\n\n"
            return

        # Emit initial current state immediately
        yield f"event: status\ndata: {json.dumps(job.model_dump())}\n\n"
        if job.status in (TryOnJobStatus.COMPLETED, TryOnJobStatus.FAILED, TryOnJobStatus.CANCELLED):
            return

        while True:
            try:
                data = await asyncio.wait_for(q.get(), timeout=20.0)
                yield f"event: status\ndata: {json.dumps(data)}\n\n"
                if data.get("status") in (TryOnJobStatus.COMPLETED.value, TryOnJobStatus.FAILED.value, TryOnJobStatus.CANCELLED.value):
                    break
            except asyncio.TimeoutError:
                # Send heartbeat
                yield ": heartbeat\n\n"
                current = self._jobs.get(job_id)
                if current and current.status in (TryOnJobStatus.COMPLETED, TryOnJobStatus.FAILED, TryOnJobStatus.CANCELLED):
                    break

    async def _process_job(self, job_id: str, req: TryOnJobRequest, category: TryOnCategory):
        t0 = time.perf_counter()
        job = self._jobs[job_id]

        try:
            # 1. Preprocessing Stage
            job.status = TryOnJobStatus.PREPROCESSING
            job.progress_percent = 20
            job.message = "Validating and preparing input images..."
            await self._emit_event(job_id, job)

            # Sanitize person image
            clean_person_bytes, person_pil = ImageValidator.decode_and_sanitize_person_image(req.get_person_image_b64())
            storage_manager.save_bytes(f"{job_id}_person.jpg", clean_person_bytes)

            job.progress_percent = 35
            job.message = f"Downloading garment reference from {req.store_name or 'retailer'}..."
            await self._emit_event(job_id, job)

            # Fetch garment
            garment_pil = await GarmentProcessor.fetch_garment_image(req.garment_image_url)

            job.progress_percent = 50
            job.message = "Extracting clothing contours..."
            await self._emit_event(job_id, job)

            # 2. Generation Stage
            job.status = TryOnJobStatus.GENERATING
            job.progress_percent = 65
            job.message = "Running neural virtual try-on synthesis (FASHN VTON v1.5)..."
            await self._emit_event(job_id, job)

            # Run inference in worker thread to prevent event loop starvation
            def _infer():
                return inference_worker.execute_tryon(person_pil, garment_pil, category)

            result_pil = await asyncio.to_thread(_infer)

            job.progress_percent = 90
            job.message = "Finalizing photorealistic render..."
            await self._emit_event(job_id, job)

            # Encode result
            buf = io.BytesIO()
            result_pil.save(buf, format="JPEG", quality=92, optimize=True)
            result_bytes = buf.getvalue()
            storage_manager.save_bytes(f"{job_id}_result.jpg", result_bytes)

            b64_result = base64.b64encode(result_bytes).decode("ascii")
            data_url = f"data:image/jpeg;base64,{b64_result}"

            # 3. Completed
            elapsed_ms = round((time.perf_counter() - t0) * 1000, 1)
            job.status = TryOnJobStatus.COMPLETED
            job.progress_percent = 100
            job.message = "Virtual try-on generation completed."
            job.result_image_url = f"/api/v1/tryon/jobs/{job_id}/result"
            job.result_image_base64 = data_url
            job.execution_time_ms = elapsed_ms
            await self._emit_event(job_id, job)
            logger.info("[JobManager] Job %s completed in %.2fms", job_id, elapsed_ms)

        except (ImageValidationError, HardwareUnavailableError, ValueError) as client_err:
            job.status = TryOnJobStatus.FAILED
            job.message = str(client_err)
            job.error = str(client_err)
            await self._emit_event(job_id, job)
            logger.warning("[JobManager] Job %s validation/hardware error: %s", job_id, client_err)
        except Exception as exc:
            job.status = TryOnJobStatus.FAILED
            job.message = f"Inference engine failure: {exc}"
            job.error = str(exc)
            await self._emit_event(job_id, job)
            logger.error("[JobManager] Job %s unexpected failure: %s", job_id, exc, exc_info=True)
        finally:
            # Trigger periodic scratch pruning
            storage_manager.prune_expired()


tryon_job_manager = TryOnJobManager()
