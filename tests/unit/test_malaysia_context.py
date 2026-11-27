"""Behavioral regressions for Malaysian field context and printed formats.

Synthetic examples cover field-local context, OCR formats, safety regressions
and exact source-text restoration.
"""
from __future__ import annotations

import pytest

from tapisan import Pipeline, Policy
from tapisan.analyzer import AnalyzerEngine
from tapisan.policy import OperatorConfig


@pytest.fixture(scope="module")
def engine():
    return AnalyzerEngine(["MY"])


def findings(engine, text):
    return [(s.entity_type, s.text, s.start, s.end) for s in engine.analyze(text)]


@pytest.mark.parametrize("text,value", [
    ("Vendor: Contoh Niaga Sdn Bhd (Co. No. 202305123456)", "202305123456"),
    ("Contractor: Contoh Dagang Trading (No. Syarikat: 1234567-A)", "1234567-A"),
    ("Contoh Pelancongan Berhad Travel & Tours (202304123456)", "202304123456"),
    ("Paid to Contoh Logistik PLT (202205123456)", "202205123456"),
    ("Syarikat: Contoh Butik Enterprise [202505123456]", "202505123456"),
    ("SURAT PENDAFTARAN\nContoh Servis Trading\n( 7654321-X )", "7654321-X"),
    ("Contoh Hartanah Sdn Bhd (Old: 7654321-W)", "7654321-W"),
])
def test_company_registration_context_is_not_truncated(engine, text, value):
    assert (("MY_SSM", value, text.index(value), text.index(value) + len(value))
            in findings(engine, text))


def test_company_attached_ocr_registration_wins_nric_collision(engine):
    text = "Syarikat: Contoh Harmoni Berhad (200501760B05)"
    assert findings(engine, text) == [("MY_SSM", "200501760B05", 33, 45)]


def test_company_context_does_not_relax_preact_llp_year(engine):
    assert not findings(engine, "Contoh Enterprise (199604123456)")


@pytest.mark.parametrize("text", [
    "Certificate No: 850715663821",
    "Membership No: 850715663821",
    "No. Ahli: 850715 66 3821",
    "Acct No           Amount\n850715 66 3821    RM 100",
    "Payment Mode: Direct Debit (850715 66 3821)",
    "Please update salary account to CIMB 850715 66 3821.",
])
def test_explicit_nonidentity_fields_reject_nric_shape(engine, text):
    assert not [s for s in engine.analyze(text) if s.entity_type == "MY_NRIC"]


@pytest.mark.parametrize("text", [
    "Processed on 250630-355-7828. Call support for help.",
    "Masa: 250702 1727",
    "No. PO: 26/11/2025 420288, Telefon: -",
    "Tarik 11032026-719 Rujukan 123456",
])
def test_timestamp_and_order_shapes_are_not_generic_phones(engine, text):
    assert not [s for s in engine.analyze(text)
                if s.entity_type in {"MY_PHONE", "PHONE_NUMBER"}]


@pytest.mark.parametrize("label", [
    "Identity number", "Nombor pengenalan", "No kad", "Nombor pengesah",
])
def test_additional_identity_labels_support_ocr(engine, label):
    value = "85O715-66-3821"
    assert findings(engine, f"{label}: {value}") == [
        ("MY_NRIC", value, len(label) + 2, len(label) + 2 + len(value))
    ]


@pytest.mark.parametrize("value", [
    "0B2-234567", "(0B3) 234567", "+60B4-234567", "01O879 6362", "012-34S6789",
])
def test_ocr_area_and_mobile_prefixes(engine, value):
    assert findings(engine, f"Telefon: {value}") == [
        ("MY_PHONE", value, 9, 9 + len(value))
    ]


def test_masked_international_phone_is_protected_with_contact_context(engine):
    value = "+60****12 3456"
    assert findings(engine, f"WhatsApp: {value}") == [
        ("MY_PHONE", value, 10, 10 + len(value))
    ]


