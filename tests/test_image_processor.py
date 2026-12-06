"""Tests for image parsing, transparency compositing, resizing, and URL fallback."""

from __future__ import annotations

import base64
from io import BytesIO

from PIL import Image

from app.config import AppConfig
from app.image_processor import (
    decode_data_url_to_bytes,
    parse_images_field,
    prepare_question_images,
    process_image_bytes,
)


def _make_png_bytes(
    size: tuple[int, int],
    mode: str = "RGB",
    color: tuple[int, ...] = (10, 20, 30),
) -> bytes:
    img = Image.new(mode, size, color)
    buf = BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue()


def _to_data_url(raw: bytes, mime: str = "image/png") -> str:
    return f"data:{mime};base64,{base64.b64encode(raw).decode('ascii')}"


def test_parse_images_field_list_and_comma_joined():
    d1 = _to_data_url(_make_png_bytes((20, 20), color=(255, 0, 0)))
    d2 = _to_data_url(_make_png_bytes((20, 20), color=(0, 255, 0)))

    assert parse_images_field([d1, d2]) == [d1, d2]

    # Simulate JS Array.toString() comma joining where data URLs already contain commas
    joined = f"{d1},{d2}"
    assert parse_images_field(joined) == [d1, d2]

    assert parse_images_field("${images}") == []
    assert parse_images_field("undefined") == []
    assert parse_images_field(None) == []


def test_transparent_png_composited_to_white():
    # Transparent RGBA image with black pixel at center and alpha=0 at corner
    img = Image.new("RGBA", (40, 40), (0, 0, 0, 0))
    img.putpixel((20, 20), (0, 0, 0, 255))
    buf = BytesIO()
    img.save(buf, format="PNG")

    processed = process_image_bytes(buf.getvalue(), index=1, white_bg=True)
    decoded = decode_data_url_to_bytes(processed.data_url)
    assert decoded is not None
    with Image.open(BytesIO(decoded)) as out:
        assert out.mode == "RGB"
        assert out.getpixel((0, 0)) == (255, 255, 255)
        assert out.getpixel((20, 20)) == (0, 0, 0)


def test_tiny_image_upscaled_and_oversized_downscaled():
    tiny = _make_png_bytes((6, 8), color=(0, 0, 0))
    p_tiny = process_image_bytes(tiny, index=1, min_dim=28, max_dim=1536)
    assert p_tiny.width >= 28
    assert p_tiny.height >= 28
    assert p_tiny.original_width == 6
    assert p_tiny.original_height == 8

    huge = _make_png_bytes((2400, 1200), color=(100, 120, 140))
    p_huge = process_image_bytes(huge, index=2, min_dim=28, max_dim=1024)
    assert max(p_huge.width, p_huge.height) == 1024
    assert p_huge.width == 1024
    assert p_huge.height == 512

    # Dense engineering table (e.g. 1600x900) must stay lossless PNG for sharp digits
    table_img = _make_png_bytes((1600, 900), color=(255, 255, 255))
    p_table = process_image_bytes(table_img, index=3, min_dim=28, max_dim=2048)
    assert p_table.width == 1600
    assert p_table.height == 900
    assert p_table.data_url.startswith("data:image/png;base64,")


def test_prepare_question_images_ocs_payload():
    import asyncio

    d1 = _to_data_url(_make_png_bytes((32, 32), color=(255, 0, 0)))
    d2 = _to_data_url(_make_png_bytes((32, 32), color=(0, 0, 255)))
    cfg = AppConfig()

    title, opts, imgs = asyncio.run(
        prepare_question_images(
            raw_title="原始题目 https://a.com/1.png",
            raw_options="A. https://a.com/2.png\nB. 纯文字",
            suggestion_title="原始题目  [图片1] ",
            suggestion_options="A.  [图片2] \nB. 纯文字",
            raw_images=[d1, d2],
            config=cfg,
        )
    )
    assert "[图片1]" in title
    assert "[图片2]" in opts
    assert len(imgs) == 2
    assert imgs[0].sha256 != imgs[1].sha256
