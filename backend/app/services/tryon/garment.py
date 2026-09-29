"""
Garment preprocessor: category detection, image fetching, and optional background removal.
"""
from __future__ import annotations

import io
import logging
import re
from typing import Optional, Dict

import httpx
from PIL import Image, ImageDraw, ImageFilter

from .models import TryOnCategory
from .validator import ImageValidator, ImageValidationError

logger = logging.getLogger("dealfinder.tryon.garment")

# In-memory garment image cache (URL -> clean RGB PIL Image bytes)
_GARMENT_CACHE: Dict[str, bytes] = {}
_TRANSPARENT_GARMENT_CACHE: Dict[str, bytes] = {}
_MAX_CACHE_ENTRIES = 50


class GarmentProcessor:
    @staticmethod
    def infer_category(title: str, explicit_category: Optional[TryOnCategory] = None) -> TryOnCategory:
        """
        Map DealFinder fashion titles and queries to FASHN's 3 official categories:
        - tops
        - bottoms
        - one-pieces
        """
        if explicit_category:
            return explicit_category

        t = (title or "").lower().strip()

        # 1. One-pieces
        one_piece_patterns = [
            r"\bdress\b", r"\bkurt[ia]\b", r"\bgown\b", r"\bjumpsuit\b",
            r"\banarkali\b", r"\bromper\b", r"\bmaxi\b", r"\bkurta set\b",
            r"\bsuit set\b", r"\bsaree\b", r"\blehenga\b"
        ]
        if any(re.search(pat, t) for pat in one_piece_patterns):
            return TryOnCategory.ONE_PIECES

        # 2. Bottoms
        bottom_patterns = [
            r"\bjean[s]?\b", r"\btrouser[s]?\b", r"\bpant[s]?\b", r"\bshort[s]?\b",
            r"\btrackpant[s]?\b", r"\bjogger[s]?\b", r"\blegging[s]?\b", r"\bskirt\b",
            r"\bchinos\b", r"\bcargos?\b", r"\bpyjama[s]?\b", r"\bpajama[s]?\b"
        ]
        if any(re.search(pat, t) for pat in bottom_patterns):
            return TryOnCategory.BOTTOMS

        # 3. Default to Tops (shirts, t-shirts, polo, hoodies, jackets, sweaters, tops, etc.)
        return TryOnCategory.TOPS

    @staticmethod
    async def fetch_garment_image(garment_url: str) -> Image.Image:
        """Fetch e-commerce garment image, validate, and return PIL Image."""
        valid_url = ImageValidator.validate_garment_url(garment_url)

        if valid_url in _GARMENT_CACHE:
            try:
                return Image.open(io.BytesIO(_GARMENT_CACHE[valid_url]))
            except Exception:
                pass

        headers = {
            "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/128.0.0.0 Safari/537.36",
            "Accept": "image/avif,image/webp,image/apng,image/svg+xml,image/*,*/*;q=0.8",
        }

        async with httpx.AsyncClient(timeout=12.0, follow_redirects=True) as client:
            try:
                res = await client.get(valid_url, headers=headers)
                if res.status_code != 200:
                    raise ImageValidationError(f"Could not retrieve garment image from store (HTTP {res.status_code}).")
                content = res.content
            except httpx.RequestError as exc:
                raise ImageValidationError(f"Network error fetching garment image: {exc}") from exc

        try:
            img = Image.open(io.BytesIO(content)).convert("RGB")
        except Exception as exc:
            raise ImageValidationError("Retrieved garment asset is not a valid image format.") from exc

        # Cache standard output
        buf = io.BytesIO()
        img.save(buf, format="JPEG", quality=95)
        if len(_GARMENT_CACHE) >= _MAX_CACHE_ENTRIES:
            _GARMENT_CACHE.pop(next(iter(_GARMENT_CACHE)))
        _GARMENT_CACHE[valid_url] = buf.getvalue()

        return img

    @staticmethod
    def extract_transparent_garment(img: Image.Image) -> Image.Image:
        """
        Isolate garment from e-commerce product photos and create a transparent PNG asset.
        Removes studio backdrops, white backgrounds, and floor borders while preserving
        clothing graphics, patterns, logos, collars, and sleeves.
        """
        try:
            import rembg
            return rembg.remove(img)
        except (ImportError, Exception):
            pass

        # High-performance boundary-connected floodfill alpha extraction
        w, h = img.size
        rgb = img.convert("RGB")

        # 1. Sample perimeter border pixels to determine dominant background tone
        border_pixels = []
        step_x = max(1, w // 40)
        step_y = max(1, h // 40)
        for x in range(0, w, step_x):
            border_pixels.append(rgb.getpixel((x, 0)))
            border_pixels.append(rgb.getpixel((x, h - 1)))
        for y in range(0, h, step_y):
            border_pixels.append(rgb.getpixel((0, y)))
            border_pixels.append(rgb.getpixel((w - 1, y)))

        bg_r = sum(p[0] for p in border_pixels) / len(border_pixels)
        bg_g = sum(p[1] for p in border_pixels) / len(border_pixels)
        bg_b = sum(p[2] for p in border_pixels) / len(border_pixels)

        # 2. Build candidate mask: 0 for candidate background, 255 for clothing
        mask = Image.new("L", (w, h), 255)
        pixels = rgb.load()
        mask_pixels = mask.load()

        bg_tol = 42.0
        for y in range(h):
            for x in range(w):
                r, g, b = pixels[x, y]
                dist = ((r - bg_r) ** 2 + (g - bg_g) ** 2 + (b - bg_b) ** 2) ** 0.5
                if dist < bg_tol:
                    mask_pixels[x, y] = 0

        # 3. Flood-fill from outer boundaries so internal whites (buttons, logos) remain opaque
        # 128 = verified external background
        for x in range(0, w, 2):
            if mask_pixels[x, 0] == 0:
                ImageDraw.floodfill(mask, (x, 0), 128)
            if mask_pixels[x, h - 1] == 0:
                ImageDraw.floodfill(mask, (x, h - 1), 128)
        for y in range(0, h, 2):
            if mask_pixels[0, y] == 0:
                ImageDraw.floodfill(mask, (0, y), 128)
            if mask_pixels[w - 1, y] == 0:
                ImageDraw.floodfill(mask, (w - 1, y), 128)

        # 4. Map 128 -> alpha 0, everything else -> alpha 255
        final_mask = Image.new("L", (w, h), 255)
        f_pixels = final_mask.load()
        for y in range(h):
            for x in range(w):
                if mask_pixels[x, y] == 128:
                    f_pixels[x, y] = 0
                else:
                    f_pixels[x, y] = 255

        # 5. Smooth and feather edges
        final_mask = final_mask.filter(ImageFilter.GaussianBlur(radius=1.2))

        rgba = rgb.convert("RGBA")
        rgba.putalpha(final_mask)
        return rgba

    @classmethod
    def extract_garment_isolated(cls, img: Image.Image) -> Image.Image:
        """Alias for extract_transparent_garment for backwards compatibility."""
        return cls.extract_transparent_garment(img)

    @classmethod
    async def get_transparent_garment_png(cls, garment_url: str) -> bytes:
        """Fetch garment image, extract transparent PNG asset, and return PNG bytes with caching."""
        valid_url = ImageValidator.validate_garment_url(garment_url)
        if valid_url in _TRANSPARENT_GARMENT_CACHE:
            return _TRANSPARENT_GARMENT_CACHE[valid_url]

        raw_img = await cls.fetch_garment_image(valid_url)
        transparent_img = cls.extract_transparent_garment(raw_img)

        buf = io.BytesIO()
        transparent_img.save(buf, format="PNG", optimize=True)
        png_bytes = buf.getvalue()

        if len(_TRANSPARENT_GARMENT_CACHE) >= _MAX_CACHE_ENTRIES:
            _TRANSPARENT_GARMENT_CACHE.pop(next(iter(_TRANSPARENT_GARMENT_CACHE)))
        _TRANSPARENT_GARMENT_CACHE[valid_url] = png_bytes
        return png_bytes

