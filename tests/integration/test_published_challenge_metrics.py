"""Keep the frozen Malaysia challenge metrics reproducible and source-pinned."""
from __future__ import annotations

import hashlib
import json
import shutil
import sys
from pathlib import Path

import pytest

# CI runs bare `pytest`, which does not put the repository root on sys.path
# (`python -m pytest` does), so `bench` must be made importable explicitly.
REPO_ROOT = Path(__file__).resolve().parents[2]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from bench.record_challenge import ROOT, detection_source_hashes, detection_sources, measure_challenge  # noqa: E402  # sys.path above enables bare pytest imports.

CORPUS_PATH = ROOT / "tests/corpus/malaysia_challenge/challenge.jsonl"
CHECKSUMS_PATH = CORPUS_PATH.with_name("SHA256SUMS")
RECORD_PATH = ROOT / "bench/results/challenge-current.json"


@pytest.fixture(scope="module")
def challenge():
    return measure_challenge(ROOT)


@pytest.fixture(scope="module")
def record():
    return json.loads(RECORD_PATH.read_text(encoding="utf-8"))


def _format_metrics(metrics: dict) -> str:
    return (
        f"TP/FP/FN={metrics['tp']}/{metrics['fp']}/{metrics['fn']}; "
        f"P/R/F1={metrics['precision']:.12f}/{metrics['recall']:.12f}/{metrics['f1']:.12f}"
    )


def _assert_metric_matches(label: str, recorded: dict, recomputed: dict) -> None:
    for field in ("tp", "fp", "fn"):
        if recorded[field] != recomputed[field]:
            raise AssertionError(
                f"{label} {field} mismatch:\n"
                f"  recorded:   {_format_metrics(recorded)}\n"
                f"  recomputed: {_format_metrics(recomputed)}"
            )
    for field in ("precision", "recall", "f1"):
        if abs(recorded[field] - recomputed[field]) > 1e-9:
            raise AssertionError(
                f"{label} {field} mismatch (tolerance 1e-9):\n"
                f"  recorded:   {_format_metrics(recorded)}\n"
                f"  recomputed: {_format_metrics(recomputed)}"
            )


def test_challenge_corpus_integrity(challenge):
    checksums = {}
    for line in CHECKSUMS_PATH.read_text(encoding="utf-8").splitlines():
        digest, name = line.split(maxsplit=1)
        checksums[name.lstrip("*")] = digest
    expected_sha = checksums.get(CORPUS_PATH.name)
    actual_sha = hashlib.sha256(CORPUS_PATH.read_bytes()).hexdigest()
    assert expected_sha is not None, f"{CHECKSUMS_PATH} has no entry for {CORPUS_PATH.name}"
    assert actual_sha == expected_sha, (
        f"challenge corpus SHA-256 mismatch: expected {expected_sha}, actual {actual_sha}"
    )
    assert actual_sha == challenge["corpus_sha256"]
    assert challenge["documents"] == 227
    assert challenge["gold_spans"] == 172


def test_recorded_metrics_match_recomputed_metrics(challenge, record):
    assert record["corpus"]["sha256"] == challenge["corpus_sha256"]
    assert record["corpus"]["documents"] == challenge["documents"]
    assert record["corpus"]["gold_spans"] == challenge["gold_spans"]
    assert set(record["by_group"]) == set(challenge["by_group"])

    _assert_metric_matches("overall", record["overall"], challenge["overall"])
    for group, recomputed in challenge["by_group"].items():
        recorded = record["by_group"][group]
        for field in ("documents", "gold_spans"):
            assert recorded[field] == recomputed[field], (
                f"{group} {field}: recorded={recorded[field]}, recomputed={recomputed[field]}"
            )
        _assert_metric_matches(group, recorded, recomputed)


def _assert_detection_sources_current(record: dict, root: Path) -> None:
    recorded = record["detection_source_sha256"]
    current = detection_source_hashes(root)
    if recorded == current:
        return
    added = sorted(set(current) - set(recorded))
    removed = sorted(set(recorded) - set(current))
    changed = sorted(path for path in set(recorded) & set(current) if recorded[path] != current[path])
    raise AssertionError(
        "detection source files no longer match the recorded challenge snapshot; "
        "re-run `python bench/record_challenge.py`\n"
        f"  changed: {changed}\n  added: {added}\n  removed: {removed}"
    )


