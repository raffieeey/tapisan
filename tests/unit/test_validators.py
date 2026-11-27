"""Validator test vectors.

Each check digit was computed with the published algorithm and verified against
the implementation; the invalid cases are chosen to exercise the specific rule
they violate, not just a random mutation.
"""

from __future__ import annotations

import pytest

from tapisan import validators as v


@pytest.mark.parametrize(
    "value,expected",
    [
        ("4111 1111 1111 1111", True),
        ("5555555555554444", True),
        ("4111111111111112", False),
        ("1234", False),
    ],
)
def test_luhn(value, expected):
    assert v.luhn(value) is expected


@pytest.mark.parametrize(
    "value,expected",
    [
        ("GB82 WEST 1234 5698 7654 32", True),
        ("DE89370400440532013000", True),
        ("GB82 WEST 1234 5698 7654 33", False),
        ("not-an-iban", False),
    ],
)
def test_iban(value, expected):
    assert v.iban(value) is expected


@pytest.mark.parametrize(
    "value,expected",
    [
        ("900101-14-5567", True),   # valid date, Selangor
        ("880322-10-6644", True),   # valid date, Selangor
        ("041111-14-8899", True),   # 2004, WP Kuala Lumpur
        ("900101-21-5567", True),   # JPN lists 21 as Johor
        ("900101-99-5567", True),   # JPN country table includes 99 (unspecified)
        ("900101-94-5567", False),  # unassigned place code
        ("901301-14-5567", False),  # month 13
        ("900230-14-5567", False),  # 30 February
        ("12345", False),
    ],
)
def test_my_nric(value, expected):
    assert v.my_nric(value) is expected


@pytest.mark.parametrize(
    "value,expected",
    [
        ("+60 12-345 6789", True),
        ("0123456789", True),
        ("60123456789", True),
        ("+60 32-345 6789", True),   # geographic code 03, eight subscriber digits
        ("+60 32-345 678", False),  # short landline
        ("+65 9123 4567", False),
    ],
)
def test_my_phone(value, expected):
    assert v.my_phone(value) is expected


@pytest.mark.parametrize(
    "value,expected",
    [
        ("S1234567D", True),
        ("T1234567J", True),
        ("F1234567N", True),
        ("S1234567A", False),
        ("X1234567D", False),
    ],
)
def test_sg_nric(value, expected):
    assert v.sg_nric(value) is expected


def test_id_nik():
    assert v.id_nik("3175012508900001") is True   # DKI Jakarta, 25-08-1990
    assert v.id_nik("3175012508900002") is True   # no checksum: serial differs
    assert v.id_nik("9975012508900001") is False  # invalid province
    assert v.id_nik("3175012513000001") is False  # month 13


def test_thai_id():
    assert v.th_id("1234567890121") is True
    assert v.th_id("1234567890123") is False


def test_aadhaar_verhoeff():
    assert v.in_aadhaar("2345 6789 0124") is True
    assert v.in_aadhaar("2345 6789 0123") is False
    assert v.in_aadhaar("1345 6789 0124") is False  # starts with 1


def test_indian_pan():
    assert v.in_pan("ABCPE1234F") is True
    assert v.in_pan("ABCDE1234F") is False  # invalid holder-type letter
    assert v.in_pan("ABCD1234F") is False


def test_us_identifiers():
    assert v.us_ssn("123-45-6789") is True
    assert v.us_ssn("666-45-6789") is False
    assert v.us_ssn("900-45-6789") is False
    assert v.us_ssn("123-00-6789") is False
    assert v.us_itin("912-70-1234") is True
    assert v.us_itin("912-93-1234") is False
    assert v.us_ein("12-3456789") is True
    assert v.us_ein("00-1234567") is False
    assert v.us_routing("021000021") is True
    assert v.us_routing("021000022") is False


def test_uk_identifiers():
    assert v.uk_nino("AB123456C") is True
    assert v.uk_nino("QQ123456C") is False
    assert v.uk_nino("BG123456A") is False
    assert v.nhs_number("943 476 5919") is True
    assert v.nhs_number("943 476 5918") is False
    assert v.uk_utr("1234567891") is True
    assert v.uk_utr("1234567890") is False


def test_australian_identifiers():
    assert v.au_tfn("123 456 782") is True
    assert v.au_tfn("123 456 783") is False
    assert v.au_abn("51 824 753 556") is True
    assert v.au_abn("51 824 753 557") is False
    assert v.au_medicare("2123 45670 1") is True   # IRN 1, check digit 0
    assert v.au_medicare("2123 45671 1") is False  # bad check digit
