"""
Inference worker wrapper around the official FASHN VTON v1.5 pipeline.
Includes hardware inspection, lazy model loading, and dry-run/mock capabilities for CI.
"""
from __future__ import annotations

import logging
import os
import time
from pathlib import Path
from typing import Dict, Any, Optional

from PIL import Image

from ...config import settings
from .models import TryOnCategory, TryOnMode

logger = logging.getLogger("dealfinder.tryon.pipeline")


class HardwareUnavailableError(Exception):
    pass


class InferenceWorker:
    def __init__(self):
        self._pipeline = None
        self._is_initialized = False

    @classmethod
    def is_cuda_available(cls) -> bool:
        """Helper to quickly check if CUDA is ready."""
        hw = cls.inspect_hardware()
        return bool(hw.get("cuda_available", False))

    @staticmethod
    def inspect_hardware() -> Dict[str, Any]:
        """Detect GPU, VRAM, and recommend operating mode."""
        cuda_available = False
        gpu_name = None
        vram_total_gb = None
        vram_free_gb = None

        try:
            import torch
            if torch.cuda.is_available():
                cuda_available = True
                gpu_name = torch.cuda.get_device_name(0)
                props = torch.cuda.get_device_properties(0)
                vram_total_gb = round(props.total_memory / (1024 ** 3), 2)
                try:
                    free_mem, _ = torch.cuda.mem_get_info()
                    vram_free_gb = round(free_mem / (1024 ** 3), 2)
                except Exception:
                    vram_free_gb = vram_total_gb
        except (ImportError, Exception):
            pass

        # Estimate system RAM
        system_ram_gb = 8.0
        try:
            import psutil
            system_ram_gb = round(psutil.virtual_memory().total / (1024 ** 3), 1)
        except Exception:
            pass

        # Determine recommended mode
        if cuda_available and vram_total_gb and vram_total_gb >= 7.5:
            recommended = TryOnMode.LOCAL_GPU
        else:
            recommended = TryOnMode.BROWSER_ONLY

        # Check if fashn package is installed
        fashn_installed = False
        try:
            import fashn_vton  # noqa: F401
            fashn_installed = True
        except ImportError:
            fashn_installed = False

        # Check weights directory
        weights_dir = Path(settings.tryon_weights_dir).resolve()
        weights_present = weights_dir.exists() and any(weights_dir.glob("*.safetensors"))

        return {
            "cuda_available": cuda_available,
            "gpu_name": gpu_name,
            "vram_total_gb": vram_total_gb,
            "vram_free_gb": vram_free_gb,
            "system_ram_gb": system_ram_gb,
            "recommended_mode": recommended,
            "configured_mode": TryOnMode(settings.tryon_mode),
            "fashn_installed": fashn_installed,
            "weights_present": weights_present,
            "licensing_compliance": {
                "fashn_vton_v1_5": "Apache-2.0 (Commercial OK)",
                "mediapipe_ar": "Apache-2.0 (Commercial OK)",
                "birefnet": "MIT (Commercial OK)",
                "dwpose": "Apache-2.0 (Commercial OK)",
                "segformer_status": "Gated / Segregated (Dev/Consent Flag Required)",
            }
        }

    def initialize_pipeline_if_needed(self):
        """Lazy load the official FASHN VTON v1.5 TryOnPipeline."""
        if self._is_initialized and self._pipeline is not None:
            return

        hw = self.inspect_hardware()
        if not hw["cuda_available"] and not settings.tryon_enable_mock_inference:
            raise HardwareUnavailableError(
                "NVIDIA GPU with CUDA support is required for HD AI Try-On (minimum 8GB VRAM). "
                "DealFinder is currently running in 'browser_only' mode with real-time Live Mirror enabled."
            )

        if not hw["fashn_installed"] and not settings.tryon_enable_mock_inference:
            raise HardwareUnavailableError(
                "fashn-vton package is not installed. "
                "Install via 'pip install git+https://github.com/fashn-AI/fashn-vton-1.5.git' on a GPU instance."
            )

        if settings.tryon_enable_mock_inference:
            logger.info("[InferenceWorker] Mock inference mode active (CI/Testing).")
            self._is_initialized = True
            return

        try:
            from fashn_vton import TryOnPipeline
            weights_dir = Path(settings.tryon_weights_dir).resolve()
            logger.info("[InferenceWorker] Initializing TryOnPipeline from %s...", weights_dir)
            t0 = time.perf_counter()
            self._pipeline = TryOnPipeline(weights_dir=str(weights_dir))
            logger.info("[InferenceWorker] Pipeline loaded in %.2fs", time.perf_counter() - t0)
            self._is_initialized = True
        except Exception as exc:
            logger.error("[InferenceWorker] Failed to load TryOnPipeline: %s", exc)
            raise HardwareUnavailableError(f"Model initialization error: {exc}") from exc

    def execute_tryon(
        self,
        person_image: Image.Image,
        garment_image: Image.Image,
        category: TryOnCategory
    ) -> Image.Image:
        """
        Run virtual try-on inference.
        Returns synthesized PIL Image (576x864).
        """
        self.initialize_pipeline_if_needed()

        if settings.tryon_enable_mock_inference or self._pipeline is None:
            # Deterministic test composite for CI / no-GPU verification
            return self._generate_mock_composite(person_image, garment_image, category)

        category_str = category.value  # "tops", "bottoms", "one-pieces"

        try:
            result = self._pipeline(
                person_image=person_image,
                garment_image=garment_image,
                category=category_str
            )
            if hasattr(result, "images") and result.images:
                return result.images[0]
            elif isinstance(result, list) and len(result) > 0:
                return result[0]
            elif isinstance(result, Image.Image):
                return result
            else:
                raise ValueError("Unexpected pipeline output format.")
        except Exception as exc:
            logger.error("[InferenceWorker] Inference execution failed: %s", exc)
            raise RuntimeError(f"FASHN VTON generation error: {exc}") from exc

    def _generate_mock_composite(
        self,
        person_image: Image.Image,
        garment_image: Image.Image,
        category: TryOnCategory
    ) -> Image.Image:
        """Generate high-quality blended composite for CI / development testing."""
        # Standard FASHN VTON resolution: 576x864
        base = person_image.convert("RGBA").resize((576, 864), Image.Resampling.LANCZOS)
        g_w = int(576 * 0.72)
        g_h = int(864 * 0.48)
        garment_resized = garment_image.convert("RGBA").resize((g_w, g_h), Image.Resampling.LANCZOS)

        # Center on upper torso
        x = (576 - g_w) // 2
        y = int(864 * 0.22) if category == TryOnCategory.TOPS else (int(864 * 0.48) if category == TryOnCategory.BOTTOMS else int(864 * 0.18))

        base.paste(garment_resized, (x, y), garment_resized)
        return base.convert("RGB")


inference_worker = InferenceWorker()
