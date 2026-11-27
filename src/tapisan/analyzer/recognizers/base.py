"""Recognizer primitives.

A recognizer turns text into :class:`tapisan.types.Span` objects.  Three families
cover almost everything:

* :class:`RegexRecognizer` - regex plus optional checksum plus optional context
  keywords.  This is the workhorse for national IDs, cards, API keys and phones.
* :class:`FunctionRecognizer` - arbitrary Python for formats that need parsing
  (addresses, names, composite identifiers).
* :class:`LiteralRecognizer` - dictionary terms, used for PDPA sensitive
  attributes such as religion or political affiliation.
"""

from __future__ import annotations

import re
from abc import ABC, abstractmethod
from typing import Any, Callable, Iterable, Sequence

from ...context import boost_for, has_negative_context
from ...types import Span


class Recognizer(ABC):
    """Base class.  ``entity_type`` is the label surfaced to users and policy."""

    entity_type: str = "GENERIC"
    country: str = ""
    category: str = "generic"
    sensitivity: str = "medium"
    base_score: float = 0.6

    def __init__(self, *, name: str | None = None) -> None:
        self.name = name or self.__class__.__name__

    @abstractmethod
    def analyze(self, text: str, *, entities: set[str] | None = None) -> list[Span]:
        """Return candidate spans.  ``entities`` is an optional allow-list."""

    def _enabled(self, entities: set[str] | None) -> bool:
        return entities is None or self.entity_type in entities

    def _span(
        self,
        text: str,
        start: int,
        end: int,
        *,
        score: float | None = None,
        meta: dict[str, Any] | None = None,
    ) -> Span:
        return Span(
            start=start,
            end=end,
            entity_type=self.entity_type,
            text=text[start:end],
            score=self.base_score if score is None else max(0.0, min(0.99, score)),
            recognizer=self.name,
            country=self.country,
            category=self.category,
            sensitivity=self.sensitivity,
            meta=meta or {},
        )


class RegexRecognizer(Recognizer):
    """Regex + checksum + context recognizer.

    Parameters
    ----------
    pattern:
        Compiled or string regex.  The first capturing group is used when
        present, otherwise the whole match.
    validator:
        ``fn(str) -> bool``.  A rejection discards the candidate outright.
    context:
        Keywords that raise confidence when nearby (``NRIC``, ``account no``).
    negative_context:
        Keywords that suppress the candidate (``example``, ``dummy``).
    context_boost:
        Maximum confidence added by a nearby keyword.
    """

    def __init__(
        self,
        pattern: str | re.Pattern[str],
        *,
        entity_type: str,
        country: str = "",
        category: str = "generic",
        sensitivity: str = "medium",
        base_score: float = 0.6,
        validator: Callable[[str], bool] | None = None,
        context: Sequence[str] = (),
        negative_context: Sequence[str] = ("dummy", "placeholder", "redacted", "sample value", "xxxx"),
        context_boost: float = 0.32,
        context_window: int = 80,
        flags: int = re.IGNORECASE,
        group: int = 0,
        name: str | None = None,
    ) -> None:
        super().__init__(name=name)
        self.entity_type = entity_type
        self.country = country
        self.category = category
        self.sensitivity = sensitivity
        self.base_score = base_score
        self.pattern = re.compile(pattern, flags) if isinstance(pattern, str) else pattern
        self.validator = validator
        self.context = tuple(context)
        self.negative_context = tuple(negative_context)
        self.context_boost = context_boost
        self.context_window = context_window
        self.group = group

    def analyze(self, text: str, *, entities: set[str] | None = None) -> list[Span]:
        if not self._enabled(entities):
            return []
        found: list[Span] = []
        for match in self.pattern.finditer(text):
            start, end = match.span(self.group)
            if start < 0 or end <= start:
                continue
            raw = text[start:end]
            if self.validator is not None and not self.validator(raw):
                continue
            if has_negative_context(text, start, end, self.negative_context):
                continue
            score = self.base_score
            if self.context:
                score += boost_for(
                    text, start, end, self.context, window=self.context_window,
                    max_boost=self.context_boost,
                )
            found.append(self._span(text, start, end, score=score, meta={"raw": raw}))
        return found


class FunctionRecognizer(Recognizer):
    """Wrap a callable returning ``(start, end, score, meta)`` tuples."""

    def __init__(
        self,
        fn: Callable[[str], Iterable[tuple[int, int, float, dict[str, Any]]]],
        *,
        entity_type: str,
        country: str = "",
        category: str = "generic",
        sensitivity: str = "medium",
        base_score: float = 0.6,
        name: str | None = None,
    ) -> None:
        super().__init__(name=name)
        self.entity_type = entity_type
        self.country = country
        self.category = category
        self.sensitivity = sensitivity
        self.base_score = base_score
        self.fn = fn

    def analyze(self, text: str, *, entities: set[str] | None = None) -> list[Span]:
        if not self._enabled(entities):
            return []
        out: list[Span] = []
        for start, end, score, meta in self.fn(text):
            if 0 <= start < end <= len(text):
                out.append(self._span(text, start, end, score=score, meta=meta))
        return out


class LiteralRecognizer(Recognizer):
    """Dictionary matcher for sensitive attributes (religion, politics, health)."""

    def __init__(
        self,
        terms: Sequence[str],
        *,
        entity_type: str,
        country: str = "",
        category: str = "sensitive_attribute",
        sensitivity: str = "high",
        base_score: float = 0.62,
        context: Sequence[str] = (),
        context_boost: float = 0.2,
        name: str | None = None,
        flags: int = re.IGNORECASE,
    ) -> None:
        super().__init__(name=name)
        self.entity_type = entity_type
        self.country = country
        self.category = category
        self.sensitivity = sensitivity
        self.base_score = base_score
        self.context = tuple(context)
        self.context_boost = context_boost
        # Longest first so "Islamophobia" does not shadow "Islam".
        ordered = sorted({t for t in terms if t}, key=len, reverse=True)
        self.pattern = re.compile(r"\b(?:" + "|".join(re.escape(t) for t in ordered) + r")\b", flags)

    def analyze(self, text: str, *, entities: set[str] | None = None) -> list[Span]:
        if not self._enabled(entities):
            return []
        out: list[Span] = []
        for match in self.pattern.finditer(text):
            score = self.base_score
            if self.context:
                score += boost_for(text, match.start(), match.end(), self.context, max_boost=self.context_boost)
            out.append(self._span(text, match.start(), match.end(), score=score))
        return out
