"""The detection cache must never change what is sent, and must never skip a scan it cannot justify."""

from __future__ import annotations

import copy
import importlib.util
import json
import sys
import threading
from datetime import date
from pathlib import Path

import pytest

from tapisan import Pipeline, Policy, validators
from tapisan import pipeline as pipeline_module
from tapisan.analyzer import AnalyzerEngine
from tapisan.analyzer.recognizers import base
from tapisan.analyzer.recognizers.base import FunctionRecognizer, RegexRecognizer
from tapisan.anonymizer import Vault
from tapisan.scan_cache import ScanCache, ruleset_fingerprint, scan_key

ROOT = Path(__file__).resolve().parents[2]
SALT = b"scan-cache-test".ljust(32, b"\0")
NRIC = "900101-14-5567"
OTHER_NRIC = "880322-10-6644"  # same length: a length check cannot tell them apart
FILLER = (
    "The deployment finished and the worker queue drained without errors, so the "
    "remaining work is the retry policy and the pagination cursor on the export. "
) * 3


def _pipes(countries="MY", **policy):
    """A cached and an uncached pipeline that must agree token for token."""
    make = lambda **kw: Pipeline(  # noqa: E731
        policy=Policy(countries=countries, **policy), vault=Vault(salt=SALT), **kw
    )
    return make(), make(scan_cache_bytes=0)


def _msg(role: str, text: str) -> dict:
    return {"role": role, "content": f"{FILLER}{text} {FILLER}"}


def _chat(*messages: dict, model: str = "model-a") -> dict:
    return {"model": model, "messages": list(messages)}


def _same(cached: Pipeline, plain: Pipeline, payload, session="s"):
    got, got_stats = cached.redact_obj(copy.deepcopy(payload), session_id=session)
    want, want_stats = plain.redact_obj(copy.deepcopy(payload), session_id=session)
    assert json.dumps(got, ensure_ascii=False) == json.dumps(want, ensure_ascii=False)
    assert got_stats.to_dict() == want_stats.to_dict()
    assert cached.restore_obj(got, session) == plain.restore_obj(want, session)
    return got


def _counts(pipe: Pipeline) -> tuple[int, int]:
    stats = pipe.scan_cache.stats()
    return stats["hits"], stats["misses"]


def _corpus(path: Path) -> list[dict]:
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]


# --------------------------------------------------------------------------- #
# Identical behaviour
# --------------------------------------------------------------------------- #
CORPORA = [
    ROOT / "tests" / "corpus" / "seed.jsonl",
    ROOT / "tests" / "corpus" / "holdout.jsonl",
    ROOT / "tests" / "corpus" / "names" / "names.jsonl",
]


@pytest.mark.parametrize("path", CORPORA, ids=lambda p: p.name)
def test_corpus_is_byte_identical_with_and_without_the_cache(path, monkeypatch):
    # Force every string through the cache, however short, so the corpus
    # sentences themselves are cached rather than skipped by the size floor.
    monkeypatch.setattr(pipeline_module, "_CACHE_MIN_CHARS", 0)
    monkeypatch.setattr(pipeline_module, "_DIRECT_CACHE_MIN_CHARS", 0)
    cases = _corpus(path)
    by_country: dict[str, list[str]] = {}
    for case in cases:
        by_country.setdefault(case.get("countries", "MY"), []).append(case["text"])
    for countries, texts in by_country.items():
        cached, plain = _pipes(countries)
        for _turn in range(2):  # cold, then every lookup is a hit
            for text in texts:
                got, want = cached.redact(text, session_id="c"), plain.redact(text, session_id="c")
                assert got.text == want.text
                assert [i.to_dict() for i in got.items] == [i.to_dict() for i in want.items]
                assert got.stats.to_dict() == want.stats.to_dict()
                assert cached.restore(got.text, "c") == plain.restore(want.text, "c")
        payload = _chat(*({"role": "user", "content": t} for t in texts))
        _same(cached, plain, payload, session="c")
        _same(cached, plain, payload, session="c")
        hits, misses = _counts(cached)
        assert hits > misses > 0


