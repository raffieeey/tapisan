"""Checksum and format validators for national identifiers.

Every validator is pure, dependency-free and returns ``bool``.  Where a format
has no public checksum (for example the Malaysian NRIC) the validator only
rejects impossible values (bad dates, unknown state codes) - that is a
false-positive *reducer*, not proof the number exists.
"""

from __future__ import annotations

import re
from datetime import date

_DIGITS = re.compile(r"\D+")


def digits(value: str) -> str:
    return _DIGITS.sub("", value)


# --------------------------------------------------------------------------- #
# Generic
# --------------------------------------------------------------------------- #
def luhn(value: str) -> bool:
    """Luhn mod-10 check used by payment cards."""
    body = digits(value)
    if not 12 <= len(body) <= 19:
        return False
    total = 0
    for index, char in enumerate(reversed(body)):
        n = ord(char) - 48
        if index % 2 == 1:
            n *= 2
            if n > 9:
                n -= 9
        total += n
    return total % 10 == 0


def iban(value: str) -> bool:
    """ISO 13616 IBAN validation (mod-97 == 1)."""
    compact = re.sub(r"\s+", "", value).upper()
    if not 15 <= len(compact) <= 34 or not compact[:2].isalpha():
        return False
    if not compact[2:4].isdigit():
        return False
    rearranged = compact[4:] + compact[:4]
    numeric = "".join(str(int(ch, 36)) for ch in rearranged if ch.isalnum())
    return int(numeric) % 97 == 1


# --------------------------------------------------------------------------- #
# Malaysia
# --------------------------------------------------------------------------- #
# Assigned place-of-birth codes, not just Malaysian states. Foreign-born
# citizens use the country table too. Sources: jpn.gov.my/my/kod-negeri and
# jpn.gov.my/my/kod-negara. Missing codes (e.g. 17, 69, 73, 94) stay invalid.
_MY_STATE_CODES = (
    set(range(1, 17)) | set(range(21, 69)) | {71, 72}
    | set(range(74, 80)) | set(range(82, 94)) | {98, 99}
)


def my_nric(value: str) -> bool:
    """Malaysian NRIC (YYMMDD-PB-###G).

    No public check digit exists.  We validate the embedded date and the state
    code, which removes most random 12-digit numbers.
    """
    body = digits(value)
    if len(body) != 12:
        return False
    yy, mm, dd = int(body[0:2]), int(body[2:4]), int(body[4:6])
    state = int(body[6:8])
    if state not in _MY_STATE_CODES:
        return False
    if not 1 <= mm <= 12 or not 1 <= dd <= 31:
        return False
    for century in (1900, 2000):
        try:
            if date(century + yy, mm, dd) <= date.today():
                return True
        except ValueError:
            continue
    return False


def my_phone(value: str) -> bool:
    """MY mobile/VoIP and geographic formats (not proof of allocation).

    MCMC: 011/015 have eight subscriber digits; the other 01x codes have
    seven. Geographic codes: 03 + eight, 04-07/09 + seven, 082-089 + six.
    """
    body = re.sub(r"[\s\-().]", "", value)
    if body.startswith("+60"):
        body = "0" + body[3:]
    elif body.startswith("60"):
        body = "0" + body[2:]
    return bool(re.fullmatch(
        r"(?:01[15]\d{8}|01[02346789]\d{7}|03[2-9]\d{7}|0[4-79][2-9]\d{6}|08[2-9][2-9]\d{5})",
        body,
    ))


def my_ssm(value: str) -> bool:
    """SSM registration structure, not a registry lookup or checksum.

    New: YYYY TT NNNNNN; LLP types 04-06 were introduced under Act 743.
    Old company and LLP references need context at the recognizer layer.
    """
    compact = re.sub(r"\s+", "", value).upper()
    if re.fullmatch(r"(?:[0-9]{1,7}-[A-Z]|LLP[0-9]{7}-LGN)", compact):
        return True
    if not re.fullmatch(r"[0-9]{12}", compact):
        return False
    year, kind = int(compact[:4]), int(compact[4:6])
    if not 1800 <= year <= date.today().year or kind not in range(1, 7):
        return False
    return kind < 4 or year >= 2012


def my_postcode(value: str) -> bool:
    body = digits(value)
    return len(body) == 5 and 1000 <= int(body) <= 98800


# --------------------------------------------------------------------------- #
# Singapore
# --------------------------------------------------------------------------- #
_SG_WEIGHTS = (2, 7, 6, 5, 4, 3, 2)
_SG_NRIC_TABLE = "ABCDEFGHIZJ"
_SG_FIN_TABLE = "KLJNPQRTUWX"


