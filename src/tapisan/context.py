"""Keyword-proximity scoring.

A regex hit is evidence; a nearby word like "NRIC" or "account no" is what turns
a 12-digit number into a confident finding.  The scorer is deliberately simple
and explainable: the closest keyword wins, with an exponential decay over a
fixed character window.
"""

from __future__ import annotations

import math
import re
from typing import Iterable, Sequence

_WORD = re.compile(r"[a-z0-9]+")


def _norm(text: str) -> str:
    return text.lower()


def boost_for(
    text: str,
    start: int,
    end: int,
    keywords: Sequence[str],
    *,
    window: int = 80,
    max_boost: float = 0.30,
    decay: float = 0.012,
) -> float:
    """Return a confidence boost in ``[0, max_boost]``.

    The nearest keyword within ``window`` characters on either side decides the
    boost; distance is measured from the keyword edge to the span edge.
    """
    if not keywords:
        return 0.0
    left = _norm(text[max(0, start - window) : start])
    right = _norm(text[end : end + window])
    best = math.inf
    for keyword in keywords:
        needle = keyword.lower()
        pos = left.rfind(needle)
        if pos != -1:
            best = min(best, len(left) - (pos + len(needle)))
        pos = right.find(needle)
        if pos != -1:
            best = min(best, pos)
    if best is math.inf:
        return 0.0
    return round(min(max_boost, max_boost * math.exp(-decay * best)), 4)


def has_negative_context(
    text: str, start: int, end: int, words: Iterable[str], *, window: int = 40
) -> bool:
    """True when a placeholder marker such as "dummy" sits immediately before.

    Only the left side is inspected: a label precedes its value ("dummy NRIC:
    900101-14-5567"), while scanning the right side produces false negatives
    whenever an unrelated word like ``example`` appears in a nearby email or URL.
    """
    left = _norm(text[max(0, start - window) : start])
    return any(word.lower() in left for word in words)


def capitalised_name_runs(text: str) -> list[tuple[int, int, str]]:
    """Heuristic person-name candidates: 2-4 capitalised tokens.

    This is intentionally conservative.  It exists so the default install can
    catch ``Encik Ahmad bin Ali`` without a 600 MB NER model; it will miss names
    in lower case and should be treated as a recall aid, not ground truth.
    """
    runs: list[tuple[int, int, str]] = []
    for match in re.finditer(r"\b(?:[A-Z][a-z]{1,20})(?:\s+(?:bin|binti|a/l|anak)\s+)?(?:\s+[A-Z][a-z]{1,20}){1,3}\b", text):
        runs.append((match.start(), match.end(), match.group(0)))
    return runs
