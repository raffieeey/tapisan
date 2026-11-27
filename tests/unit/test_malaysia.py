"""Independent examples for Malaysian identifier behaviour, not MyPII test rows."""

from __future__ import annotations

import pytest

from tapisan import Pipeline, Policy, validators
from tapisan.analyzer import AnalyzerEngine


@pytest.fixture(scope="module")
def engine():
    return AnalyzerEngine(["MY"])


@pytest.mark.parametrize("value", ["850715-66-3821", "000229-91-2741", "671203-98-8842", "730410-99-6631"])
def test_nric_foreign_birth_codes(value):
    assert validators.my_nric(value)


@pytest.mark.parametrize("value", ["850715-17-3821", "850715-69-3821", "850715-94-3821", "990229-14-3821"])
def test_nric_rejects_unassigned_codes_and_impossible_dates(value):
    assert not validators.my_nric(value)


@pytest.mark.parametrize("value", [
    "850715-66-3821", "850715 66 3821", "850715\n66\n3821",
    "85O715-66-3821", "850715–66–3821", "000229-14-3821",
])
def test_nric_variants_use_original_offsets(engine, value):
    text = f"No. MyKad: {value}; verified locally."
    spans = engine.analyze(text)
    assert [(s.entity_type, s.text, s.start, s.end) for s in spans] == [
        ("MY_NRIC", value, text.index(value), text.index(value) + len(value))
    ]


@pytest.mark.parametrize("value", [
    "03-2345 6789", "(082) 234567", "+60 88 234567", "089-234\n567",
    "04 234 5678", "011-2345 6789", "015-4234 5678", "+60 12-345 6789",
    "O12-345 6789", "012\n3456789",
])
def test_mobile_and_landline_formats(engine, value):
    text = f"Telefon: {value}; extension unavailable."
    found = engine.analyze(text)
    assert [(s.entity_type, s.text) for s in found] == [("MY_PHONE", value)]


def test_comma_separated_mobile_does_not_inherit_nric_role(engine):
    text = "Encik Ahmad, NRIC 900101-14-5567, +60 12-345 6789"
    found = engine.analyze(text)
    assert [(s.entity_type, s.text) for s in found] == [
        ("PERSON", "Ahmad"),
        ("MY_NRIC", "900101-14-5567"),
        ("MY_PHONE", "+60 12-345 6789"),
    ]


@pytest.mark.parametrize("value", ["011-2345678", "012-23456789", "03-2345678", "081-234567"])
def test_invalid_local_phone_lengths_and_areas(engine, value):
    assert not engine.analyze(f"Telefon: {value}")


@pytest.mark.parametrize("value", [
    "202301123456", "202404123456", "2023\n01123456", "2O2301123456",
    "1234567-A", "LLP0012345-LGN", "202601234567", "7654321-S", "7654321-I",
])
def test_ssm_registration_formats(engine, value):
    text = f"SSM registration: {value}; local entity."
    assert [(s.entity_type, s.text) for s in engine.analyze(text)] == [("MY_SSM", value)]


@pytest.mark.parametrize("value", ["209901123456", "202307123456", "201004123456"])
def test_invalid_ssm_year_type_or_pre_act_llp(engine, value):
    assert not [s for s in engine.analyze(f"SSM: {value}") if s.entity_type == "MY_SSM"]


@pytest.mark.parametrize("text", [
    "Invoice 202301123456, dated 23-04-2025. Telephone support is available.",
    "Tracking 850715663821. Phone the help desk if needed.",
    "Version 2023.01.123456; max count 0123456789.",
    "Contact us tomorrow. Customer reference: 850715-66-3821.",
])
def test_number_roles_do_not_bleed_from_nearby_phone_words(engine, text):
    assert not [s for s in engine.analyze(text) if s.entity_type in {"MY_NRIC", "MY_PHONE", "MY_SSM", "PHONE_NUMBER"}]


def test_table_context_stays_in_its_own_column(engine):
    text = "NRIC | Invoice | Phone\n850715663821 | 202301123456 | 0123456789"
    found = [(s.entity_type, s.text) for s in engine.analyze(text)]
    assert found == [("MY_NRIC", "850715663821"), ("MY_PHONE", "0123456789")]


