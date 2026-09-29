"""
Input validation, SSRF security guards, and image payload integrity checks.
"""
from __future__ import annotations

import base64
import io
import urllib.parse
from typing import Tuple

from PIL import Image


ALLOWED_RETAILER_DOMAINS = {
    "myntra.com", "assets.myntassets.com", "images.unsplash.com",
    "ajio.com", "assets.ajio.com", "assets.tatacliq.com", "tatacliq.com",
    "amazon.com", "amazon.in", "m.media-amazon.com", "images-na.ssl-images-amazon.com",
    "flipkart.com", "rukminim1.flixcart.com", "rukminim2.flixcart.com",
    "meesho.com", "images.meesho.com", "snapdeal.com", "i1.sdlcdn.com", "i2.sdlcdn.com",
    "croma.com", "media.croma.com", "reliancedigital.in"
}

MAX_IMAGE_SIZE_BYTES = 10 * 1024 * 1024  # 10 MB
MIN_DIMENSION = 256
MAX_DIMENSION = 4096


class ImageValidationError(Exception):
    pass


class ImageValidator:
    @staticmethod
    def validate_garment_url(url: str) -> str:
        """Validate garment URL against SSRF and unsupported protocols."""
        if not url or not isinstance(url, str):
            raise ImageValidationError("Garment image URL is missing.")

        url_str = url.strip()
        parsed = urllib.parse.urlparse(url_str)
        if parsed.scheme not in ("http", "https"):
            raise ImageValidationError(f"Invalid URL protocol '{parsed.scheme}'. Must be HTTP or HTTPS.")

        hostname = (parsed.hostname or "").lower()
        if not hostname:
            raise ImageValidationError("URL must include a valid domain hostname.")

        is_allowed = any(hostname == d or hostname.endswith("." + d) for d in ALLOWED_RETAILER_DOMAINS)
        if not is_allowed:
            # Check if domain looks like an internal/private network to prevent SSRF
            if (
                hostname in ("localhost", "127.0.0.1", "0.0.0.0")
                or hostname.startswith("192.168.")
                or hostname.startswith("10.")
                or hostname.startswith("172.")
                or hostname.startswith("169.254.")
            ):
                raise ImageValidationError("Private and internal IP addresses are strictly forbidden.")
            raise ImageValidationError(f"Garment image host '{hostname}' is not in the approved retailer list.")

        return url_str

    @staticmethod
    def decode_and_sanitize_person_image(b64_string: str) -> Tuple[bytes, Image.Image]:
        """
        Validate base64 string, enforce size/dimensions, and strip all EXIF metadata.
        Returns clean PNG/JPEG bytes and PIL Image.
        """
        if not b64_string or not isinstance(b64_string, str):
            raise ImageValidationError("Person image is empty or invalid.")

        # Strip data URL prefix if present
        payload = b64_string.strip()
        if "," in payload and "data:image" in payload[:40]:
            payload = payload.split(",", 1)[1]

        try:
            raw_bytes = base64.b64decode(payload)
        except Exception as exc:
            raise ImageValidationError("Person image could not be decoded from Base64.") from exc

        if len(raw_bytes) > MAX_IMAGE_SIZE_BYTES:
            raise ImageValidationError(f"Image file size ({len(raw_bytes)/(1024*1024):.1f}MB) exceeds maximum limit of 10MB.")

        try:
            with Image.open(io.BytesIO(raw_bytes)) as img:
                img.verify()
        except Exception as exc:
            raise ImageValidationError("Person image data is corrupted or not a valid image format.") from exc

        # Re-open for actual processing and strip EXIF
        try:
            img = Image.open(io.BytesIO(raw_bytes))
            # Convert to RGB to discard alpha or CMYK
            rgb_img = img.convert("RGB")
            w, h = rgb_img.size

            if w < MIN_DIMENSION or h < MIN_DIMENSION:
                raise ImageValidationError(f"Image dimensions ({w}x{h}) are too small. Minimum required is {MIN_DIMENSION}x{MIN_DIMENSION}px.")

            if w > MAX_DIMENSION or h > MAX_DIMENSION:
                # Downsample proportionally
                rgb_img.thumbnail((MAX_DIMENSION, MAX_DIMENSION), Image.Resampling.LANCZOS)

            # Export sanitized buffer without metadata
            buf = io.BytesIO()
            rgb_img.save(buf, format="JPEG", quality=95, optimize=True)
            clean_bytes = buf.getvalue()
            return clean_bytes, rgb_img
        except ImageValidationError:
            raise
        except Exception as exc:
            raise ImageValidationError(f"Failed sanitizing user image: {exc}") from exc