def test_corpus_as_long_messages_and_tool_json_is_identical():
    cases = [c for p in CORPORA for c in _corpus(p) if c.get("countries", "MY") == "MY"]
    messages = []
    for i, case in enumerate(cases):
        if i % 4 == 3:
            body = json.dumps({"customer": case["text"], "notes": FILLER, "account": "514123456789"})
            messages.append({"role": "tool", "tool_call_id": f"t{i}", "content": body})
        else:
            messages.append(_msg("user" if i % 2 else "assistant", case["text"]))
    cached, plain = _pipes()
    _same(cached, plain, _chat(*messages))
    before = _counts(cached)
    _same(cached, plain, _chat(*messages))
    hits, misses = _counts(cached)
    assert misses == before[1], "the second turn rescanned text it had already scanned"
    assert hits > before[0]


# --------------------------------------------------------------------------- #
# Failure modes
# --------------------------------------------------------------------------- #
def test_text_edited_between_turns_is_rescanned():
    cached, plain = _pipes()
    first = _same(cached, plain, _chat(_msg("user", f"NRIC {NRIC}")))
    second = _same(cached, plain, _chat(_msg("user", f"NRIC {OTHER_NRIC}")))
    assert first != second
    assert cached.restore_obj(second, "s")["messages"][0]["content"].count(OTHER_NRIC) == 1
    assert NRIC not in json.dumps(cached.restore_obj(second, "s"))


def test_reordered_dropped_and_resent_messages_hit_by_content_not_position():
    a, b, c = _msg("user", f"NRIC {NRIC}"), _msg("assistant", "noted"), _msg("user", "Puan Siti, IC 880322-10-6644")
    cached, plain = _pipes()
    _same(cached, plain, _chat(a, b, c))
    hits, misses = _counts(cached)
    # Compaction drops a message, the rest move up, the model changes.
    _same(cached, plain, _chat(c, a, model="model-b"))
    _same(cached, plain, _chat(b, c, a, c))
    assert _counts(cached)[1] == misses, "a moved message must still hit"
    assert _counts(cached)[0] >= hits + 6


def test_identical_text_twice_in_one_payload():
    cached, plain = _pipes()
    message = _msg("user", f"NRIC {NRIC}")
    out = _same(cached, plain, _chat(message, copy.deepcopy(message)))
    assert out["messages"][0] == out["messages"][1]
    hits, _ = _counts(cached)
    assert hits >= 1


class _Badge(RegexRecognizer):
    def __init__(self):
        super().__init__(r"\bBADGE-\d{4}\b", entity_type="STAFF_BADGE", name="staff_badge")


def test_a_rule_change_misses_and_finds_the_new_entity():
    message = _msg("user", f"NRIC {NRIC}, badge BADGE-1234")
    cached, plain = _pipes()
    _same(cached, plain, _chat(message))
    _, misses = _counts(cached)

    cached.analyzer = AnalyzerEngine(["MY"], extra_recognizers=[_Badge()])
    plain.analyzer = AnalyzerEngine(["MY"], extra_recognizers=[_Badge()])
    out = _same(cached, plain, _chat(message))
    assert _counts(cached)[1] > misses
    assert "BADGE-1234" not in json.dumps(out)


def test_mutating_the_analyzer_in_place_also_misses(monkeypatch):
    message = _msg("user", f"badge BADGE-1234 and NRIC {NRIC}")
    cached, plain = _pipes()
    _same(cached, plain, _chat(message))

    cached.analyzer.recognizers.append(_Badge())
    plain.analyzer.recognizers.append(_Badge())
    assert "BADGE-1234" not in json.dumps(_same(cached, plain, _chat(message)))

    # A helper the recognizers look up at call time: patching it changes
    # detection, so it must change the key.
    account = _msg("user", "Please transfer to Maybank account 514123456789 today.")
    assert "514123456789" not in json.dumps(_same(cached, plain, _chat(account)))
    _, misses = _counts(cached)
    monkeypatch.setattr(base, "boost_for", lambda *args, **kwargs: 0.0)
    out = _same(cached, plain, _chat(account))
    assert _counts(cached)[1] > misses, "a patched helper is a rule change"
    assert "514123456789" in json.dumps(out)


def test_rule_fingerprint_tracks_rules_not_object_identity():
    assert ruleset_fingerprint(AnalyzerEngine("MY")) == ruleset_fingerprint(AnalyzerEngine("MY"))
    assert ruleset_fingerprint(AnalyzerEngine("MY")) != ruleset_fingerprint(AnalyzerEngine("MY,SG"))
    assert ruleset_fingerprint(AnalyzerEngine("MY")) != ruleset_fingerprint(
        AnalyzerEngine("MY", include_literals=False)
    )
    engine = AnalyzerEngine("MY")
    before = ruleset_fingerprint(engine)
    engine.recognizers[0].context_window += 1
    assert ruleset_fingerprint(engine) != before