def sg_nric(value: str) -> bool:
    """Singapore NRIC (S/T) or FIN (F/G/M) with mod-11 check letter."""
    compact = re.sub(r"[\s\-]", "", value).upper()
    if not re.fullmatch(r"[STFGM]\d{7}[A-Z]", compact):
        return False
    prefix, body, check = compact[0], compact[1:8], compact[8]
    total = sum(int(ch) * weight for ch, weight in zip(body, _SG_WEIGHTS))
    if prefix in "TG":
        total += 4
    elif prefix == "M":
        total += 3
    index = 10 - (total % 11)
    table = _SG_NRIC_TABLE if prefix in "ST" else _SG_FIN_TABLE
    return table[index] == check


# --------------------------------------------------------------------------- #
# Indonesia
# --------------------------------------------------------------------------- #
_ID_PROVINCES = set(range(11, 22)) | set(range(31, 36)) | set(range(51, 54)) | set(range(61, 66)) | {
    71, 72, 73, 74, 75, 76, 81, 82, 91, 92, 93, 94,
}


def id_nik(value: str) -> bool:
    """Indonesian NIK: 16 digits with province and DDMMYY (female +40)."""
    body = digits(value)
    if len(body) != 16 or int(body[:2]) not in _ID_PROVINCES:
        return False
    dd, mm, yy = int(body[6:8]), int(body[8:10]), int(body[10:12])
    if dd > 40:
        dd -= 40
    if not 1 <= dd <= 31 or not 1 <= mm <= 12:
        return False
    year = 2000 + yy if yy <= 26 else 1900 + yy
    try:
        date(year, mm, dd)
    except ValueError:
        return False
    return True


# --------------------------------------------------------------------------- #
# Thailand
# --------------------------------------------------------------------------- #
def th_id(value: str) -> bool:
    """Thai 13-digit national ID (mod-11 check digit)."""
    body = digits(value)
    if len(body) != 13:
        return False
    total = sum(int(body[i]) * (13 - i) for i in range(12))
    return (11 - total % 11) % 10 == int(body[12])


# --------------------------------------------------------------------------- #
# India
# --------------------------------------------------------------------------- #
_VERHOEFF_D = (
    (0, 1, 2, 3, 4, 5, 6, 7, 8, 9),
    (1, 2, 3, 4, 0, 6, 7, 8, 9, 5),
    (2, 3, 4, 0, 1, 7, 8, 9, 5, 6),
    (3, 4, 0, 1, 2, 8, 9, 5, 6, 7),
    (4, 0, 1, 2, 3, 9, 5, 6, 7, 8),
    (5, 9, 8, 7, 6, 0, 4, 3, 2, 1),
    (6, 5, 9, 8, 7, 1, 0, 4, 3, 2),
    (7, 6, 5, 9, 8, 2, 1, 0, 4, 3),
    (8, 7, 6, 5, 9, 3, 2, 1, 0, 4),
    (9, 8, 7, 6, 5, 4, 3, 2, 1, 0),
)
_VERHOEFF_P = (
    (0, 1, 2, 3, 4, 5, 6, 7, 8, 9),
    (1, 5, 7, 6, 2, 8, 3, 0, 9, 4),
    (5, 8, 0, 3, 7, 9, 6, 1, 4, 2),
    (8, 9, 1, 6, 0, 4, 3, 5, 2, 7),
    (9, 4, 5, 3, 1, 2, 6, 8, 7, 0),
    (4, 2, 8, 6, 5, 7, 3, 9, 0, 1),
    (2, 7, 9, 3, 8, 0, 6, 4, 1, 5),
    (7, 0, 4, 6, 9, 1, 3, 2, 5, 8),
)


def verhoeff(value: str) -> bool:
    body = digits(value)
    if not body:
        return False
    checksum = 0
    for index, char in enumerate(reversed(body)):
        checksum = _VERHOEFF_D[checksum][_VERHOEFF_P[index % 8][int(char)]]
    return checksum == 0


def in_aadhaar(value: str) -> bool:
    """Aadhaar: 12 digits, first digit 2-9, Verhoeff check digit."""
    body = digits(value)
    return len(body) == 12 and body[0] in "23456789" and verhoeff(body)


def in_pan(value: str) -> bool:
    """Indian PAN: five letters, four digits, one letter; 4th letter is holder type."""
    compact = value.strip().upper()
    if not re.fullmatch(r"[A-Z]{5}\d{4}[A-Z]", compact):
        return False
    return compact[3] in "PCHFATBLJG"


