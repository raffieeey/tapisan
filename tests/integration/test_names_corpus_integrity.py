"""Keep the synthetic names corpus frozen and internally consistent."""
from __future__ import annotations

import hashlib
import json
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
CORPUS = ROOT / "tests/corpus/names/names.jsonl"
CHECKSUMS = CORPUS.with_name("SHA256SUMS")

POSITIVE_GROUPS = {
    "malay-patronymic", "malay-prefix", "honorific", "chinese", "indian",
    "east-malaysian", "greeting", "lowercase", "english", "malay", "manglish",
}
NEGATIVE_GROUPS = {"negative-place", "negative-org", "negative-word", "negative-code"}


@pytest.fixture(scope="module")
def cases() -> list[dict]:
    return [json.loads(line) for line in CORPUS.read_text(encoding="utf-8").splitlines() if line.strip()]


def test_checksums_match_the_frozen_files():
    recorded = {}
    for line in CHECKSUMS.read_text(encoding="utf-8").splitlines():
        digest, name = line.split(maxsplit=1)
        recorded[name.lstrip("*")] = digest
    assert "names.jsonl" in recorded, f"{CHECKSUMS} has no entry for names.jsonl"
    actual = hashlib.sha256(CORPUS.read_bytes()).hexdigest()
    assert actual == recorded["names.jsonl"], "names.jsonl changed; regenerate and update SHA256SUMS"


def test_every_case_has_the_expected_shape(cases):
    ids = set()
    for case in cases:
        assert set(case) == {"id", "group", "text", "spans"}, case["id"]
        assert case["id"] not in ids, f"duplicate id {case['id']}"
        ids.add(case["id"])
        assert case["group"] in POSITIVE_GROUPS | NEGATIVE_GROUPS, case["group"]
        assert case["text"], case["id"]
        previous_end = 0
        for span in case["spans"]:
            assert set(span) == {"entity_type", "start", "end"}, case["id"]
            assert 0 <= span["start"] < span["end"] <= len(case["text"]), case["id"]
            assert span["start"] >= previous_end, f"{case['id']} has overlapping spans"
            previous_end = span["end"]
            assert case["text"][span["start"]:span["end"]].strip(), f"{case['id']} has an empty span"


def test_negative_groups_carry_no_labels(cases):
    for case in cases:
        if case["group"] in NEGATIVE_GROUPS:
            assert case["spans"] == [], f"{case['id']} is a negative case with labels"


def test_positive_groups_all_carry_person_labels(cases):
    for case in cases:
        if case["group"] in POSITIVE_GROUPS:
            assert case["spans"], f"{case['id']} is a positive case with no labels"
            assert {span["entity_type"] for span in case["spans"]} == {"PERSON"}


def test_group_sizes_stay_representative(cases):
    counts: dict[str, int] = {}
    for case in cases:
        counts[case["group"]] = counts.get(case["group"], 0) + 1
    assert set(counts) == POSITIVE_GROUPS | NEGATIVE_GROUPS
    thin = {group: count for group, count in counts.items() if count < 20}
    assert not thin, f"groups below the 20-case floor: {thin}"
