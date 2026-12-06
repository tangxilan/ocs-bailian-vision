"""Image parsing, downloading, and Pillow preprocessing for OCS image questions."""

from __future__ import annotations

import asyncio
import base64
import binascii
import hashlib
import math
import re
from dataclasses import dataclass
from io import BytesIO
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

import httpx
from PIL import Image

from .config import AppConfig

# Matches OCS 5.0 answerer-env.ts IMAGE_URL_REGEX
IMAGE_URL_REGEX = re.compile(
    r"https?://[^\s\u4e00-\u9fff\uff00-\uffef]+?\.(?:png|jpe?g|gif|bmp|webp|svg)(?:\?[^\s\u4e00-\u9fff\uff00-\uffef]*)?",
    re.IGNORECASE,
)

_DATA_URL_RE = re.compile(r"^data:([^;,]+)?(?:;[^,]*)?;base64,(.+)$", re.DOTALL)
_SENTINEL_STRINGS = {
    "",
    "undefined",
    "null",
    "${suggestion_title}",
    "${suggestion_options}",
    "${images}",
    "${title}",
    "${options}",
}
_USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
)


@dataclass
class ProcessedImage:
    """Normalized image ready for Bailian VLM and UI thumbnail preview."""

    index: int
    data_url: str
    thumbnail_url: str
    sha256: str
    width: int
    height: int
    original_width: int
    original_height: int


def clean_sentinel(value: Any) -> str:
    """Normalize unresolved OCS placeholders or undefined strings to empty string."""
    if value is None:
        return ""
    text = str(value)
    if text.strip() in _SENTINEL_STRINGS:
        return ""
    return text


def parse_images_field(raw_images: Any) -> list[str]:
    """Parse OCS images field safely whether passed as list or stringified data URLs."""
    if raw_images is None:
        return []
    if isinstance(raw_images, (list, tuple)):
        return [str(item).strip() for item in raw_images if str(item).strip()]
    if not isinstance(raw_images, str):
        return []

    raw = raw_images.strip()
    if raw in _SENTINEL_STRINGS:
        return []

    # Handle JSON array string if a caller serialized env.images as JSON.
    if raw.startswith("[") and raw.endswith("]"):
        import json

        try:
            parsed = json.loads(raw)
            if isinstance(parsed, list):
                return [str(item).strip() for item in parsed if str(item).strip()]
        except Exception:
            pass

    # OCS resolvePlaceHolder stringifies arrays with Array.prototype.toString() (comma-joined).
    # Data URLs contain commas (data:image/png;base64,...), so split only before a new data:image/ or http(s):// item.
    if "data:image/" in raw:
        parts = re.split(r",(?=(?:data:image/|https?://))", raw)
        return [p.strip() for p in parts if p.strip()]

    parts = [p.strip() for p in raw.split(",")]
    return [p for p in parts if p]


def decode_data_url_to_bytes(item: str) -> bytes | None:
    """Decode a data URL or raw base64 string into raw image bytes."""
    s = item.strip()
    if not s:
        return None
    m = _DATA_URL_RE.match(s)
    b64_str = m.group(2) if m else s
    b64_str = re.sub(r"\s+", "", b64_str)
    if not b64_str:
        return None
    # Fix missing padding if needed.
    pad = (-len(b64_str)) % 4
    if pad:
        b64_str += "=" * pad
    try:
        return base64.b64decode(b64_str, validate=False)
    except (binascii.Error, ValueError):
        return None


def _encode_image_data_url(img: Image.Image, fmt: str, quality: int = 92) -> str:
    buf = BytesIO()
    if fmt == "PNG":
        img.save(buf, format="PNG", optimize=True)
        mime = "image/png"
    else:
        img.save(buf, format="JPEG", quality=quality, optimize=True)
        mime = "image/jpeg"
    b64 = base64.b64encode(buf.getvalue()).decode("ascii")
    return f"data:{mime};base64,{b64}"