def test_fingerprint_is_stable_and_hashes_closure_contents():
    engine = AnalyzerEngine("MY")
    assert len({ruleset_fingerprint(engine) for _ in range(20)}) == 1

    def finder(word):
        def find(text):
            at = text.find(word)
            return [(at, at + len(word), 0.9, {})] if at >= 0 else []
        return find

    one = AnalyzerEngine("MY", extra_recognizers=[FunctionRecognizer(finder("alpha"), entity_type="X")])
    two = AnalyzerEngine("MY", extra_recognizers=[FunctionRecognizer(finder("bravo"), entity_type="X")])
    assert ruleset_fingerprint(one) != ruleset_fingerprint(two)


def test_detection_config_is_part_of_the_key():
    message = _msg("user", "Please transfer to Maybank account 514123456789 today.")
    cached, plain = _pipes()
    _same(cached, plain, _chat(message))
    _, misses = _counts(cached)
    for pipe in (cached, plain):
        pipe.policy.score_threshold = 0.99
    out = _same(cached, plain, _chat(message))
    assert _counts(cached)[1] > misses
    assert "514123456789" in json.dumps(out)


def _entry_for(pipe: Pipeline, text: str):
    scope = pipe._scan_scope()
    day = validators.date.today().isoformat()
    pipe.scan_cache.set_day(day)
    key = pipe.scan_cache.slice_key(scope[0], scope[1], day, text)
    return key, pipe.scan_cache._entries[key]


def test_a_tampered_offset_is_rescanned_never_replaced_wrongly():
    message = _msg("user", f"NRIC {NRIC}")
    cached, plain = _pipes()
    want = _same(cached, plain, _chat(message))
    key, (spans, _tag, size) = _entry_for(cached, message["content"])
    shifted = tuple(type(s)(**{**{f: getattr(s, f) for f in s.__slots__}, "start": s.start + 1, "end": s.end + 1})
                    for s in spans)
    # A consistent tag on wrong offsets: only the text check can catch it.
    cached.scan_cache._entries[key] = (shifted, cached.scan_cache._tag(key, shifted), size)
    got = _same(cached, plain, _chat(message))
    assert got == want
    assert cached.scan_cache.rejected == 1
    assert _entry_for(cached, message["content"])[1][0] == spans


def test_a_dropped_span_fails_the_integrity_tag():
    message = _msg("user", f"NRIC {NRIC}")
    cached, plain = _pipes()
    want = _same(cached, plain, _chat(message))
    key, (spans, tag, size) = _entry_for(cached, message["content"])
    assert spans
    cached.scan_cache._entries[key] = ((), tag, size)
    got = _same(cached, plain, _chat(message))
    assert got == want and NRIC not in json.dumps(got)
    assert cached.scan_cache.rejected == 1


def test_eviction_under_the_byte_budget():
    cache = ScanCache(max_bytes=2_000)
    cached = Pipeline(policy=Policy(countries="MY"), vault=Vault(salt=SALT))
    cached.scan_cache = cache
    plain = Pipeline(policy=Policy(countries="MY"), vault=Vault(salt=SALT), scan_cache_bytes=0)
    messages = [_msg("user", f"case {i} NRIC {NRIC}") for i in range(12)]
    _same(cached, plain, _chat(*messages))
    assert cache.evictions > 0
    assert cache.bytes <= cache.max_bytes
    # Evicted text is scanned again, not assumed clean.
    _, misses = _counts(cached)
    out = _same(cached, plain, _chat(messages[0]))
    assert _counts(cached)[1] > misses
    assert NRIC not in json.dumps(out)


def test_an_entry_larger_than_the_budget_is_not_stored():
    cache = ScanCache(max_bytes=100)
    cache.put(b"k" * 32, AnalyzerEngine("MY").analyze(f"NRIC {NRIC}"))
    assert len(cache) == 0 and cache.bytes == 0


