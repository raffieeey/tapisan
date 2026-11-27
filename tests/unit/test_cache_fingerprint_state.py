"""A recogniser whose behaviour lives outside its attributes must not be answered from a stale cache entry.

``functools.partial`` keeps its function and arguments out of ``__dict__``, and a
bound builtin such as ``allowed.__contains__`` keeps its set in ``__self__``.
Each test changes that hidden state after a scan and checks the second scan
against an uncached pipeline built the same way.
"""

from __future__ import annotations

import copy
import functools
import json
import re

from tapisan import Pipeline, Policy
from tapisan.analyzer.recognizers.base import FunctionRecognizer, RegexRecognizer

CODE = "ZETA-1001"
PAYLOAD = {"messages": [{"role": "user", "content": (
    "Case notes: " + "the customer called about the account and asked for a callback. " * 6
    + f"Code {CODE}."
)}]}


def _find(text: str, word: str):
    return [(m.start(), m.end(), 0.9, {}) for m in re.finditer(word, text)]


def _second_scan(build, change) -> tuple[str, str]:
    cached = Pipeline(policy=Policy(countries="MY"))
    build(cached)
    cached.redact_obj(copy.deepcopy(PAYLOAD), session_id="s")
    change(cached)
    got, _ = cached.redact_obj(copy.deepcopy(PAYLOAD), session_id="s")
    plain = Pipeline(policy=Policy(countries="MY"), scan_cache_bytes=0)
    build(plain)
    change(plain)
    want, _ = plain.redact_obj(copy.deepcopy(PAYLOAD), session_id="s")
    return json.dumps(got), json.dumps(want)


def test_mutating_the_set_behind_a_bound_builtin_validator_is_not_served_from_the_cache():
    allowed: set[str] = set()

    def build(pipe):
        pipe.analyzer.recognizers.append(RegexRecognizer(
            r"\bZETA-\d{4}\b", entity_type="TICKET_CODE", sensitivity="high", base_score=0.9,
            validator=allowed.__contains__, flags=0))

    got, want = _second_scan(build, lambda _pipe: allowed.add(CODE))
    assert CODE not in want
    assert got == want


def test_swapping_a_partial_recogniser_is_not_served_from_the_cache():
    def build(pipe):
        pipe.analyzer.recognizers.append(FunctionRecognizer(
            functools.partial(_find, word="NOMATCH"), entity_type="TICKET_CODE", sensitivity="high",
            base_score=0.9))

    def change(pipe):
        pipe.analyzer.recognizers[-1].fn = functools.partial(_find, word=r"ZETA-\d{4}")

    got, want = _second_scan(build, change)
    assert CODE not in want
    assert got == want


def test_an_object_whose_state_the_fingerprint_cannot_see_turns_the_cache_off():
    """An exception keeps ``args`` outside ``__dict__``; such an instance turns the cache off."""
    pipe = Pipeline(policy=Policy(countries="MY"))
    # A recogniser of its own: the built-in ones are shared by every engine.
    recogniser = RegexRecognizer(r"\bZETA-\d{4}\b", entity_type="TICKET_CODE", flags=0)
    recogniser.extra = LookupError("ZETA")
    pipe.analyzer.recognizers.append(recogniser)
    pipe.redact_obj(copy.deepcopy(PAYLOAD), session_id="s")
    assert pipe.scan_cache.stats()["bypassed"] == 1
    assert len(pipe.scan_cache) == 0
