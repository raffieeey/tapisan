"""Core value objects shared by the analyzer, anonymizer and proxy."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Iterable


@dataclass(frozen=True, slots=True)
class Span:
    """One detected piece of sensitive text.

    ``start``/``end`` are character offsets into the *original* string.  ``text``
    is duplicated for convenience so callers do not have to slice.
    """

    start: int
    end: int
    entity_type: str
    text: str
    score: float = 0.6
    recognizer: str = ""
    country: str = ""
    category: str = ""
    sensitivity: str = "medium"
    meta: dict[str, Any] = field(default_factory=dict, compare=False)

    @property
    def length(self) -> int:
        return self.end - self.start

    def overlaps(self, other: "Span") -> bool:
        return self.start < other.end and other.start < self.end

    def to_dict(self) -> dict[str, Any]:
        return {
            "start": self.start,
            "end": self.end,
            "entity_type": self.entity_type,
            "text": self.text,
            "score": round(self.score, 4),
            "recognizer": self.recognizer,
            "country": self.country,
            "category": self.category,
            "sensitivity": self.sensitivity,
        }


@dataclass(slots=True)
class RedactionItem:
    """A span that was actually rewritten, plus what it became."""

    entity_type: str
    original: str
    replacement: str
    operator: str
    start: int
    end: int
    score: float = 0.0
    country: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "entity_type": self.entity_type,
            "original": self.original,
            "replacement": self.replacement,
            "operator": self.operator,
            "start": self.start,
            "end": self.end,
            "score": round(self.score, 4),
            "country": self.country,
        }


@dataclass(slots=True)
class RedactionStats:
    """Per-call accounting used by the dashboard."""

    spans: int = 0
    chars_in: int = 0
    chars_out: int = 0
    chars_masked: int = 0
    residual_spans: int = 0
    residual_chars: int = 0
    by_entity: dict[str, int] = field(default_factory=dict)
    by_country: dict[str, int] = field(default_factory=dict)

    @property
    def tokens_masked_est(self) -> float:
        """Rough token estimate (4 characters per token).

        This is a heuristic, labelled as such everywhere it is exposed.  It is
        useful for relative comparisons, not billing.
        """
        return round(self.chars_masked / 4.0, 1)

    @property
    def chars_saved(self) -> int:
        """Net characters removed from the payload (surrogates can add a few)."""
        return max(0, self.chars_in - self.chars_out)

    @property
    def reduction_ratio(self) -> float:
        """Share of the payload that no longer reaches the provider."""
        if not self.chars_in:
            return 0.0
        return round(self.chars_saved / self.chars_in, 4)

    def to_dict(self) -> dict[str, Any]:
        return {
            "spans": self.spans,
            "chars_in": self.chars_in,
            "chars_out": self.chars_out,
            "chars_masked": self.chars_masked,
            "chars_saved": self.chars_saved,
            "tokens_masked_est": self.tokens_masked_est,
            "residual_spans": self.residual_spans,
            "residual_chars": self.residual_chars,
            "reduction_ratio": self.reduction_ratio,
            "by_entity": dict(self.by_entity),
            "by_country": dict(self.by_country),
        }


@dataclass(slots=True)
class Redaction:
    """Result of one redact() call."""

    text: str
    items: list[RedactionItem] = field(default_factory=list)
    stats: RedactionStats = field(default_factory=RedactionStats)
    original: str = ""
    vault: Any = None
    session_id: str = "default"

    @property
    def changed(self) -> bool:
        return bool(self.items)

    def restore(self, text: str | None = None) -> str:
        """Undo the redaction for text produced in the same vault session.

        The caller normally passes the model's answer; with no argument the
        original (input) string is returned unchanged, which makes the method
        safe to call in a chain.
        """
        from .anonymizer.vault import default_vault

        target = self.text if text is None else text
        vault = self.vault or default_vault()
        return vault.restore(target, self.session_id)

    def to_dict(self) -> dict[str, Any]:
        return {
            "text": self.text,
            "items": [i.to_dict() for i in self.items],
            "stats": self.stats.to_dict(),
        }


def merge_spans(spans: Iterable[Span]) -> list[Span]:
    """Resolve overlaps: highest score wins, then longest, then earliest."""
    ordered = sorted(spans, key=lambda s: (-s.score, -s.length, s.start))
    kept: list[Span] = []
    for span in ordered:
        if any(span.overlaps(other) for other in kept):
            continue
        kept.append(span)
    return sorted(kept, key=lambda s: s.start)
