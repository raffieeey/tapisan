"""Image redaction plumbing.

OCR itself is not tested here; the engine is injected so the geometry, detection
mapping and painting logic can be verified deterministically.
"""

from __future__ import annotations

import io

import pytest

pytest.importorskip("PIL")
from PIL import Image, ImageDraw

from tapisan import Pipeline, Policy
from tapisan.image import TextBox, redact_image


class FakeEngine:
    name = "fake"

    def __init__(self, boxes):
        self._boxes = boxes

    def read(self, image):
        return list(self._boxes)


def make_image():
    img = Image.new("RGB", (640, 220), "white")
    draw = ImageDraw.Draw(img)
    draw.text((20, 30), "NRIC", fill="black")
    draw.text((90, 30), "900101-14-5567", fill="black")
    draw.text((20, 140), "hello", fill="black")
    return img


def boxes():
    return [
        TextBox("NRIC", 20, 30, 55, 14, 95.0, line=0),
        TextBox("900101-14-5567", 90, 30, 160, 14, 95.0, line=0),
        TextBox("hello", 20, 140, 45, 14, 95.0, line=1),
    ]


def test_redacts_only_the_line_with_pii():
    img = make_image()
    buffer = io.BytesIO()
    img.save(buffer, format="PNG")
    result = redact_image(
        buffer.getvalue(),
        pipeline=Pipeline(policy=Policy(countries=["MY"])),
        engine=FakeEngine(boxes()),
    )
    assert result.stats.spans == 1
    assert result.boxes == 1
    out = Image.open(io.BytesIO(result.output)).convert("RGB")
    original = Image.open(io.BytesIO(buffer.getvalue())).convert("RGB")
    assert out.getpixel((100, 37)) == (0, 0, 0)          # inside the NRIC line
    assert out.getpixel((620, 210)) == original.getpixel((620, 210))  # blank corner untouched


def test_non_pii_image_is_unchanged():
    img = make_image()
    buffer = io.BytesIO()
    img.save(buffer, format="PNG")
    only_benign = [TextBox("hello", 20, 140, 45, 14, 95.0, line=0)]
    result = redact_image(
        buffer.getvalue(),
        pipeline=Pipeline(policy=Policy(countries=["MY"])),
        engine=FakeEngine(only_benign),
    )
    assert result.stats.spans == 0
    out = Image.open(io.BytesIO(result.output)).convert("RGB")
    original = Image.open(io.BytesIO(buffer.getvalue())).convert("RGB")
    assert out.getpixel((30, 147)) == original.getpixel((30, 147))