@pytest.mark.parametrize("prefix", ["ws", "wasap", "family no", "pic"])
def test_local_contact_aliases(engine, prefix):
    value = "018-591 4828"
    assert (("MY_PHONE", value, len(prefix) + 2, len(prefix) + 2 + len(value))
            in findings(engine, f"{prefix}: {value}"))


def test_wrapped_company_registration_preserves_source_offsets(engine):
    value = "2020 \n04622090"
    text = f"No pendaftaran LLP: {value}\nTelefon: 03-2345 6789"
    assert (("MY_SSM", value, text.index(value), text.index(value) + len(value))
            in findings(engine, text))


def test_number_noun_does_not_override_phone_or_registration_label(engine):
    phone = "+6012 345 6789"
    text = f"Call atau WhatsApp nombor {phone}"
    assert findings(engine, text) == [
        ("MY_PHONE", phone, text.index(phone), text.index(phone) + len(phone))]
    registration = "202305123456"
    text = f"Nombor pendaftaran syarikat (salinan semak): {registration}"
    assert findings(engine, text) == [
        ("MY_SSM", registration, text.index(registration), text.index(registration) + len(registration))]


def test_ocr_qualifier_does_not_override_nric_or_telephone_labels(engine):
    nric = "65O731455154"
    text = f"No. KP (OCR): {nric}"
    assert findings(engine, text) == [
        ("MY_NRIC", nric, text.index(nric), text.index(nric) + len(nric))]
    phone = "04-234 6S78"
    text = f"No. Tel (OCR): {phone}"
    assert findings(engine, text) == [
        ("MY_PHONE", phone, text.index(phone), text.index(phone) + len(phone))]


def test_company_name_earlier_in_sentence_does_not_make_product_ssm(engine):
    text = "Hi seller Contoh Cemerlang Trading, barang baju (178859-P) sampai rosak."
    assert not [s for s in engine.analyze(text) if s.entity_type == "MY_SSM"]


def test_unbracketed_old_registration_after_company_name(engine):
    value = "7654321-M"
    text = f"Contoh Konsultansi Sdn Bhd {value} | resit 123"
    assert findings(engine, text) == [
        ("MY_SSM", value, text.index(value), text.index(value) + len(value))]


def test_business_sector_name_supports_new_company_registration(engine):
    value = "201204023149"
    text = f"Permohonan tender dari Warisan Katering ({value})"
    assert findings(engine, text) == [("MY_SSM", value, text.index(value), text.index(value) + len(value))]


def test_menghubungi_supports_ocr_phone(engine):
    value = "0l9-2345678"
    text = f"Sila sahkan kehadiran dengan menghubungi {value} sebelum Isnin."
    assert findings(engine, text) == [("MY_PHONE", value, text.index(value), text.index(value) + len(value))]


def test_grouped_new_ssm_format_is_protected_without_a_label(engine):
    value = "202206\n  784775"
    assert findings(engine, value) == [("MY_SSM", value, 0, len(value))]


def test_registration_date_is_not_an_ssm_field(engine):
    assert not findings(engine, "Tarikh daftar: 202505256948")


def test_six_plus_four_timestamp_is_not_a_phone_without_phone_context(engine):
    assert not findings(engine, "Prescription uploaded at 251018 0656.")
    phone = "251018 0656"
    assert [(s.entity_type, s.text) for s in engine.analyze(f"Phone: {phone}")] == [
        ("PHONE_NUMBER", phone)]


def test_bare_nric_foreign_phone_entity_filter_and_operator_remain_safe():
    pipe = Pipeline()
    bare = "850715143821"
    result = pipe.redact(bare)
    assert bare not in result.text
    assert result.restore() == bare

    engine = AnalyzerEngine(["MY", "GB"])
    assert engine.analyze("Phone: 020 7946 0958", country="GB")
    filtered = AnalyzerEngine(["MY"]).analyze(
        "Phone: 012-345 6789", entities={"PHONE_NUMBER"})
    assert [(s.entity_type, s.text) for s in filtered] == [
        ("PHONE_NUMBER", "012-345 6789")]

    policy = Policy(operators={
        "PHONE_NUMBER": OperatorConfig("replace", {"new_value": "[TEL]"})})
    assert Pipeline(policy=policy).redact("Tel 0123456789").text == "Tel [TEL]"