# --------------------------------------------------------------------------- #
# United States
# --------------------------------------------------------------------------- #
def us_ssn(value: str) -> bool:
    body = digits(value)
    if len(body) != 9:
        return False
    area, group, serial = int(body[:3]), int(body[3:5]), int(body[5:])
    if area == 0 or area == 666 or area >= 900:
        return False
    return group != 0 and serial != 0


def us_itin(value: str) -> bool:
    """IRS ITIN: 9xx-5x/6x/7x/8x/9x-xxxx.

    Middle digits are restricted to 50-65, 70-88, 90-92 and 94-99; 93 and 00-49
    are not issued.
    """
    body = digits(value)
    if len(body) != 9 or body[0] != "9":
        return False
    middle = int(body[3:5])
    return 50 <= middle <= 65 or 70 <= middle <= 88 or 90 <= middle <= 92 or 94 <= middle <= 99


_EIN_PREFIXES = {
    1, 2, 3, 4, 5, 6, 10, 11, 12, 13, 14, 15, 16, 20, 21, 22, 23, 24, 25, 26, 27,
    30, 31, 32, 33, 34, 35, 36, 37, 38, 39, 40, 41, 42, 43, 44, 45, 46, 47, 48,
    50, 51, 52, 53, 54, 55, 56, 57, 58, 59, 60, 61, 62, 63, 64, 65, 66, 67, 68,
    71, 72, 73, 74, 75, 76, 77, 80, 81, 82, 83, 84, 85, 86, 87, 88, 90, 91, 92,
    93, 94, 95, 98, 99,
}


def us_ein(value: str) -> bool:
    body = digits(value)
    return len(body) == 9 and int(body[:2]) in _EIN_PREFIXES


def us_routing(value: str) -> bool:
    body = digits(value)
    if len(body) != 9:
        return False
    weights = (3, 7, 1, 3, 7, 1, 3, 7, 1)
    return sum(int(ch) * weight for ch, weight in zip(body, weights)) % 10 == 0


# --------------------------------------------------------------------------- #
# United Kingdom
# --------------------------------------------------------------------------- #
_NINO_BAD = {"BG", "GB", "NK", "KN", "TN", "NT", "ZZ"}


def uk_nino(value: str) -> bool:
    compact = re.sub(r"[\s\-]", "", value).upper()
    if not re.fullmatch(r"[A-Z]{2}\d{6}[A-D]", compact):
        return False
    prefix = compact[:2]
    if prefix in _NINO_BAD or prefix[0] in "DFIQUV" or prefix[1] in "DFIOQUV":
        return False
    return True


def nhs_number(value: str) -> bool:
    body = digits(value)
    if len(body) != 10:
        return False
    total = sum(int(body[i]) * (10 - i) for i in range(9))
    check = 11 - total % 11
    if check == 11:
        check = 0
    if check == 10:
        return False
    return check == int(body[9])


def uk_utr(value: str) -> bool:
    body = digits(value)
    if len(body) != 10:
        return False
    weights = (6, 7, 8, 9, 10, 5, 4, 3, 2)
    total = sum(int(body[i]) * weights[i] for i in range(9))
    check = 11 - total % 11
    if check == 11:
        check = 0
    if check == 10:
        return False
    return check == int(body[9])


# --------------------------------------------------------------------------- #
# Australia
# --------------------------------------------------------------------------- #
def au_tfn(value: str) -> bool:
    body = digits(value).zfill(9)
    if len(body) != 9:
        return False
    weights = (1, 4, 3, 7, 5, 8, 6, 9, 10)
    return sum(int(ch) * weight for ch, weight in zip(body, weights)) % 11 == 0


def au_abn(value: str) -> bool:
    body = digits(value)
    if len(body) != 11:
        return False
    weights = (10, 1, 3, 5, 7, 9, 11, 13, 15, 17, 19)
    total = sum((int(ch) - (1 if i == 0 else 0)) * weight for i, (ch, weight) in enumerate(zip(body, weights)))
    return total % 89 == 0


def au_medicare(value: str) -> bool:
    """Medicare card: 10 digits, check digit at position 9 (0-indexed 8).

    Digits 1-8 are weighted 1,3,7,9,1,3,7,9; the sum modulo 10 must equal digit
    9. The final digit is the individual reference number and is not part of the
    checksum.
    """
    body = digits(value)
    if len(body) != 10:
        return False
    weights = (1, 3, 7, 9, 1, 3, 7, 9)
    total = sum(int(body[i]) * weights[i] for i in range(8))
    return total % 10 == int(body[8])