def test_recorded_detection_source_hashes_match_the_working_tree(record):
    _assert_detection_sources_current(record, ROOT)


@pytest.fixture
def tree_copy(tmp_path):
    shutil.copytree(
        ROOT / "src" / "tapisan", tmp_path / "src" / "tapisan", ignore=shutil.ignore_patterns("__pycache__")
    )
    return tmp_path


def test_editing_files_outside_the_detection_graph_keeps_the_snapshot_valid(tree_copy):
    # Compare against the live tree, not the checked-in record, so a stale record
    # fails only the test above and these two isolate the hashing mechanism.
    record = {"detection_source_sha256": detection_source_hashes(ROOT)}
    recorded = set(record["detection_source_sha256"])
    for name in ("cli.py", "restore.py", "pipeline.py", "__init__.py"):
        path = tree_copy / "src" / "tapisan" / name
        assert path.relative_to(tree_copy).as_posix() not in recorded
        path.write_text(path.read_text(encoding="utf-8") + "\n# comment-only edit\n", encoding="utf-8")
    _assert_detection_sources_current(record, tree_copy)


def test_editing_a_detection_file_invalidates_the_snapshot(tree_copy):
    record = {"detection_source_sha256": detection_source_hashes(ROOT)}
    path = tree_copy / "src" / "tapisan" / "analyzer" / "recognizers" / "malaysia.py"
    path.write_text(path.read_text(encoding="utf-8") + "\n# comment-only edit\n", encoding="utf-8")
    with pytest.raises(AssertionError, match=r"re-run `python bench/record_challenge\.py`") as excinfo:
        _assert_detection_sources_current(record, tree_copy)
    assert "src/tapisan/analyzer/recognizers/malaysia.py" in str(excinfo.value)


def test_hashed_files_cover_every_source_file_the_measurement_runs(challenge):
    # `challenge` has already imported tapisan, so only measurement-time calls are traced.
    package = str(ROOT / "src" / "tapisan")
    executed = set()

    def profiler(frame, event, arg):
        if event == "call" and frame.f_code.co_filename.startswith(package):
            executed.add(Path(frame.f_code.co_filename).relative_to(ROOT).as_posix())

    sys.setprofile(profiler)
    try:
        measure_challenge(ROOT)
    finally:
        sys.setprofile(None)
    assert executed, "profiler saw no tapisan frames; the coverage check is not exercising anything"
    assert executed <= set(detection_sources(ROOT)), (
        f"measurement executed files that are not hashed: {sorted(executed - set(detection_sources(ROOT)))}"
    )


def test_invalid_nrics_and_explicit_invalid_groups_remain_clean(challenge):
    assert challenge["invalid_nric_emissions"] == [], (
        f"invalid NRICs emitted as MY_NRIC: {challenge['invalid_nric_emissions']!r}"
    )
    for group in ("nric-invalid", "phone-invalid", "ssm-invalid"):
        assert challenge["by_group"][group]["fp"] == 0, (
            f"{group} false positives: recomputed={challenge['by_group'][group]['fp']}"
        )


def test_hard_negative_false_positives_match_the_recorded_gap(challenge, record):
    # The hard-negative group is a known detector gap, not a passing property.
    recorded_fp = record["by_group"]["hard-negative"]["fp"]
    recomputed_fp = challenge["by_group"]["hard-negative"]["fp"]
    assert recomputed_fp == recorded_fp, (
        f"hard-negative false positives: recorded={recorded_fp}, recomputed={recomputed_fp}"
    )


def test_matched_spans_retain_the_exact_gold_text(challenge):
    for match in challenge["matched_spans"]:
        assert match["emitted_text"] == match["gold_text"], (
            f"{match['id']} {match['entity_type']} {match['start']}:{match['end']}: "
            f"emitted={match['emitted_text']!r}, gold={match['gold_text']!r}"
        )
