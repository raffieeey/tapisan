"""Real OCR path, exercised only when tesseract is installed.

The deterministic geometry tests live in ``test_image.py`` and always run. This
file proves the actual engine wiring end to end: render text, OCR it, detect the
NRIC, paint it out.
"""

from __future__ import annotations

import io
import shutil

import pytest

pytest.importorskip("PIL")
pytest.importorskip("pytesseract")

from PIL import Image, ImageDraw, ImageFont

from tapisan import Pipeline, Policy
from tapisan.image import TesseractEngine, redact_image

FONT = "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf"

pytestmark = [
    pytest.mark.skipif(shutil.which("tesseract") is None, reason="tesseract binary not installed"),
    pytest.mark.skipif(not __import__("os").path.exists(FONT), reason="DejaVu font not installed"),
]


def test_tesseract_finds_and_redacts_an_nric():
    image = Image.new("RGB", (900, 200), "white")
    draw = ImageDraw.Draw(image)
    font = ImageFont.truetype(FONT, 38)
    draw.text((40, 60), "Customer NRIC 900101-14-5567", fill="black", font=font)
    buffer = io.BytesIO()
    image.save(buffer, format="PNG")

    result = redact_image(
        buffer.getvalue(),
        pipeline=Pipeline(policy=Policy(countries=["MY"])),
        engine=TesseractEngine(),
    )
    assert result.stats.spans >= 1
    assert "MY_NRIC" in result.findings

    original = Image.open(io.BytesIO(buffer.getvalue())).convert("RGB")
    output = Image.open(io.BytesIO(result.output)).convert("RGB")
    region = [(x, y) for x in range(150, 780, 4) for y in range(55, 115, 2)]
    before = sum(1 for xy in region if original.getpixel(xy) == (0, 0, 0))
    after = sum(1 for xy in region if output.getpixel(xy) == (0, 0, 0))
    # Painting must add substantially more black than the glyphs already had;
    # a test that only looks for "some black pixel" passes with painting disabled.
    assert after > before * 2, f"painting did not increase coverage: {before} -> {after}"