def process_image_bytes(
    raw_bytes: bytes,
    index: int,
    white_bg: bool = True,
    min_dim: int = 28,
    max_dim: int = 2048,
) -> ProcessedImage:
    """Decode, composite transparency onto white, resize bounds, and create thumbnail."""
    sha256 = hashlib.sha256(raw_bytes).hexdigest()

    with Image.open(BytesIO(raw_bytes)) as src:
        orig_w, orig_h = src.size
        has_alpha = src.mode in ("RGBA", "LA") or (
            src.mode == "P" and "transparency" in src.info
        )

        if white_bg and has_alpha:
            rgba = src.convert("RGBA")
            bg = Image.new("RGBA", rgba.size, (255, 255, 255, 255))
            img = Image.alpha_composite(bg, rgba).convert("RGB")
        else:
            img = src.convert("RGB")

    w, h = img.size

    # Upscale tiny images so VL models (e.g., Qwen-VL / Doubao) do not reject them.
    if min(w, h) < min_dim and w > 0 and h > 0:
        scale = min(max(min_dim / w, min_dim / h), 16.0)
        new_w = max(1, int(math.ceil(w * scale)))
        new_h = max(1, int(math.ceil(h * scale)))
        img = img.resize((new_w, new_h), Image.Resampling.LANCZOS)
        w, h = img.size

        # If extreme aspect ratio (e.g., 1x200 line) still leaves one side < min_dim, pad on white canvas.
        if min(w, h) < min_dim:
            canvas_w = max(w, min_dim)
            canvas_h = max(h, min_dim)
            canvas = Image.new("RGB", (canvas_w, canvas_h), (255, 255, 255))
            canvas.paste(img, ((canvas_w - w) // 2, (canvas_h - h) // 2))
            img = canvas
            w, h = img.size

    # Downscale very large images to save tokens and keep within Bailian limits.
    if max(w, h) > max_dim:
        scale = max_dim / max(w, h)
        new_w = max(1, int(round(w * scale)))
        new_h = max(1, int(round(h * scale)))
        img = img.resize((new_w, new_h), Image.Resampling.LANCZOS)
        w, h = img.size

    # Prefer lossless PNG for dense tables/formulas; fall back to high-quality JPEG only if huge.
    if w * h <= 2_500_000:
        png_url = _encode_image_data_url(img, fmt="PNG")
        if len(png_url) <= 4_800_000:
            data_url = png_url
        else:
            data_url = _encode_image_data_url(img, fmt="JPEG", quality=92)
    else:
        data_url = _encode_image_data_url(img, fmt="JPEG", quality=92)

    # Thumbnail for monitor/bank storage
    thumb = img.copy()
    thumb.thumbnail((180, 180), Image.Resampling.LANCZOS)
    thumb_fmt = "PNG" if (thumb.width * thumb.height <= 20_000) else "JPEG"
    thumbnail_url = _encode_image_data_url(thumb, fmt=thumb_fmt, quality=80)

    return ProcessedImage(
        index=index,
        data_url=data_url,
        thumbnail_url=thumbnail_url,
        sha256=sha256,
        width=w,
        height=h,
        original_width=orig_w,
        original_height=orig_h,
    )


async def download_image_url(url: str, timeout: float = 8.0) -> bytes | None:
    """Download an image URL with anti-hotlink Referer header."""
    parsed = urlparse(url)
    if parsed.scheme not in ("http", "https"):
        return None
    referer = f"{parsed.scheme}://{parsed.netloc}/"
    headers = {
        "User-Agent": _USER_AGENT,
        "Referer": referer,
    }
    try:
        async with httpx.AsyncClient(
            timeout=timeout, follow_redirects=True
        ) as client:
            resp = await client.get(url, headers=headers)
            if resp.status_code == 200 and resp.content:
                return resp.content
    except Exception:
        return None
    return None


async def _resolve_item_bytes(item: str, timeout: float = 8.0) -> bytes | None:
    s = item.strip()
    if s.startswith("http://") or s.startswith("https://"):
        return await download_image_url(s, timeout=timeout)
    return decode_data_url_to_bytes(s)


async def prepare_question_images(
    raw_title: str,
    raw_options: str,
    suggestion_title: str,
    suggestion_options: str,
    raw_images: Any,
    config: AppConfig,
) -> tuple[str, str, list[ProcessedImage]]:
    """Prepare normalized title, options, and processed images for model solving.

    Supports both:
    1. OCS 5.0 imageOptimize payload (`images` + `suggestion_title` / `suggestion_options`)
    2. Fallback extraction & downloading of image URLs from `title` / `options`
    """
    title_clean = clean_sentinel(raw_title)
    options_clean = clean_sentinel(raw_options)
    sug_title = clean_sentinel(suggestion_title)
    sug_options = clean_sentinel(suggestion_options)
    image_items = parse_images_field(raw_images)

    if image_items:
        raw_bytes_list = await asyncio.gather(
            *(_resolve_item_bytes(item) for item in image_items)
        )
        processed: list[ProcessedImage] = []
        for idx, raw_bytes in enumerate(raw_bytes_list, start=1):
            if not raw_bytes:
                continue
            try:
                processed.append(
                    process_image_bytes(
                        raw_bytes,
                        index=idx,
                        white_bg=config.white_bg_for_transparent,
                        min_dim=config.min_image_dimension,
                        max_dim=config.max_image_dimension,
                    )
                )
            except Exception:
                continue

        eff_title = sug_title or title_clean
        eff_options = sug_options or options_clean
        return eff_title, eff_options, processed

    # Fallback: extract image URLs from raw_title & raw_options when OCS imageOptimize is off
    # or caller sent raw URLs directly.
    if config.auto_download_image_urls:
        found_urls: list[str] = []
        seen: set[str] = set()
        for text in (title_clean, options_clean):
            if not text:
                continue
            for url in IMAGE_URL_REGEX.findall(text):
                if url not in seen:
                    seen.add(url)
                    found_urls.append(url)

        if found_urls:
            downloaded = await asyncio.gather(
                *(download_image_url(u) for u in found_urls)
            )
            processed = []
            eff_title = title_clean
            eff_options = options_clean
            for url, raw_bytes in zip(found_urls, downloaded):
                if not raw_bytes:
                    continue
                next_idx = len(processed) + 1
                try:
                    p_img = process_image_bytes(
                        raw_bytes,
                        index=next_idx,
                        white_bg=config.white_bg_for_transparent,
                        min_dim=config.min_image_dimension,
                        max_dim=config.max_image_dimension,
                    )
                except Exception:
                    continue
                processed.append(p_img)
                placeholder = f" [图片{next_idx}] "
                eff_title = eff_title.replace(url, placeholder)
                if eff_options:
                    eff_options = eff_options.replace(url, placeholder)
            if processed:
                return eff_title, eff_options, processed

    return sug_title or title_clean, sug_options or options_clean, []


def save_processed_images(images: list[ProcessedImage], images_dir: Path) -> None:
    """Persist full-resolution processed images to disk by SHA-256 for later re-think."""
    if not images:
        return
    images_dir.mkdir(parents=True, exist_ok=True)
    for img in images:
        if not img.sha256 or not img.data_url:
            continue
        safe_sha = re.sub(r"[^a-fA-F0-9_-]", "", img.sha256)
        if not safe_sha:
            continue
        ext = ".png" if img.data_url.startswith("data:image/png") else ".jpg"
        target = images_dir / f"{safe_sha}{ext}"
        if target.exists():
            continue
        raw = decode_data_url_to_bytes(img.data_url)
        if raw:
            target.write_bytes(raw)


def load_processed_images_for_rethink(
    image_hashes: list[str],
    fallback_thumbnails: list[str],
    images_dir: Path,
) -> tuple[list[ProcessedImage], bool]:
    """Load persisted full-res images for re-thinking; fall back to thumbnails for legacy rows.

    Returns (images, used_full_images).
    """
    result: list[ProcessedImage] = []
    used_full = False

    for i, sha in enumerate(image_hashes):
        safe_sha = re.sub(r"[^a-fA-F0-9_-]", "", str(sha or ""))
        loaded_url = ""
        if safe_sha and images_dir.exists():
            for ext, mime in ((".png", "image/png"), (".jpg", "image/jpeg")):
                candidate = images_dir / f"{safe_sha}{ext}"
                if candidate.is_file():
                    raw = candidate.read_bytes()
                    if raw:
                        b64 = base64.b64encode(raw).decode("ascii")
                        loaded_url = f"data:{mime};base64,{b64}"
                        used_full = True
                        break
        if not loaded_url and i < len(fallback_thumbnails) and fallback_thumbnails[i]:
            loaded_url = fallback_thumbnails[i]
        if loaded_url:
            thumb_url = fallback_thumbnails[i] if i < len(fallback_thumbnails) else ""
            result.append(
                ProcessedImage(
                    index=len(result) + 1,
                    data_url=loaded_url,
                    thumbnail_url=thumb_url,
                    sha256=safe_sha,
                    width=0,
                    height=0,
                    original_width=0,
                    original_height=0,
                )
            )

    if not result and fallback_thumbnails:
        for thumb in fallback_thumbnails:
            if not thumb:
                continue
            result.append(
                ProcessedImage(
                    index=len(result) + 1,
                    data_url=thumb,
                    thumbnail_url=thumb,
                    sha256="",
                    width=0,
                    height=0,
                    original_width=0,
                    original_height=0,
                )
            )

    return result, used_full
