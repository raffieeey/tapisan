"""Analyzer engine: registry, execution and overlap resolution."""

from __future__ import annotations

import os
from dataclasses import replace
from typing import Sequence

from ..types import Span, merge_spans
from .context_model import IdentifierContextModel
from .countries import PACKS, build_recognizers, normalise_countries
from .recognizers.base import Recognizer
from .recognizers.generic import GENERIC
from .recognizers.malaysia import keep_generic_phone


class RecognizerError(RuntimeError):
    """A recognizer raised, so the text was not fully inspected.

    The message names the recognizer and the exception type only.  The original
    exception is not chained: its message can quote the text being scanned.
    """


class AnalyzerEngine:
    """Run every enabled recognizer and return non-overlapping spans.

    Parameters
    ----------
    countries:
        Country pack codes (``"MY"``, ``"MY,SG"``, ``["all"]``).  Generic
        recognizers are always enabled because emails, cards and API keys are
        not country-specific.
    score_threshold:
        Minimum confidence.  Lower means more recall and more false positives.
    strict:
        When a recognizer raises, raise :class:`RecognizerError` (the default).
        A skipped recognizer looks exactly like "nothing found", so a caller
        that redacts on the result would send what that recognizer exists to
        catch.  ``strict=False`` restores skip-and-continue for exploratory use.
    """

    def __init__(
        self,
        countries: Sequence[str] | str | None = ("MY",),
        *,
        score_threshold: float = 0.5,
        include_generic: bool = True,
        include_literals: bool = True,
        extra_recognizers: Sequence[Recognizer] = (),
        strict: bool = True,
        context_model: IdentifierContextModel | None = None,
        use_context_model: bool = False,
    ) -> None:
        self.countries = normalise_countries(countries)
        self.score_threshold = score_threshold
        self.strict = strict
        # The learned context scorer only judges Malaysian identifier candidates.
        # It is optional so a caller can reproduce the pre-1.3 behaviour, and it
        # is skipped when no weights file ships with the installation.
        env = os.environ.get("TAPISAN_CONTEXT_MODEL", "").strip().lower()
        env_on = env in {"1", "on", "true", "yes"}
        if context_model is not None:
            self.context_model = context_model
        elif use_context_model or env_on:
            self.context_model = IdentifierContextModel.load()
        else:
            self.context_model = None
        self.recognizers: list[Recognizer] = []
        if include_generic:
            self.recognizers.extend(GENERIC)
        for code in self.countries:
            self.recognizers.extend(build_recognizers(PACKS[code], include_literals=include_literals))
        self.recognizers.extend(extra_recognizers)
        # Deterministic order keeps output stable across runs and Python versions.
        self.recognizers.sort(key=lambda r: r.name)

    # ------------------------------------------------------------------ #
    def analyze(
        self,
        text: str,
        *,
        entities: set[str] | None = None,
        score_threshold: float | None = None,
        country: str | None = None,
    ) -> list[Span]:
        if not text:
            return []
        threshold = self.score_threshold if score_threshold is None else score_threshold
        found: list[Span] = []
        scan_entities = entities
        generic_phone_only = entities is not None and "PHONE_NUMBER" in entities and "MY_PHONE" not in entities
        if generic_phone_only and "MY" in self.countries:
            scan_entities = (entities or set()) | {"MY_PHONE"}
        for recognizer in self.recognizers:
            if country and recognizer.country and recognizer.country != country:
                continue
            try:
                found.extend(recognizer.analyze(text, entities=scan_entities))
            except Exception as exc:
                if self.strict:
                    raise RecognizerError(
                        f"recognizer {recognizer.name!r} failed ({type(exc).__name__}); "
                        "the text was not fully inspected"
                    ) from None
                continue
        if self.context_model is not None and "MY" in self.countries:
            found = self.context_model.apply(text, found)
        if generic_phone_only:
            found = [replace(s, entity_type="PHONE_NUMBER") if s.entity_type == "MY_PHONE" else s for s in found]
        strong = [span for span in found if span.score >= threshold and span.length > 0]
        if "MY" in self.countries and (country is None or country == "MY"):
            # Suppress format/context collisions, not all domestic-looking
            # phones. An explicit foreign country retains its generic fallback.
            strong = [
                span for span in strong
                if span.entity_type != "PHONE_NUMBER" or span.country == "MY"
                or keep_generic_phone(text, span, my_only=len(self.countries) == 1)
            ]
        return merge_spans(strong)

    # ------------------------------------------------------------------ #
    def available_entities(self) -> dict[str, dict[str, str]]:
        out: dict[str, dict[str, str]] = {}
        for recognizer in self.recognizers:
            out.setdefault(
                recognizer.entity_type,
                {
                    "country": recognizer.country or "generic",
                    "category": recognizer.category,
                    "sensitivity": recognizer.sensitivity,
                },
            )
        return dict(sorted(out.items()))

    def describe(self) -> dict[str, object]:
        return {
            "countries": self.countries,
            "threshold": self.score_threshold,
            "recognizers": len(self.recognizers),
            "entities": len(self.available_entities()),
        }