def test_new_detectors_reach_redaction_and_roundtrip():
    pipe = Pipeline(policy=Policy(countries=["MY"]))
    text = "MyKad 85O715-66-3821; SSM 202301123456; telefon (082) 234567."
    redacted = pipe.redact(text)
    assert {x.entity_type for x in redacted.items} == {"MY_NRIC", "MY_PHONE", "MY_SSM"}
    for value in ("85O715-66-3821", "202301123456", "(082) 234567"):
        assert value not in redacted.text
    assert redacted.restore() == text


def test_typed_nric_wins_over_nearby_mobile_label(engine):
    text = "NRIC: 850715-14-3821\nMobile: 0123456789"
    assert [(s.entity_type, s.text) for s in engine.analyze(text)] == [
        ("MY_NRIC", "850715-14-3821"), ("MY_PHONE", "0123456789")
    ]


@pytest.mark.parametrize("value", ["+60l2-345 6789", "+6082-234B67", "012-34S6789"])
def test_ocr_in_telephone_prefix_and_subscriber(engine, value):
    assert [(s.entity_type, s.text) for s in engine.analyze(f"Tel: {value}")] == [("MY_PHONE", value)]


def test_previous_line_invoice_does_not_suppress_company_registration(engine):
    text = "Invoice dated yesterday\nExample Dagangan Sdn Bhd (202301123456)"
    assert ("MY_SSM", "202301123456") in [(s.entity_type, s.text) for s in engine.analyze(text)]


def test_company_name_elsewhere_does_not_turn_a_product_code_into_ssm(engine):
    text = "Example Dagangan Sdn Bhd\nProduct item (7654321-A)"
    assert "MY_SSM" not in {s.entity_type for s in engine.analyze(text)}


def test_customer_name_bracket_is_not_customer_reference(engine):
    text = "Pelanggan: Alias Tan (85O715663821)"
    assert ("MY_NRIC", "85O715663821") in [(s.entity_type, s.text) for s in engine.analyze(text)]


def test_acc_no_field_does_not_inherit_nric_context(engine):
    text = "NRIC: 850715143821\nAcc no: 860716143821"
    assert [(s.entity_type, s.text) for s in engine.analyze(text) if s.entity_type == "MY_NRIC"] == [
        ("MY_NRIC", "850715143821")
    ]


@pytest.mark.parametrize("countries,value", [
    (["MY"], "(212) 555-0123"),
    (["MY", "GB"], "020 7946 0958"),
])
def test_foreign_phones_remain_protected(countries, value):
    pipe = Pipeline(policy=Policy(countries=countries))
    text = f"Phone: {value}"
    redaction = pipe.redact(text)
    assert value not in redaction.text
    assert redaction.restore() == text


def test_explicit_country_scope_keeps_generic_uk_landline():
    engine = AnalyzerEngine(["MY", "GB"])
    assert engine.analyze("Phone: 020 7946 0958", country="GB")


def test_unlabelled_compact_nric_is_protected_by_default():
    pipe = Pipeline()
    result = pipe.redact("850715143821")
    assert "850715143821" not in result.text
    assert result.restore() == "850715143821"


def test_generic_phone_entity_filter_still_works():
    engine = AnalyzerEngine(["MY"])
    result = engine.analyze("Phone: 012-345 6789", entities={"PHONE_NUMBER"})
    assert [(s.entity_type, s.text) for s in result] == [("PHONE_NUMBER", "012-345 6789")]


def test_generic_phone_only_policy_protects_typed_landline():
    pipe = Pipeline(policy=Policy(allow_entities={"PHONE_NUMBER"}))
    result = pipe.redact("Phone: 03-2345 6789")
    assert "03-2345 6789" not in result.text
    assert result.restore() == "Phone: 03-2345 6789"


def test_generic_phone_operator_is_fallback_for_country_phone():
    from tapisan.policy import OperatorConfig
    policy = Policy(operators={"PHONE_NUMBER": OperatorConfig("replace", {"new_value": "[TEL]"})})
    result = Pipeline(policy=policy).redact("Tel 0123456789")
    assert result.text == "Tel [TEL]"


def test_generic_phone_deny_rule_applies_to_country_phone():
    policy = Policy(deny_entities={"PHONE_NUMBER"})
    assert not policy.allows("MY_PHONE")