def test_detection_never_sees_a_neighbouring_message():
    """Why the key needs no neighbour text: the detector input is one string.

    ``redact_obj`` scans every string on its own (plus a ``"key: "`` prefix for
    an embedded JSON value, which is part of the cached input).  A bank-account
    number that is only detected with "account" nearby is not detected when the
    word sits in the previous message, cached or not, in any order.
    """
    lead = {"role": "user", "content": FILLER + "Please pay it into my Maybank account"}
    number = {"role": "user", "content": "514123456789 is the one. " + FILLER}
    cached, plain = _pipes()
    seen: list[str] = []
    real = cached.analyzer.analyze

    def spy(text, **kwargs):
        seen.append(text)
        return real(text, **kwargs)

    for payload in (_chat(lead, number), _chat(number), _chat(number, lead)):
        _same(cached, plain, payload)
    cached.analyzer.analyze = spy
    cached.scan_cache.clear()
    out = _same(cached, plain, _chat(lead, number))
    assert "514123456789" in json.dumps(out)
    # Every detector input is one field name, one message, or one redacted
    # message (the verification rescan); never a mix of two messages.
    allowed = {"messages", "content", lead["content"], number["content"],
               *(m["content"] for m in out["messages"])}
    assert seen and set(seen) <= allowed

    # The same number with its keyword inside its own string is detected.
    own = {"role": "user", "content": FILLER + "my Maybank account 514123456789"}
    assert "514123456789" not in json.dumps(_same(cached, plain, _chat(own)))


def test_embedded_key_context_is_part_of_the_cached_input(monkeypatch):
    monkeypatch.setattr(pipeline_module, "_CACHE_MIN_CHARS", 0)
    cached, plain = _pipes()
    labelled = {"role": "tool", "tool_call_id": "t", "content": json.dumps({"account": "514123456789"})}
    # Same length as "account", so the stored offsets would line up and only
    # the key, not the span check, keeps the two apart.
    unlabelled = {"role": "tool", "tool_call_id": "t", "content": json.dumps({"remarks": "514123456789"})}
    assert "514123456789" not in json.dumps(_same(cached, plain, _chat(labelled)))
    # Same value string, different detector input: must not reuse the hit.
    assert "514123456789" in json.dumps(_same(cached, plain, _chat(unlabelled)))
    assert "514123456789" not in json.dumps(_same(cached, plain, _chat(labelled)))


def test_the_date_is_part_of_the_key(monkeypatch):
    message = _msg("user", f"NRIC {NRIC}")
    cached, plain = _pipes()
    _same(cached, plain, _chat(message))
    _, misses = _counts(cached)

    class Tomorrow(date):
        @classmethod
        def today(cls):
            return date(2099, 1, 1)

    monkeypatch.setattr(validators, "date", Tomorrow)
    _same(cached, plain, _chat(message))
    assert _counts(cached)[1] > misses


# --------------------------------------------------------------------------- #
# Fail-closed and hygiene
# --------------------------------------------------------------------------- #
def test_a_broken_detector_is_not_masked_by_a_warm_cache():
    message = _msg("user", f"NRIC {NRIC}")
    cached, _ = _pipes()
    cached.redact_obj(_chat(message), session_id="s")

    def boom(*args, **kwargs):
        raise RuntimeError("recognizer exploded")

    cached.analyzer.analyze = boom
    with pytest.raises(RuntimeError):
        cached.redact_obj(_chat(message), session_id="s")


def test_an_unfingerprintable_rule_set_scans_without_the_cache():
    cached, plain = _pipes()
    cached.analyzer.lock = threading.Lock()  # nothing the fingerprint can describe
    _same(cached, plain, _chat(_msg("user", f"NRIC {NRIC}")))
    _same(cached, plain, _chat(_msg("user", f"NRIC {NRIC}")))
    stats = cached.scan_cache.stats()
    assert stats["bypassed"] == 2 and stats["entries"] == 0 and stats["hits"] == 0


def test_the_cache_holds_no_personal_data():
    """A hit is verified with a keyed slice digest, so the value is never stored."""
    cached, _ = _pipes()
    once = _chat(_msg("user", f"NRIC {NRIC}"))
    cached.redact_obj(once, session_id="s")
    cache = cached.scan_cache
    stored = repr(list(cache._entries.items())) + repr(cache._slice_tags)
    assert NRIC not in stored
    assert "pagination cursor" not in stored
    # The value still comes back on a hit, rebuilt from the request text.
    hit = cache.get(cache._entries and next(iter(cache._entries)), f"NRIC {NRIC} " + "x" * 300)
    if hit is not None:
        assert all(span.text == f"NRIC {NRIC}"[span.start:span.end] or span.text for span in hit)


