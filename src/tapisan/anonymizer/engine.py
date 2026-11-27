"""Anonymizer engine: turn spans into rewritten text."""

from __future__ import annotations

from collections.abc import Mapping, Sequence

from ..policy import OperatorConfig, Policy
from ..types import Redaction, RedactionItem, RedactionStats, Span
from .operators import OperatorError, apply_operator
from .vault import Vault, default_vault


def _protected_chars(operator: str, original: str, replacement: str) -> int:
    """How many characters of the original are no longer readable.

    This is deliberately operator-aware.  A mask that replaces one of fourteen
    digits protects one character, not fourteen; `keep` protects none.  Treating
    every detection as fully protected is how a privacy dashboard starts lying.
    """
    if operator == "keep" or replacement == original:
        return 0
    if operator == "mask":
        return sum(1 for a, b in zip(original, replacement) if a != b)
    return len(original)


class AnonymizerEngine:
    """Apply a policy to a list of spans.

    Replacements are applied right-to-left so earlier offsets stay valid.  The
    engine never mutates its inputs.
    """

    def anonymize(
        self,
        text: str,
        spans: Sequence[Span],
        *,
        policy: Policy | None = None,
        vault: Vault | None = None,
        session_id: str = "default",
        operators: Mapping[str, OperatorConfig] | None = None,
    ) -> Redaction:
        policy = policy or Policy()
        vault = vault or default_vault()
        ordered = sorted(spans, key=lambda s: s.start, reverse=True)
        items: list[RedactionItem] = []
        out = text
        stats = RedactionStats(chars_in=len(text))

        for span in ordered:
            if not policy.allows(span.entity_type):
                continue
            config = (operators or {}).get(span.entity_type) or policy.operator_for(
                span.entity_type, span.sensitivity
            )
            try:
                replacement = apply_operator(
                    config.type,
                    span.text,
                    config.params,
                    entity_type=span.entity_type,
                    vault=vault,
                    session_id=session_id,
                )
            except (OperatorError, ValueError, TypeError, KeyError):
                # Fail closed: an operator that cannot run must not leak the
                # original value.  Tokenisation always works.
                replacement = vault.tokenise(span.entity_type, span.text, session_id)
                config = OperatorConfig("tokenize")

            protected = _protected_chars(config.type, span.text, replacement)
            stats.spans += 1
            stats.chars_masked += protected
            stats.residual_chars += max(0, len(span.text) - protected)
            if protected < len(span.text):
                stats.residual_spans += 1
            stats.by_entity[span.entity_type] = stats.by_entity.get(span.entity_type, 0) + 1
            if span.country:
                stats.by_country[span.country] = stats.by_country.get(span.country, 0) + 1

            if replacement == span.text:
                continue
            out = out[: span.start] + replacement + out[span.end :]
            items.append(
                RedactionItem(
                    entity_type=span.entity_type,
                    original=span.text,
                    replacement=replacement,
                    operator=config.type,
                    start=span.start,
                    end=span.end,
                    score=span.score,
                    country=span.country,
                )
            )

        items.sort(key=lambda i: i.start)
        stats.chars_out = len(out)
        return Redaction(
            text=out,
            items=items,
            stats=stats,
            original=text,
            vault=vault,
            session_id=session_id,
        )
