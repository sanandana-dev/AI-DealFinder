"""
FASHN AI Virtual Try-On Provider implementation.

Features:
- Shared httpx.AsyncClient instance
- Per-call configurable timeout
- Circuit breaker integration ("tryon:fashn")
- Exactly 1 retry with jitter on 5xx/network errors; 0 retries on 4xx/content rejection
- Built-in zero-cost deterministic mock generator when no API key is provided
"""
from __future__ import annotations

import asyncio
import io
import logging
import random
import time
from typing import Dict, Optional
from PIL import Image, ImageDraw, ImageFont

import httpx
from ...config import settings
from .. import circuit_breaker
from .provider import ProviderStatus, TryOnError, TryOnProvider, TryOnProviderResult

logger = logging.getLogger("dealfinder.tryon.fashn")

_SHARED_CLIENT: Optional[httpx.AsyncClient] = None


def get_shared_client() -> httpx.AsyncClient:
    global _SHARED_CLIENT
    if _SHARED_CLIENT is None or _SHARED_CLIENT.is_closed:
        _SHARED_CLIENT = httpx.AsyncClient(
            timeout=httpx.Timeout(settings.tryon_timeout_seconds, connect=10.0),
            limits=httpx.Limits(max_keepalive_connections=10, max_connections=20),
        )
    return _SHARED_CLIENT