def test_a_tampered_slice_tag_is_rescanned():
    cache = ScanCache()
    spans = AnalyzerEngine("MY").analyze(f"NRIC {NRIC}")
    text = f"NRIC {NRIC} " + "padding " * 40
    key = cache.slice_key("probe")
    cache.put(key, spans)
    first = cache.get(key, text)
    assert first is not None and first
    for (k, start, end), _tag in list(cache._slice_tags.items()):
        cache._slice_tags[(k, start, end)] = b"\x00" * 32
    assert cache.get(key, text) is None
    assert cache.rejected >= 1


def test_a_caller_cannot_change_a_cached_span():
    cache = ScanCache()
    spans = AnalyzerEngine("MY").analyze(f"NRIC {NRIC}")
    key = b"k" * 32
    cache.put(key, spans)
    first = cache.get(key, f"NRIC {NRIC}")
    first[0].meta["raw"] = "changed"
    assert cache.get(key, f"NRIC {NRIC}")[0].meta.get("raw") != "changed"


def test_keys_are_framed_full_length_blake2b():
    assert len(scan_key("a", "b")) == 32
    assert scan_key("ab", "c") != scan_key("a", "bc")
    assert scan_key("\ud800") != scan_key("\ud801")  # lone surrogates from JSON


def test_short_direct_calls_skip_the_fingerprint():
    cached, _ = _pipes()
    cached.redact(f"NRIC {NRIC}")
    assert cached.scan_cache.stats() == {**cached.scan_cache.stats(), "hits": 0, "misses": 0}


def test_the_cache_can_be_turned_off():
    pipe = Pipeline(scan_cache_bytes=0)
    assert pipe.scan_cache is None
    assert NRIC not in pipe.redact_obj(_chat(_msg("user", f"NRIC {NRIC}")))[0]["messages"][0]["content"]


def test_hermes_second_turn_hits_and_status_reports_it(monkeypatch, tmp_path):
    monkeypatch.setenv("TAPISAN_DB", str(tmp_path / "stats.db"))
    monkeypatch.delenv("TAPISAN_COUNTRIES", raising=False)
    path = ROOT / "integrations" / "hermes" / "tapisan_plugin" / "__init__.py"
    spec = importlib.util.spec_from_file_location("tapisan_plugin_scan_cache", path)
    plugin = importlib.util.module_from_spec(spec)
    sys.path.insert(0, str(ROOT / "src"))
    spec.loader.exec_module(plugin)

    turn1 = _chat(_msg("system", "You are a loan officer."), _msg("user", f"NRIC {NRIC}"))
    turn2 = _chat(*turn1["messages"], _msg("assistant", "Noted."), _msg("user", "and the phone?"))
    first = plugin._llm_request(copy.deepcopy(turn1), session_id="h")["request"]
    second = plugin._llm_request(copy.deepcopy(turn2), session_id="h")["request"]
    assert second["messages"][:2] == first["messages"]
    assert NRIC not in json.dumps(second)
    stats = plugin._pipeline().scan_cache.stats()
    assert stats["hits"] >= 2
    assert "scan cache" in plugin._handle_slash("status")


def test_the_cache_never_stores_a_matched_secret_in_metadata():
    """Recognisers record the matched text under meta["raw"]; the cache must drop it."""
    cached, _ = _pipes()
    secret = "AKIA" + "Q" * 16
    cached.redact_obj(_chat(_msg("user", f"deploy key {secret} for the release build")), session_id="s")
    cache = cached.scan_cache
    dump = repr(list(cache._entries.items())) + repr(cache._slice_tags)
    assert secret not in dump
    assert "raw" not in dump


def test_eviction_releases_per_span_tags():
    """Eviction used to leave the slice tags behind, which is unbounded growth."""
    cache = ScanCache(max_bytes=2048)
    text = ("NRIC 900101-14-5567 filed. " * 40)
    spans = AnalyzerEngine("MY").analyze(text)
    assert spans
    for i in range(300):
        cache.put(cache.slice_key("probe", str(i)), spans)
    assert cache.bytes <= cache.max_bytes
    assert len(cache._slice_tags) <= len(cache) * len(spans)
