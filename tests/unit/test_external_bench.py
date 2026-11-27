"""Contract tests for the external comparison scorer, not detector quality."""
import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from bench.compare_mypii import load_cases, score


def test_exact_scorer_requires_correct_type_and_complete_boundary():
    cases = [{"id": "x", "text": "0123456789", "spans": [("MY_PHONE", 0, 10)]}]
    assert score(cases, [{"id": "x", "spans": [("MY_PHONE", 0, 9)]}])["overall"] == {
        "tp": 0, "fp": 1, "fn": 1, "precision": 0, "recall": 0, "f1": 0,
    }
    assert score(cases, [{"id": "x", "spans": [("MY_NRIC", 0, 10)]}])["overall"]["tp"] == 0
    assert score(cases, [{"id": "x", "spans": [("MY_PHONE", 0, 10)]}])["overall"]["f1"] == 1


def test_missing_document_cannot_silently_become_empty_prediction():
    with pytest.raises(ValueError, match="IDs"):
        score([{"id": "x", "text": "clean", "spans": []}], [])


def test_duplicate_prediction_ids_rejected():
    with pytest.raises(ValueError, match="IDs"):
        score([{"id": "x", "text": "clean", "spans": []}], [{"id": "x", "spans": []}] * 2)


def test_loader_validates_frozen_hash_and_labels(tmp_path):
    path = tmp_path / "data.jsonl"
    path.write_text(json.dumps({"id": "x", "teks": "0123456789", "spans": [
        {"entiti": "MY_PHONE", "mula": 0, "tamat": 10}
    ]}) + "\n")
    with pytest.raises(ValueError, match="hash mismatch"):
        load_cases(path, "0" * 64)
    assert load_cases(path)[0]["spans"] == [("MY_PHONE", 0, 10)]
    bad = json.loads(path.read_text())
    bad["spans"][0]["tamat"] = 11
    path.write_text(json.dumps(bad))
    with pytest.raises(ValueError, match="invalid label"):
        load_cases(path)


def test_shared_scope_excludes_ssm_from_both_denominators():
    cases = [{"id": "x", "text": "x", "spans": [("MY_SSM", 0, 1)]}]
    predictions = [{"id": "x", "spans": []}]
    assert score(cases, predictions)["overall"]["fn"] == 1
    assert score(cases, predictions, {"MY_NRIC", "MY_PHONE"})["overall"]["fn"] == 0