@pytest.mark.parametrize("prefix", [
    "Check", "Sila semak", "Bawa", "Nombor", "Please check my identification:",
])
@pytest.mark.parametrize("value", ["850715143821", "850715-14-3821"])
def test_ordinary_prose_does_not_disable_nric_protection(prefix, value):
    text = f"{prefix} {value}"
    pipe = Pipeline(policy=Policy(countries=["MY"]))
    spans = pipe.analyze(text)
    assert [(s.entity_type, s.text, s.start, s.end) for s in spans] == [
        ("MY_NRIC", value, text.index(value), text.index(value) + len(value))]
    result = pipe.redact(text)
    assert value not in result.text
    assert result.restore() == text


def test_all_new_formats_restore_exact_original_text():
    text = (
        "No kad: 85O715-66-3821\n"
        "Co. No. 202305123456\n"
        "Registration: 2020 \n04622090\n"
        "Telefon: 0B2-234567\n"
        "WhatsApp: +60****12 3456"
    )
    result = Pipeline(policy=Policy(countries=["MY"])).redact(text)
    assert {i.entity_type for i in result.items} >= {"MY_NRIC", "MY_SSM", "MY_PHONE"}
    for value in ("85O715-66-3821", "202305123456", "2020 \n04622090",
                  "0B2-234567", "+60****12 3456"):
        assert value not in result.text
    assert result.restore() == text


def test_b1_explicit_foreign_phone_is_not_rejected_as_timestamp():
    for value in ("880171-234-5678", "+880 171 234 5678"):
        text = f"Phone: {value}"
        assert findings(AnalyzerEngine(["MY"]), text) == [
            ("PHONE_NUMBER", value, text.index(value), text.index(value) + len(value))]


@pytest.mark.parametrize("text,value", [
    ("Sila semak IC lama: 850715-14-3821", "850715-14-3821"),
    ("MyKad lama: 850715143821", "850715143821"),
    ("IC ahli: 850715-14-3821", "850715-14-3821"),
    ("MyKad PIC: 850715-14-3821", "850715-14-3821"),
])
def test_b2_identity_field_modifiers_do_not_change_the_field_type(text, value):
    pipe = Pipeline(policy=Policy(countries=["MY"]))
    assert [(s.entity_type, s.text, s.start, s.end) for s in pipe.analyze(text)] == [
        ("MY_NRIC", value, text.index(value), text.index(value) + len(value))]
    result = pipe.redact(text)
    assert value not in result.text
    assert result.restore() == text


def test_b2_standalone_modifier_labels_keep_their_existing_meaning():
    engine = AnalyzerEngine(["MY"])
    assert findings(engine, "Old: 7654321-W") == [("MY_SSM", "7654321-W", 5, 14)]
    assert not [s for s in engine.analyze("No. Ahli: 850715143821")
                if s.entity_type == "MY_NRIC"]
    assert findings(engine, "PIC: 018-591 4828") == [
        ("MY_PHONE", "018-591 4828", 5, 17)]


@pytest.mark.parametrize("label", [
    "Registration date", "Date of registration", "Tarikh daftar",
])
def test_b3_registration_date_labels_are_not_ssm(label):
    assert not findings(AnalyzerEngine(["MY"]), f"{label}: 202505251230")


def test_b3_explicit_registration_label_remains_positive():
    assert findings(AnalyzerEngine(["MY"]), "Registration: 202505251230") == [
        ("MY_SSM", "202505251230", 14, 26)]


@pytest.mark.parametrize("label", ["Date", "Tarikh"])
def test_b4_explicit_date_fields_reject_nric_shape(label):
    assert not findings(AnalyzerEngine(["MY"]), f"{label}: 850715143821")
