"""
Pydantic data models and enums for the DealFinder Virtual Try-On subsystem.
"""
from __future__ import annotations

from enum import Enum
from typing import Optional, Dict, Any
from pydantic import BaseModel, Field


class TryOnCategory(str, Enum):
    TOPS = "tops"
    BOTTOMS = "bottoms"
    ONE_PIECES = "one-pieces"


class TryOnMode(str, Enum):
    BROWSER_ONLY = "browser_only"
    LOCAL_GPU = "local_gpu"
    REMOTE_WORKER = "remote_worker"


class TryOnJobStatus(str, Enum):
    QUEUED = "queued"
    PREPROCESSING = "preprocessing"
    GENERATING = "generating"
    COMPLETED = "completed"
    FAILED = "failed"
    CANCELLED = "cancelled"


class TryOnJobRequest(BaseModel):
    product_id: Optional[str] = Field(None, description="Unique variant key or deal ID")
    product_title: Optional[str] = Field("DealFinder Fashion Item", description="Product title to infer clothing category")
    garment_image_url: str = Field(..., description="Public image URL of the garment from e-commerce retailer")
    person_image_base64: Optional[str] = Field(None, description="Base64 encoded JPEG or PNG image of person")
    person_image: Optional[str] = Field(None, description="Alias for person_image_base64")
    category: Optional[TryOnCategory] = Field(None, description="Explicit category: tops, bottoms, or one-pieces")
    store_name: Optional[str] = Field(None, description="Retailer name (Myntra, AJIO, etc.)")

    def get_person_image_b64(self) -> str:
        b64 = self.person_image_base64 or self.person_image
        if not b64 or len(b64) < 50:
            raise ValueError("Person image base64 is missing or invalid.")
        return b64


class TryOnJobResponse(BaseModel):
    job_id: str
    status: TryOnJobStatus
    created_at: str
    progress_percent: int = 0
    message: str = "Job queued"
    category: TryOnCategory
    product_title: str
    store_name: Optional[str] = None
    result_image_url: Optional[str] = None
    result_image_base64: Optional[str] = None
    execution_time_ms: Optional[float] = None
    error: Optional[str] = None


class TryOnHealthResponse(BaseModel):
    status: str
    configured_mode: TryOnMode
    recommended_mode: TryOnMode
    cuda_available: bool
    gpu_name: Optional[str] = None
    vram_total_gb: Optional[float] = None
    vram_free_gb: Optional[float] = None
    system_ram_gb: float
    active_jobs: int
    queue_depth: int
    max_queue_size: int
    fashn_installed: bool
    weights_present: bool
    retention_policy_minutes: int = 15
    licensing_compliance: Dict[str, Any]

