"""Learned context scorer for Malaysian identifiers.

A small logistic-regression scorer that judges candidates the recognisers have
already found. It replaces the hand-tuned context keywords for `MY_NRIC`,
`MY_PHONE` and `MY_SSM` with weights fitted on labelled data.

The features are the ones measured in `docs/EVALUATION.md`: character trigrams
on both sides of the candidate, the candidate's shape, its length, its digit
count, a line break in front, and the two preceding words. Inference is a
dictionary lookup and a dot product, so it runs without numpy or any other
dependency.

It is off by default: the default detector is rules only, and it keeps a
structurally valid NRIC even when the surrounding words say nothing. Turning it
on hands that judgement to the model. Measured on all four public MyPII-Bench
test splits (4,000 documents, 3,446 gold spans) micro F1 goes from 0.9395 to
0.9545, almost all of it precision, at the cost of one more missed gold span
(153 to 154). A candidate the text itself labels (`IC:`, `No. KP:`, `SSM:`) is
never vetoed; the model only decides the unlabelled ones.

Turn it on with `TAPISAN_CONTEXT_MODEL=1` or
`AnalyzerEngine(use_context_model=True)`.

Training is reproducible: `scripts/train_identifier_context.py` rebuilds the
JSON from labelled data, and `tests/unit/test_context_model.py` pins the
behaviour.
"""

from __future__ import annotations

import json
import re
from collections.abc import Iterable
from dataclasses import dataclass, replace
from pathlib import Path

from .. import validators
from ..types import Span

MODEL_ENTITIES = frozenset({"MY_NRIC", "MY_PHONE", "MY_SSM"})
# Structural checks are exposed so a caller can restore the stricter policy of
# 1.3.0-1.4.5 (`structural_veto_floor=0.05`). The shipped default does not use
# them: an unlabelled number that passes the NRIC date/state check is still
# often an account or tracking number, which is what the model is for.
STRUCTURAL_CHECKS = {
    "MY_NRIC": validators.my_nric,
    "MY_SSM": validators.my_ssm,
}
DEFAULT_MODEL_PATH = Path(__file__).with_name("models") / "identifier-context.json"


def candidate_shape(value: str) -> str:
    """Map a candidate to a shape string: digits to 0, letters to a."""
    out = []
    for char in value:
        if char.isdigit():
            out.append("0")
        elif char.isalpha():
            out.append("a")
        elif char == "\n":
            out.append("N")
        elif char.isspace():
            out.append(" ")
        else:
            out.append(char)
    return "".join(out)


def candidate_features(text: str, start: int, end: int) -> set[str]:
    """Feature names for one candidate. Training and inference share this."""
    out: set[str] = set()
    before = text[max(0, start - 24):start].lower()
    after = text[end:end + 24].lower()
    for i in range(len(before) - 2):
        out.add("b:" + before[i:i + 3])
    for i in range(len(after) - 2):
        out.add("a:" + after[i:i + 3])
    raw = text[start:end]
    out.add("shape:" + candidate_shape(raw))
    out.add("len:" + str(len(raw)))
    out.add("digits:" + str(sum(char.isdigit() for char in raw)))
    if "\n" in before[-3:]:
        out.add("nl:before")
    for word in re.findall(r"[A-Za-z]+", before)[-2:]:
        out.add("w:" + word)
    return out


@dataclass(frozen=True)
class EntityModel:
    bias: float
    weights: dict[str, float]

    def probability(self, features: Iterable[str]) -> float:
        total = self.bias
        for name in features:
            weight = self.weights.get(name)
            if weight is not None:
                total += weight
        # Numerically stable logistic function.
        if total >= 0:
            return 1.0 / (1.0 + pow(2.718281828459045, -total))
        exp = pow(2.718281828459045, total)
        return exp / (1.0 + exp)


@dataclass(frozen=True)
class IdentifierContextModel:
    """Per-entity logistic regression over recogniser candidates."""

    entities: dict[str, EntityModel]
    trained_on: str = ""
    threshold: float = 0.5
    # An identifier the text itself labels (`IC:`, `No. KP:`, `No. SSM:`) is
    # kept whatever the model thinks: the label is explicit evidence that this
    # number is the field it claims to be, and the model only exists to judge
    # candidates whose context is thin or contradictory. MyPII v2.1 gives phrase
    # context the same priority.
    protect_labelled_fields: bool = True
    # Optional extra protections, both off in the shipped opt-in mode. Setting
    # either is what turned this model into a near no-op before 1.4.6.
    #
    # Keep a candidate whose recogniser score is at least this value.
    strong_rule_score: float | None = None
    # Keep a structurally valid candidate the model still scores at least this.
    structural_veto_floor: float | None = None

    @classmethod
    def load(cls, path: Path | str | None = None) -> IdentifierContextModel | None:
        source = Path(path) if path is not None else DEFAULT_MODEL_PATH
        if not source.exists():
            return None
        payload = json.loads(source.read_text(encoding="utf-8"))
        entities = {
            name: EntityModel(bias=float(entry["bias"]),
                              weights={feature: float(weight) for feature, weight in entry["weights"].items()})
            for name, entry in payload["entities"].items()
        }
        return cls(entities=entities, trained_on=str(payload.get("trained_on", "")),
                   threshold=float(payload.get("threshold", 0.5)))

    def score(self, entity_type: str, text: str, start: int, end: int) -> float | None:
        model = self.entities.get(entity_type)
        if model is None:
            return None
        return model.probability(candidate_features(text, start, end))

    def apply(self, text: str, spans: list[Span]) -> list[Span]:
        """Replace each Malaysian identifier score with the model's probability."""
        out: list[Span] = []
        for span in spans:
            probability = self.score(span.entity_type, text, span.start, span.end)
            if probability is None:
                out.append(span)
                continue
            if self.protect_labelled_fields and (span.meta or {}).get("field_role") == span.entity_type:
                out.append(span)
                continue
            if self.strong_rule_score is not None and span.score >= self.strong_rule_score:
                out.append(span)
                continue
            check = STRUCTURAL_CHECKS.get(span.entity_type)
            if (self.structural_veto_floor is not None and check is not None
                    and check(text[span.start:span.end])
                    and probability >= self.structural_veto_floor):
                out.append(span)
                continue
            meta = {**span.meta, "context_model": True} if span.meta else {"context_model": True}
            out.append(replace(span, score=probability, meta=meta))
        return out
