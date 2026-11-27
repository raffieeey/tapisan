"""Structured data: records, CSV and (optionally) pandas DataFrames.

The rule is the same as everywhere else: only string cells are inspected, the
schema is preserved, and no cell is silently dropped.
"""

from __future__ import annotations

import csv
import io
from collections.abc import Iterable, Sequence
from pathlib import Path
from typing import Any

from .pipeline import Pipeline
from .types import RedactionStats


def _merge(total: RedactionStats, part: RedactionStats) -> None:
    total.spans += part.spans
    total.chars_in += part.chars_in
    total.chars_out += part.chars_out
    total.chars_masked += part.chars_masked
    total.residual_spans += part.residual_spans
    total.residual_chars += part.residual_chars
    for key, value in part.by_entity.items():
        total.by_entity[key] = total.by_entity.get(key, 0) + value
    for key, value in part.by_country.items():
        total.by_country[key] = total.by_country.get(key, 0) + value


def redact_records(
    records: Iterable[dict[str, Any]],
    *,
    pipeline: Pipeline,
    fields: Sequence[str] | None = None,
) -> tuple[list[dict[str, Any]], RedactionStats]:
    """Return a new list of records with string fields redacted.

    ``fields`` limits which keys are inspected. By default every string value is
    scanned, which is the safer choice for exported data.
    """
    allowed = set(fields) if fields else None
    out: list[dict[str, Any]] = []
    stats = RedactionStats()
    for record in records:
        row: dict[str, Any] = {}
        for key, value in record.items():
            if isinstance(value, str) and (allowed is None or key in allowed):
                result = pipeline.redact(value)
                row[key] = result.text
                _merge(stats, result.stats)
            else:
                row[key] = value
        out.append(row)
    return out, stats


def redact_csv(
    source: str | Path | io.TextIOBase,
    *,
    pipeline: Pipeline,
    output: str | Path | None = None,
    fields: Sequence[str] | None = None,
    encoding: str = "utf-8",
) -> tuple[str, RedactionStats]:
    """Redact a CSV and return the new text (optionally writing it)."""
    if hasattr(source, "read"):
        text = source.read()
    elif isinstance(source, (str, Path)):
        text = Path(source).read_text(encoding=encoding, errors="replace")
    else:
        raise TypeError("source must be a path or a text stream")
    reader = csv.DictReader(io.StringIO(text))
    records = list(reader)
    redacted, stats = redact_records(records, pipeline=pipeline, fields=fields)
    buffer = io.StringIO()
    writer = csv.DictWriter(buffer, fieldnames=reader.fieldnames or [])
    writer.writeheader()
    writer.writerows(redacted)
    result = buffer.getvalue()
    if output is not None:
        Path(output).write_text(result, encoding=encoding)
    return result, stats


def redact_dataframe(df: Any, *, pipeline: Pipeline, columns: Sequence[str] | None = None):
    """Redact string columns of a pandas DataFrame; returns ``(df, stats)``.

    pandas is optional. The function is import-guarded so the core package stays
    dependency-free.
    """
    try:
        import pandas as pd
    except ImportError as exc:  # pragma: no cover - environment dependent
        raise RuntimeError("redact_dataframe needs pandas: pip install 'tapisan[structured]'") from exc

    if not isinstance(df, pd.DataFrame):
        raise TypeError("df must be a pandas DataFrame")
    out = df.copy()
    stats = RedactionStats()
    targets = list(columns) if columns else list(out.columns)
    for column in targets:
        if column not in out.columns:
            raise KeyError(f"unknown column {column!r}")
        for index, value in out[column].items():
            if isinstance(value, str):
                result = pipeline.redact(value)
                out.at[index, column] = result.text
                _merge(stats, result.stats)
    return out, stats
