"""
Pillow-based robust image processing and sanitization pipeline for Virtual Try-On.

Enforces:
1. Strict magic-byte format verification (JPEG, PNG, WebP only)
2. Immediate rejection of SVG, HTML, scripts, and animated multi-frame images
3. Pillow decompression bomb protection (MAX_IMAGE_PIXELS)
4. EXIF stripping and auto-orientation correction
5. RGB conversion (stripping color profiles, comments, malware vectors)
6. Downscaling to ≤ 1024px on long side preserving aspect ratio
7. Minimum resolution validation (e.g., ≥ 512px on short side for garments)
8. Output encoding to clean JPEG/WebP with deterministic SHA-256 hashing
"""
from __future__ import annotations

import hashlib
import io
from typing import Optional, Tuple
from PIL import Image, ImageOps, UnidentifiedImageError

# Hard limit decompression bomb guard (12 Megapixels max)
MAX_SAFE_IMAGE_PIXELS = 12_000_000
Image.MAX_IMAGE_PIXELS = MAX_SAFE_IMAGE_PIXELS

ALLOWED_IMAGE_FORMATS = {"JPEG", "PNG", "WEBP"}


class ImagePipelineError(ValueError):
    """Raised when an image fails format, resolution, or safety constraints."""
    pass


def get_image_sha256(data: bytes) -> str:
    """Computes SHA-256 hash of raw byte payload."""
    return hashlib.sha256(data).hexdigest()


def process_image(
    raw_data: bytes,
    max_long_side: int = 1024,
    min_short_side: Optional[int] = None,
    output_format: str = "JPEG",
    quality: int = 90,
) -> Tuple[bytes, str, int, int]:
    """Decodes, sanitizes, auto-orients, resizes, and encodes an image payload.

    Args:
        raw_data: Raw image bytes
        max_long_side: Maximum dimension for the longer edge (downscaled if larger)
        min_short_side: Minimum dimension allowed for the shorter edge (e.g. 512 for garments)
        output_format: "JPEG" or "WEBP"
        quality: Compression quality (1-100)

    Returns:
        (sanitized_bytes, sha256_hash, final_width, final_height)

    Raises:
        ImagePipelineError on invalid format, animated files, or dimension violations.
    """
    if not raw_data or len(raw_data) < 16:
        raise ImagePipelineError("Invalid image payload: payload is empty or too short.")

    # Guard against SVG / HTML / Script payloads before Pillow parsing
    head = raw_data[:1024].lower()
    if b"<svg" in head or b"<?xml" in head or b"<html" in head or b"<script" in head:
        raise ImagePipelineError("Vector (SVG) and XML/HTML formats are strictly forbidden.")

    try:
        bio = io.BytesIO(raw_data)
        with Image.open(bio) as img:
            fmt = (img.format or "").upper()
            if fmt not in ALLOWED_IMAGE_FORMATS:
                raise ImagePipelineError(f"Unsupported image format '{fmt}'. Only JPEG, PNG, and WebP are accepted.")

            # Reject animated formats (e.g. animated WebP, APNG, GIF)
            if getattr(img, "is_animated", False) or getattr(img, "n_frames", 1) > 1:
                raise ImagePipelineError("Animated images are strictly forbidden for Virtual Try-On.")

            # Apply orientation fix from EXIF tags before stripping EXIF
            try:
                img = ImageOps.exif_transpose(img)
            except Exception:
                pass

            orig_w, orig_h = img.size

            # Check minimum resolution if specified
            short_side = min(orig_w, orig_h)
            if min_short_side and short_side < min_short_side:
                raise ImagePipelineError(
                    f"Image resolution too low ({orig_w}x{orig_h}). "
                    f"Minimum short side required is {min_short_side}px."
                )

            # Convert to RGB (strips palette, CMYK, transparency, EXIF)
            if img.mode != "RGB":
                img = img.convert("RGB")

            # Downscale if long side exceeds max_long_side
            long_side = max(orig_w, orig_h)
            if long_side > max_long_side:
                scale = max_long_side / float(long_side)
                new_w = max(1, int(round(orig_w * scale)))
                new_h = max(1, int(round(orig_h * scale)))
                img = img.resize((new_w, new_h), Image.Resampling.LANCZOS)

            final_w, final_h = img.size

            out_bio = io.BytesIO()
            out_fmt = output_format.upper()
            if out_fmt == "WEBP":
                img.save(out_bio, format="WEBP", quality=quality, method=4)
            else:
                img.save(out_bio, format="JPEG", quality=quality, optimize=True)

            sanitized_bytes = out_bio.getvalue()
            out_hash = hashlib.sha256(sanitized_bytes).hexdigest()

            return sanitized_bytes, out_hash, final_w, final_h

    except (UnidentifiedImageError, OSError) as e:
        raise ImagePipelineError(f"Failed to decode image: corrupted or unidentifiable format ({e}).")
