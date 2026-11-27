"""Measure the detection cache on a Hermes-sized conversation.

Builds a deterministic chat payload of at least ``--chars`` characters (default
2,000,000) from the labelled corpora plus filler prose, then times:

* cold: ``redact_obj`` on a fresh pipeline (every string is scanned);
* warm: the next turn, i.e. the same conversation plus one new exchange, on the
  same pipeline (only the new strings should be scanned).

It checks that the warm output agrees with the cold output for every message
the two turns share, and with ``--check`` also compares the whole warm payload
with a pipeline that has the cache turned off.

    python scripts/bench_scan_cache.py
    python scripts/bench_scan_cache.py --chars 3000000 --check
"""

from __future__ import annotations

import argparse
import json
import random
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from tapisan import Pipeline, Policy  # noqa: E402
from tapisan.anonymizer import Vault  # noqa: E402

CORPORA = (
    ROOT / "tests" / "corpus" / "seed.jsonl",
    ROOT / "tests" / "corpus" / "holdout.jsonl",
    ROOT / "tests" / "corpus" / "names" / "names.jsonl",
)
FILLER = (
    "The integration test passed after the retry logic was moved into the client. "
    "We still need to confirm the pagination cursor survives a timeout, and the "
    "migration should run before the worker restarts. "
)


def corpus_texts() -> list[str]:
    texts: list[str] = []
    for path in CORPORA:
        for line in path.read_text(encoding="utf-8").splitlines():
            if line.strip():
                texts.append(json.loads(line)["text"])
    return texts


def message(rng: random.Random, texts: list[str], index: int) -> dict:
    parts = [FILLER * rng.randint(4, 30)]
    parts.extend(rng.choice(texts) for _ in range(rng.randint(1, 4)))
    body = " ".join(parts)
    if index % 5 == 4:
        # A tool result carrying JSON, as Hermes assembles it.
        record = {"customer": rng.choice(texts), "notes": body, "row": index}
        return {"role": "tool", "tool_call_id": f"call_{index}", "content": json.dumps(record)}
    return {"role": "user" if index % 2 == 0 else "assistant", "content": body}


def build_payload(chars: int, seed: int = 7) -> dict:
    rng = random.Random(seed)
    texts = corpus_texts()
    messages = [{"role": "system", "content": "You are a careful loan officer. " + FILLER * 20}]
    total = len(messages[0]["content"])
    while total < chars:
        item = message(rng, texts, len(messages))
        messages.append(item)
        total += len(item["content"])
    return {"model": "bench-model", "messages": messages}


def payload_chars(payload: dict) -> int:
    return sum(len(m["content"]) for m in payload["messages"])


def pipeline(salt: bytes, *, cache: bool) -> Pipeline:
    kwargs = {} if cache else {"scan_cache_bytes": 0}
    return Pipeline(policy=Policy(countries="MY", pdpa_sensitive=True), vault=Vault(salt=salt), **kwargs)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--chars", type=int, default=2_000_000)
    parser.add_argument("--check", action="store_true", help="also compare with an uncached pipeline")
    parser.add_argument("--min-speedup", type=float, default=10.0)
    args = parser.parse_args(argv)

    turn1 = build_payload(args.chars)
    rng = random.Random(99)
    texts = corpus_texts()
    turn2 = {**turn1, "messages": [*turn1["messages"], message(rng, texts, 0), message(rng, texts, 1)]}
    salt = b"bench-salt".ljust(32, b"\0")
    session = "bench"

    pipe = pipeline(salt, cache=True)
    started = time.perf_counter()
    cold_out, cold_stats = pipe.redact_obj(turn1, session_id=session)
    cold = time.perf_counter() - started
    after_cold = pipe.scan_cache.stats()

    started = time.perf_counter()
    warm_out, warm_stats = pipe.redact_obj(turn2, session_id=session)
    warm = time.perf_counter() - started
    after_warm = pipe.scan_cache.stats()

    hits = after_warm["hits"] - after_cold["hits"]
    misses = after_warm["misses"] - after_cold["misses"]
    shared = len(turn1["messages"])
    agree = warm_out["messages"][:shared] == cold_out["messages"]

    print(f"payload        {payload_chars(turn1):,} chars, {len(turn1['messages'])} messages")
    print(f"warm payload   {payload_chars(turn2):,} chars, {len(turn2['messages'])} messages")
    print(f"spans          cold {cold_stats.spans:,}, warm {warm_stats.spans:,}")
    print(f"cold scan      {cold:.2f} s")
    print(f"warm scan      {warm:.3f} s")
    print(f"warm lookups   {hits} hits, {misses} misses, hit rate {hits / max(1, hits + misses):.1%}")
    print(f"speedup        {cold / warm:.1f}x")
    print(f"cache          {after_warm['entries']} entries, {after_warm['bytes']:,} bytes, "
          f"{after_warm['evictions']} evictions, {after_warm['rejected']} rejected")
    print(f"shared output  {'identical' if agree else 'DIFFERENT'}")

    ok = agree and cold / warm >= args.min_speedup
    if args.check:
        reference = pipeline(salt, cache=False)
        reference.redact_obj(turn1, session_id=session)
        started = time.perf_counter()
        ref_out, _ = reference.redact_obj(turn2, session_id=session)
        uncached = time.perf_counter() - started
        same = ref_out == warm_out
        restored = pipe.restore_obj(warm_out, session)
        restored_same = reference.restore_obj(ref_out, session) == restored
        print(f"uncached warm  {uncached:.2f} s, output {'identical' if same else 'DIFFERENT'}, "
              f"restore {'identical' if restored_same else 'DIFFERENT'}")
        # Round-trip fidelity is a property of the vault, not of the cache; it
        # is reported, not required.
        print(f"round trip     {'matches the original' if restored == turn2 else 'differs from the original'}")
        ok = ok and same and restored_same
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
