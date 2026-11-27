"""Image redaction.

Presidio's image redactor uses OCR to find text and paints over it. TAPISAN keeps
the same shape with a pluggable engine so the OCR dependency stays optional:

* :class:`TesseractEngine` - `pytesseract` + the `tesseract` binary (the same
  engine Presidio uses);
* any object with ``read(image) -> list[TextBox]``, which is what the tests use.

Only text that OCR can read is redacted. That is a real limitation: a photo of
an NRIC that OCR misses is not protected. The docstring says so, the README says
so, and the tests exercise the plumbing rather than pretending OCR is perfect.
"""

from __future__ import annotations

import io
from collections.abc import Iterable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Protocol

from .pipeline import Pipeline
from .types import RedactionStats


@dataclass(frozen=True)
class TextBox:
    """One OCR word, in image pixel coordinates."""

    text: str
    left: int
    top: int
    width: int
    height: int
    confidence: float = 0.0
    line: int = 0


@dataclass
class ImageRedaction:
    output: bytes | None
    stats: RedactionStats
    boxes: int = 0
    engine: str = ""
    size: tuple[int, int] = (0, 0)
    findings: list[str] = field(default_factory=list)

    def save(self, path: str | Path) -> Path:
        if self.output is None:
            raise ValueError("no output image produced")
        target = Path(path)
        target.write_bytes(self.output)
        return target


class OCREngine(Protocol):
    name: str

    def read(self, image: Any) -> list[TextBox]: ...


class TesseractEngine:
    """Tesseract via pytesseract, grouping words into lines."""

    name = "tesseract"

    def __init__(self, lang: str = "eng", *, psm: int = 6) -> None:
        self.lang = lang
        self.psm = psm

    def read(self, image: Any) -> list[TextBox]:
        try:
            import pytesseract
            from pytesseract import Output
        except ImportError as exc:  # pragma: no cover - environment dependent
            raise RuntimeError(
                "image redaction needs pytesseract and the tesseract binary: "
                "pip install 'tapisan[image]' and install tesseract-ocr"
            ) from exc

        data = pytesseract.image_to_data(
            image, lang=self.lang, config=f"--psm {self.psm}", output_type=Output.DICT
        )
        boxes: list[TextBox] = []
        line_keys: dict[tuple[int, int, int], int] = {}
        for index, raw in enumerate(data["text"]):
            word = (raw or "").strip()
            if not word:
                continue
            try:
                confidence = float(data["conf"][index])
            except (TypeError, ValueError):
                confidence = -1.0
            if confidence < 0:
                continue
            key = (data["block_num"][index], data["par_num"][index], data["line_num"][index])
            line = line_keys.setdefault(key, len(line_keys))
            boxes.append(
                TextBox(
                    text=word,
                    left=int(data["left"][index]),
                    top=int(data["top"][index]),
                    width=int(data["width"][index]),
                    height=int(data["height"][index]),
                    confidence=confidence,
                    line=line,
                )
            )
        return boxes


def _union(boxes: Iterable[TextBox]) -> tuple[int, int, int, int]:
    items = list(boxes)
    left = min(b.left for b in items)
    top = min(b.top for b in items)
    right = max(b.left + b.width for b in items)
    bottom = max(b.top + b.height for b in items)
    return left, top, right - left, bottom - top


def _line_text(boxes: list[TextBox]) -> tuple[str, list[tuple[int, int, TextBox]]]:
    """Join one line's words and remember each word's character range."""
    parts: list[str] = []
    ranges: list[tuple[int, int, TextBox]] = []
    cursor = 0
    for box in boxes:
        if parts:
            parts.append(" ")
            cursor += 1
        start = cursor
        parts.append(box.text)
        cursor += len(box.text)
        ranges.append((start, cursor, box))
    return "".join(parts), ranges


def redact_image(
    source: str | Path | bytes,
    *,
    pipeline: Pipeline | None = None,
    engine: OCREngine | None = None,
    output: str | Path | None = None,
    padding: int = 3,
    fill: str = "black",
) -> ImageRedaction:
    """Detect text in an image and paint over any box containing a finding.

    Parameters
    ----------
    source:
        Path or raw bytes. Bytes are useful for in-memory pipelines.
    pipeline:
        Configured :class:`tapisan.Pipeline`. Defaults to a Malaysia policy.
    engine:
        OCR engine. Defaults to :class:`TesseractEngine`.
    output:
        Optional path; the result is also returned as bytes.
    padding:
        Pixels added around a redacted box so anti-aliased edges do not survive.
    """
    try:
        from PIL import Image, ImageDraw
    except ImportError as exc:  # pragma: no cover - environment dependent
        raise RuntimeError("image redaction needs Pillow: pip install 'tapisan[image]'") from exc

    from .policy import Policy

    pipeline = pipeline or Pipeline(policy=Policy(countries=["MY"]))
    engine = engine or TesseractEngine()

    if isinstance(source, bytes):
        image = Image.open(io.BytesIO(source))
    else:
        image = Image.open(source)
    image = image.convert("RGB")

    boxes = engine.read(image)
    stats = RedactionStats(chars_in=sum(len(b.text) for b in boxes))
    findings: list[str] = []
    painted = 0

    by_line: dict[int, list[TextBox]] = {}
    for box in boxes:
        by_line.setdefault(box.line, []).append(box)

    draw = ImageDraw.Draw(image)
    for line_boxes in by_line.values():
        line_boxes.sort(key=lambda b: b.left)
        text, ranges = _line_text(line_boxes)
        spans = pipeline.analyze(text)
        for span in spans:
            hit = [box for start, end, box in ranges if start < span.end and span.start < end]
            if not hit:
                continue
            left, top, width, height = _union(hit)
            draw.rectangle(
                [left - padding, top - padding, left + width + padding, top + height + padding],
                fill=fill,
            )
            painted += 1
            findings.append(span.entity_type)
            stats.spans += 1
            stats.chars_masked += span.length
            stats.by_entity[span.entity_type] = stats.by_entity.get(span.entity_type, 0) + 1
            if span.country:
                stats.by_country[span.country] = stats.by_country.get(span.country, 0) + 1

    buffer = io.BytesIO()
    image.save(buffer, format="PNG")
    payload = buffer.getvalue()
    stats.chars_out = stats.chars_in
    result = ImageRedaction(
        output=payload,
        stats=stats,
        boxes=painted,
        engine=getattr(engine, "name", type(engine).__name__),
        size=image.size,
        findings=findings,
    )
    if output is not None:
        result.save(output)
    return result