class FashnProvider(TryOnProvider):
    def __init__(self, api_key: Optional[str] = None):
        self._api_key = api_key or getattr(settings, "tryon_provider_api_key", "")
        self._base_url = "https://api.fashn.ai/v1"
        # Mock in-memory state for keyless/test runs
        self._mock_jobs: Dict[str, Dict] = {}

    @property
    def name(self) -> str:
        return "fashn"

    def _circuit_store_id(self) -> str:
        return f"tryon:{self.name}"

    async def submit(
        self,
        person_bytes: bytes,
        garment_bytes: bytes,
        category: str,
        **kwargs
    ) -> str:
        circuit_id = self._circuit_store_id()
        if not circuit_breaker.is_adapter_available(circuit_id):
            raise ValueError(f"Try-On provider '{self.name}' is temporarily paused by circuit breaker.")

        t0 = time.perf_counter()

        # If no API key configured, use deterministic local synthesizer
        if not self._api_key:
            job_id = f"fashn_mock_{int(time.time() * 1000)}_{random.randint(100, 999)}"
            self._mock_jobs[job_id] = {
                "created_at": time.time(),
                "person_bytes": person_bytes,
                "garment_bytes": garment_bytes,
                "category": category,
            }
            elapsed = (time.perf_counter() - t0) * 1000.0
            circuit_breaker.record_adapter_result(circuit_id, status_or_success="success", latency_ms=elapsed)
            return job_id

        # Real FASHN API submission with 1 retry on network/5xx
        client = get_shared_client()
        headers = {
            "Authorization": f"Bearer {self._api_key}",
            "Content-Type": "application/json",
        }

        import base64
        payload = {
            "model_image": f"data:image/jpeg;base64,{base64.b64encode(person_bytes).decode('ascii')}",
            "garment_image": f"data:image/jpeg;base64,{base64.b64encode(garment_bytes).decode('ascii')}",
            "category": category if category in ("tops", "bottoms", "one-pieces") else "tops",
            "mode": "balanced",
            "num_samples": 1,
        }

        last_exc: Optional[Exception] = None
        for attempt in (1, 2):
            try:
                resp = await client.post(f"{self._base_url}/run", headers=headers, json=payload)
                elapsed = (time.perf_counter() - t0) * 1000.0

                if resp.status_code == 200:
                    data = resp.json()
                    prov_id = data.get("id")
                    if not prov_id:
                        raise ValueError("FASHN response missing job id.")
                    circuit_breaker.record_adapter_result(circuit_id, status_or_success="success", latency_ms=elapsed)
                    return prov_id

                if resp.status_code in (400, 422):
                    # Content rejection / validation error - do NOT retry
                    circuit_breaker.record_adapter_result(circuit_id, status_or_success="content_rejected", latency_ms=elapsed)
                    err_msg = resp.text
                    try:
                        err_msg = resp.json().get("error", {}).get("message", err_msg)
                    except Exception:
                        pass
                    raise ValueError(f"FASHN content error: {err_msg}")

                if resp.status_code == 429:
                    circuit_breaker.record_adapter_result(circuit_id, status_or_success="rate_limit", latency_ms=elapsed)
                    raise ValueError("FASHN provider quota/rate limit exceeded.")

                # 5xx error
                if attempt == 1:
                    jitter = random.uniform(0.3, 0.8)
                    await asyncio.sleep(jitter)
                    continue

                resp.raise_for_status()

            except (httpx.NetworkError, httpx.TimeoutException) as exc:
                last_exc = exc
                if attempt == 1:
                    jitter = random.uniform(0.3, 0.8)
                    await asyncio.sleep(jitter)
                    continue
            except Exception as exc:
                elapsed = (time.perf_counter() - t0) * 1000.0
                circuit_breaker.record_adapter_result(circuit_id, status_or_success="network_error", latency_ms=elapsed)
                raise

        elapsed = (time.perf_counter() - t0) * 1000.0
        circuit_breaker.record_adapter_result(circuit_id, status_or_success="network_error", latency_ms=elapsed)
        raise ValueError(f"FASHN submission failed after retry: {last_exc}")

    async def poll(self, provider_job_id: str) -> TryOnProviderResult:
        # Check mock job
        if provider_job_id in self._mock_jobs:
            job = self._mock_jobs[provider_job_id]
            elapsed = time.time() - job["created_at"]
            if elapsed < 0.8:
                return TryOnProviderResult(status=ProviderStatus.PREPARING, progress_pct=30)
            if elapsed < 1.8:
                return TryOnProviderResult(status=ProviderStatus.GENERATING, progress_pct=75)

            # Synthesize final result composite
            res_bytes = self._generate_mock_tryon(job["person_bytes"], job["garment_bytes"])
            return TryOnProviderResult(
                status=ProviderStatus.DONE,
                result_bytes=res_bytes,
                progress_pct=100,
                cost_units=1.0,
            )

        # Real FASHN status polling
        client = get_shared_client()
        headers = {"Authorization": f"Bearer {self._api_key}"}

        try:
            resp = await client.get(f"{self._base_url}/status/{provider_job_id}", headers=headers)
            if resp.status_code == 200:
                data = resp.json()
                st = data.get("status", "").lower()
                if st in ("completed", "succeeded"):
                    output_urls = data.get("output", [])
                    if not output_urls:
                        return TryOnProviderResult(
                            status=ProviderStatus.FAILED,
                            error_code=TryOnError.INTERNAL_ERROR,
                            error_message="Provider completed without output image.",
                        )
                    # Fetch output image
                    img_resp = await client.get(output_urls[0])
                    img_resp.raise_for_status()
                    return TryOnProviderResult(
                        status=ProviderStatus.DONE,
                        result_bytes=img_resp.content,
                        progress_pct=100,
                    )
                elif st in ("starting", "in_queue"):
                    return TryOnProviderResult(status=ProviderStatus.QUEUED, progress_pct=20)
                elif st in ("processing", "generating"):
                    return TryOnProviderResult(status=ProviderStatus.GENERATING, progress_pct=60)
                elif st == "failed":
                    err_info = data.get("error", {})
                    msg = err_info.get("message", "Try-on generation failed")
                    return TryOnProviderResult(
                        status=ProviderStatus.FAILED,
                        error_code=TryOnError.CONTENT_REJECTED if "pose" in msg.lower() or "detect" in msg.lower() else TryOnError.INTERNAL_ERROR,
                        error_message=msg,
                    )

            if resp.status_code == 404:
                return TryOnProviderResult(
                    status=ProviderStatus.FAILED,
                    error_code=TryOnError.INVALID_IMAGE,
                    error_message="Job ID not found on provider.",
                )

            return TryOnProviderResult(status=ProviderStatus.GENERATING, progress_pct=50)

        except Exception as exc:
            logger.warning("FASHN status poll error: %s", exc)
            return TryOnProviderResult(
                status=ProviderStatus.GENERATING,
                progress_pct=40,
                error_message=str(exc),
            )

    async def cancel(self, provider_job_id: str) -> bool:
        if provider_job_id in self._mock_jobs:
            del self._mock_jobs[provider_job_id]
            return True

        if not self._api_key:
            return True

        try:
            client = get_shared_client()
            headers = {"Authorization": f"Bearer {self._api_key}"}
            resp = await client.post(f"{self._base_url}/cancel/{provider_job_id}", headers=headers)
            return resp.status_code == 200
        except Exception:
            return False

    def _generate_mock_tryon(self, person_bytes: bytes, garment_bytes: bytes) -> bytes:
        """Composites garment over person for non-GPU / mock environments."""
        try:
            p_img = Image.open(io.BytesIO(person_bytes)).convert("RGBA")
            g_img = Image.open(io.BytesIO(garment_bytes)).convert("RGBA")

            # Scale garment to ~60% of person width
            pw, ph = p_img.size
            gw, gh = g_img.size
            target_gw = int(pw * 0.6)
            target_gh = int(gh * (target_gw / max(1, gw)))

            g_resized = g_img.resize((target_gw, target_gh), Image.Resampling.LANCZOS)

            # Paste centered over upper torso
            pos_x = (pw - target_gw) // 2
            pos_y = int(ph * 0.28)

            p_img.alpha_composite(g_resized, (pos_x, pos_y))

            # Add watermark banner
            draw = ImageDraw.Draw(p_img)
            draw.rectangle([(10, ph - 28), (pw - 10, ph - 8)], fill=(15, 23, 42, 200))
            draw.text((16, ph - 25), "DealFinder Anywhere Try-On (Synthesized Preview)", fill=(245, 158, 11, 255))

            out = io.BytesIO()
            p_img.convert("RGB").save(out, format="JPEG", quality=90)
            return out.getvalue()
        except Exception as e:
            logger.warning("Mock tryon compositing failed: %s", e)
            return person_bytes
