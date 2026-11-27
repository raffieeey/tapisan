"""Anonymizer operators, consistency and restoration."""

from __future__ import annotations

import pytest

from tapisan.analyzer import AnalyzerEngine
from tapisan.anonymizer import AnonymizerEngine, Vault, decrypt_text
from tapisan.policy import OperatorConfig, Policy

TEXT = "NRIC 900101-14-5567 and again 900101-14-5567."


@pytest.fixture()
def pipeline_parts():
    engine = AnalyzerEngine(["MY"], score_threshold=0.5)
    return engine, AnonymizerEngine(), Vault(), Policy(countries=["MY"])


def test_tokenize_is_consistent_within_a_session(pipeline_parts):
    analyzer, anonymizer, vault, policy = pipeline_parts
    spans = analyzer.analyze(TEXT)
    result = anonymizer.anonymize(TEXT, spans, policy=policy, vault=vault, session_id="s1")
    tokens = [i.replacement for i in result.items]
    assert len(tokens) == 2 and tokens[0] == tokens[1]
    assert result.restore() == TEXT


def test_vault_is_session_scoped(pipeline_parts):
    analyzer, anonymizer, vault, policy = pipeline_parts
    spans = analyzer.analyze(TEXT)
    a = anonymizer.anonymize(TEXT, spans, policy=policy, vault=vault, session_id="a")
    b = anonymizer.anonymize(TEXT, spans, policy=policy, vault=vault, session_id="b")
    assert b.restore() != a.text  # session b cannot restore session a's token


def test_mask_operator(pipeline_parts):
    analyzer, anonymizer, vault, policy = pipeline_parts
    policy = Policy(
        countries=["MY"],
        operators={"MY_NRIC": OperatorConfig("mask", {"masking_char": "*", "chars_to_mask": 14})},
    )
    spans = analyzer.analyze(TEXT)
    result = anonymizer.anonymize(TEXT, spans, policy=policy, vault=vault)
    assert "900101-14-5567" not in result.text
    assert "**************" in result.text


def test_redact_operator(pipeline_parts):
    analyzer, anonymizer, vault, policy = pipeline_parts
    policy = Policy(countries=["MY"], operators={"MY_NRIC": OperatorConfig("redact")})
    result = anonymizer.anonymize(TEXT, analyzer.analyze(TEXT), policy=policy, vault=vault)
    assert "900101-14-5567" not in result.text
    assert "NRIC  and again ." == result.text


def test_hash_operator_is_deterministic(pipeline_parts):
    analyzer, anonymizer, vault, policy = pipeline_parts
    policy = Policy(countries=["MY"], operators={"MY_NRIC": OperatorConfig("hash", {"salt": "x"})})
    a = anonymizer.anonymize(TEXT, analyzer.analyze(TEXT), policy=policy, vault=vault)
    b = anonymizer.anonymize(TEXT, analyzer.analyze(TEXT), policy=policy, vault=vault)
    assert a.items[0].replacement == b.items[0].replacement
    assert len(a.items[0].replacement) == 64


def test_encrypt_decrypt_round_trip(pipeline_parts):
    pytest.importorskip("cryptography")
    analyzer, anonymizer, vault, policy = pipeline_parts
    key = "correct horse battery staple"
    policy = Policy(
        countries=["MY"], operators={"MY_NRIC": OperatorConfig("encrypt", {"key": key})}
    )
    result = anonymizer.anonymize(TEXT, analyzer.analyze(TEXT), policy=policy, vault=vault)
    assert result.text.startswith("NRIC enc:v1:")
    assert decrypt_text(result.text, {"key": key}) == TEXT


def test_counts_and_ratios(pipeline_parts):
    analyzer, anonymizer, vault, policy = pipeline_parts
    result = anonymizer.anonymize(TEXT, analyzer.analyze(TEXT), policy=policy, vault=vault)
    assert result.stats.spans == 2
    assert result.stats.chars_masked == 28
    assert result.stats.by_entity["MY_NRIC"] == 2
    assert result.stats.by_country["MY"] == 2


def test_denied_entity_is_left_alone(pipeline_parts):
    analyzer, anonymizer, vault, _ = pipeline_parts
    policy = Policy(countries=["MY"], deny_entities={"MY_NRIC"})
    result = anonymizer.anonymize(TEXT, analyzer.analyze(TEXT), policy=policy, vault=vault)
    assert result.text == TEXT
    assert result.items == []
