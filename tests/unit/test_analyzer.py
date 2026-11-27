"""Analyzer behaviour: detection, context scoring and false positives."""

from __future__ import annotations

import pytest

from tapisan.analyzer import AnalyzerEngine


@pytest.fixture(scope="module")
def my():
    return AnalyzerEngine(["MY"], score_threshold=0.5)


@pytest.fixture(scope="module")
def all_countries():
    return AnalyzerEngine(["all"], score_threshold=0.5)


def types(spans):
    return {s.entity_type for s in spans}


def test_malaysian_pii_is_detected(my):
    text = (
        "Encik Ahmad bin Ali, NRIC 900101-14-5567, phone +60 12-345 6789, "
        "email ahmad.ali@example.com, Maybank 514123456789, KWSP 12345678, "
        "LHDN IG 1234567890."
    )
    found = types(my.analyze(text))
    assert {"PERSON", "MY_NRIC", "MY_PHONE", "EMAIL_ADDRESS", "MY_BANK_ACCOUNT", "MY_EPF", "MY_TIN"} <= found


def test_bank_account_needs_context(my):
    assert "MY_BANK_ACCOUNT" not in types(my.analyze("Reference 514123456789 was generated."))
    assert "MY_BANK_ACCOUNT" in types(my.analyze("Please transfer to Maybank account 514123456789."))


def test_pdpa_sensitive_attributes(my):
    text = "The applicant is Muslim, has diabetes, and was charged in court last year."
    found = types(my.analyze(text))
    assert "MY_RELIGION" in found
    assert "MY_HEALTH_INFO" in found
    assert "MY_CRIMINAL_OFFENCE" in found


def test_placeholders_are_ignored(my):
    assert my.analyze("dummy NRIC 900101-14-5567") == []


def test_clean_text_has_no_findings(my):
    text = (
        "The deployment finished in 2024 with 3 replicas. Revenue rose 12 percent "
        "to RM 1,200,000 while latency fell to 180 ms on port 8080."
    )
    assert my.analyze(text) == []


def test_singapore_pack(all_countries):
    found = types(all_countries.analyze("Applicant S1234567D, mobile +65 9123 4567."))
    assert "SG_NRIC_FIN" in found


def test_indonesia_pack(all_countries):
    found = types(all_countries.analyze("NIK 3175012508900001, phone 081234567890."))
    assert "ID_NIK" in found


def test_thailand_pack(all_countries):
    found = types(all_countries.analyze("เลขบัตรประชาชน 1234567890121"))
    assert "TH_NATIONAL_ID" in found


def test_india_pack(all_countries):
    found = types(all_countries.analyze("Aadhaar 2345 6789 0124, PAN ABCPE1234F."))
    assert {"IN_AADHAAR", "IN_PAN"} <= found


def test_us_pack(all_countries):
    found = types(all_countries.analyze("SSN 123-45-6789, routing 021000021."))
    assert {"US_SSN", "US_ROUTING"} <= found


def test_uk_pack(all_countries):
    found = types(all_countries.analyze("NINO AB123456C, NHS 943 476 5919."))
    assert {"UK_NINO", "UK_NHS_NUMBER"} <= found


def test_australia_pack(all_countries):
    found = types(all_countries.analyze("TFN 123 456 782, ABN 51 824 753 556."))
    assert {"AU_TFN", "AU_ABN"} <= found


def test_credentials_are_detected(my):
    text = (
        "OPENAI_API_KEY=sk-proj-abcdefghijklmnopqrstuvwxyz1234567890 "
        "AWS AKIAIOSFODNN7EXAMPLE ghp_abcdefghijklmnopqrstuvwxyz0123456789 "
        "Bearer eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiIxMjM0NTY3ODkwIn0.dozjgNryP4J3jVmNHl0w5N_XgL0n3I9PlFUP0THsR8U"
    )
    found = types(my.analyze(text))
    assert {"OPENAI_KEY", "AWS_ACCESS_KEY", "GITHUB_TOKEN", "JWT"} <= found


def test_overlap_resolution_prefers_stronger_entity(my):
    # A bare 12-digit NRIC-shaped string with NRIC context must be NRIC, not a
    # phone number that happens to cover the same characters.
    spans = my.analyze("My NRIC is 900101-14-5567.")
    assert len(spans) == 1
    assert spans[0].entity_type == "MY_NRIC"
