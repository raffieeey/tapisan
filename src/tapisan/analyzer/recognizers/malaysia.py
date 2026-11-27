"""Malaysian number recognizers with field-local context and original offsets.

Format validation and context are separate: a valid-looking MyKad can also be an
invoice number. OCR substitutions are confined to numeric candidates; source
text is never normalized in place. No model or third-party package is required.
"""

from __future__ import annotations

import re
from collections.abc import Callable
from datetime import date

from ... import validators
from ...context import has_negative_context
from ...types import Span
from .base import Recognizer

# Labels where an NRIC-shaped value is still worth protecting. SSM is excluded:
# a company registration that fails its own structure check is not an NRIC.
_OTHER_IDENTIFIER_ROLES = {"MY_EPF", "MY_BANK_ACCOUNT"}
_DIGIT = r"[0-9OoIlSBZ]"
_GAP = r"[ \t]{0,2}(?:[-\u2010-\u2015.]|\r?\n)?[ \t]{0,2}"
_OCR = str.maketrans({"O": "0", "o": "0", "I": "1", "l": "1", "S": "5", "B": "8", "Z": "2"})
_LABELS = {
    "MY_NRIC": r"mykad|nric|ic(?:\s+no)?|no\.?\s*k/?p|k/?p|kad\s+pengenal(?:an|i)?|identity\s+(?:card|number)|nombor\s+pengenalan|nombor\s+pengesah|no\.?\s+kad(?!\s+(?:kredit|debit))",
    "MY_PHONE": r"telefon|telephone|phone|mobile|tel|hp|whats\s*app|wasap|ws|menghubungi|hubungi|call|contact|talian|fax|family\s+no|pic",
    "MY_SSM": r"ssm|brn|roc|rob|llp|registration|registered|(?:pendaftaran|daftar)(?:\s+(?:syarikat|perniagaan))?|reg\.?\s*(?:no|number)?|(?:company|co)\.?\s+(?:no|number)|(?:no|nombor)\.?\s+syarikat|old|lama",
    "other": r"invoice|invois|resit|receipt|reference|ref|rujukan|tracking|order|booking|tempahan|pesanan|"
             r"account|akaun|acct|acc(?:\s+no)?|policy|polisi|member(?:ship)?|keahlian|ahli|id\s+pelanggan|customer\s+(?:ref|id)|"
             r"certificate|sijil|cover\s+note|payment\s+mode|direct\s+debit|debit\s+terus|salary|"
             r"bill|bil|transaction|transaksi|tarikh?|date|masa|waktu|timestamp|version|count|amount|amaun|jumlah|serial|sku|item|product|meter|contract|kontrak|"
             r"nombor(?=\s+(?:resit|rujukan|akaun|ahli|polisi|sijil|telefon|tel|hp))",
}
_MARKER = re.compile(
    "|".join(rf"(?P<{k}>(?<!\w)(?:{v})(?!\w))" for k, v in _LABELS.items()),
    re.IGNORECASE,
)
_COMPANY = re.compile(r"\b(?:sdn\.?\s*bhd\.?|berhad|enterprise|trading|plt|llp)\b", re.IGNORECASE)
_CELLS = re.compile(r"\t|\s*\|\s*| {2,}")
_REGISTRATION_DATE = re.compile(
    r"\b(?:(?:date|tarikh?)\s+(?:of\s+)?(?:registration|daftar|pendaftaran)|"
    r"(?:registration|daftar|pendaftaran)\s+(?:date|tarikh?))\b",
    re.IGNORECASE,
)
_IDENTITY_MODIFIERS = {
    ("MY_SSM", "old"), ("MY_SSM", "lama"),
    ("MY_PHONE", "pic"), ("other", "ahli"),
}


def _cells(line: str) -> list[tuple[int, int]]:
    out, start = [], 0
    for m in _CELLS.finditer(line):
        if start < m.start():
            out.append((start, m.start()))
        start = m.end()
    if start < len(line):
        out.append((start, len(line)))
    return out


def _field_prefix(text: str, start: int) -> str:
    """Read the candidate's table header, or its preceding local field label."""
    line_start = text.rfind("\n", 0, start) + 1
    line_end = text.find("\n", start)
    line = text[line_start:line_end if line_end >= 0 else len(text)]
    cells = _cells(line)
    column = next((i for i, (a, b) in enumerate(cells) if a <= start - line_start < b), None)
    if len(cells) >= 2 and column is not None:
        header = None
        for above in reversed(text[:line_start].splitlines()):
            parts = _cells(above)
            if len(parts) != len(cells):
                break
            a, b = parts[column]
            header = above[a:b]
        if header is not None:
            return header + " " + line[cells[column][0]:start - line_start]
    # Most labels precede a value. Stop at semicolons and clause boundaries;
    # don't let a subsequent phone label turn a preceding date into a phone.
    prefix = text[line_start:start]
    if not prefix.strip(" \t(["):
        # A wrapped value may start on the line below its label. Do not import
        # an unrelated label from a previous line containing a completed value.
        prefix = text[max(0, line_start - 120):line_start].splitlines()[-1:] or [""]
        prefix = prefix[0]
    # Abbreviations such as ``Co. No.`` are one field label, not sentence
    # boundaries. Splitting after ``Co.`` used to discard the company role.
    return re.split(
        r"[,;!?]|(?<!\bco)(?<!\bno)(?<!\bref)(?<!\breg)(?<!\binv)\.(?=\s+[A-Z])",
        prefix[-160:], flags=re.IGNORECASE,
    )[-1]


def _role(text: str, start: int) -> str | None:
    prefix = _field_prefix(text, start)
    if _REGISTRATION_DATE.search(prefix):
        # Registration and date words in either grammatical order form one
        # explicit date field, not a registration-number field.
        return "other"
    markers = list(_MARKER.finditer(prefix))
    matches = []
    for match in markers:
        before = prefix[:match.start()]
        if (match.lastgroup, match.group().lower()) in _IDENTITY_MODIFIERS:
            identity = [m for m in markers if m.end() <= match.start()
                        and m.lastgroup == "MY_NRIC"]
            if identity:
                between = prefix[identity[-1].end():match.start()]
                # Weak aliases may modify an identity label (old/member/PIC
                # IC). They may not override it when another value or field
                # separator intervenes. Standalone aliases keep their roles.
                qualifier = re.sub(r"\b(?:no|number|ocr|scan|skan)\b|[()\s]", "",
                                   between, flags=re.IGNORECASE)
                if not qualifier and not re.search(r"[\d:;|]", between):
                    continue
        if match.lastgroup == "other" and match.group().lower() == "nombor" and re.search(
                r"\b(?:whats\s*app|wasap|ws|telefon|phone|mobile|tel|hp|call|contact)\s+$",
                before, re.IGNORECASE):
            # In ``WhatsApp nombor`` the noun is part of the contact label.
            continue
        matches.append(match)
    # OCR/scan in parentheses describes the source document, not a phone field.
    return max(matches, key=lambda m: (m.end(), m.lastgroup != "other")).lastgroup if matches else None


def _company_phrase(prefix: str) -> bool:
    """Whether a bracket is attached to a company-style organisation name.

    Only the proper-name phrase ending at the last company suffix participates;
    earlier prose is deliberately ignored. Sector suffixes and short
    registration labels may follow the suffix. No business names are hardcoded.
    """
    companies = list(_COMPANY.finditer(prefix))
    if not companies:
        # A proper-name organisation followed by a business sector can be an
        # organisation even without a legal suffix (for example a named
        # catering firm). Require both an organisation introducer and a sector
        # word so arbitrary capitalised prose cannot trigger this path.
        introducer = re.search(
            r"\b(?:dari|daripada|oleh|by|vendor|supplier|majikan|employer|company|syarikat|firma)\b",
            prefix, re.IGNORECASE)
        organisation = prefix[introducer.end():] if introducer else ""
        words = re.findall(r"[A-Za-z][A-Za-z.&/-]*", organisation)
        return (2 <= len(words) <= 6
                and all(w[:1].isupper() for w in words)
                and words[-1].lower() in {
                    "katering", "catering", "construction", "logistik", "logistics",
                    "perabot", "furniture", "tekstil", "textiles", "pharmacy", "farmasi",
                    "consulting", "konsultansi", "engineering", "kejuruteraan", "motors",
                    "automotif", "solutions", "services", "servis", "resources", "agro",
                }
                and introducer is not None)
    match = companies[-1]
    left = prefix[:match.start()]
    words = list(re.finditer(r"[A-Za-z][A-Za-z.&/-]*", left))
    start = 0
    for i, word in enumerate(words):
        if not word.group()[:1].isupper():
            start = i + 1
    before = words[start:]
    if len(before) > 8 or any(not w.group()[:1].isupper() for w in before):
        return False
    after_text = prefix[match.end():]
    after = re.findall(r"[A-Za-z][A-Za-z.&/-]*", after_text)
    if len(after) > 6:
        return False
    # Reject prose such as ``Trading, barang baju (`` while retaining sector
    # words and short labels like ``Co. No.``/``Old:``.
    return all(w[:1].isupper() or w.lower() in {
        "no", "co", "old", "ssm", "registration", "reg", "lama", "llp", "travel", "tours",
        "advocates", "solicitors", "and", "group", "holdings", "firm", "registered",
    } for w in after)


def _numeric(value: str) -> str:
    return value.translate(_OCR)


def keep_generic_phone(text: str, span: Span, *, my_only: bool) -> bool:
    """Reject MY/date/reference collisions without discarding foreign phones."""
    raw = span.text.strip()
    if raw.startswith("+") and not raw.startswith("+60"):
        return True
    role = _role(text, span.start)
    if role in {"MY_NRIC", "MY_SSM", "other"}:
        return False
    body = validators.digits(raw)
    # Twelve-digit identities/registrations are not local telephone numbers.
    if len(body) == 12:
        return False
    if re.fullmatch(r"(?:[0-9]{1,2}[- .][0-9]{1,2}[- .][0-9]{4}|[0-9]{4}[- .][0-9]{1,2}[- .][0-9]{1,2})", raw):
        return False
    # Reject calendar-plausible timestamp shapes only outside an explicit
    # telephone field. Similar digit groups can be foreign subscriber numbers.
    if role != "MY_PHONE":
        compact = validators.digits(raw)
        try:
            if re.fullmatch(r"[0-9]{6}[- ][0-9]{3}-[0-9]{4}", raw):
                date(2000 + int(compact[:2]), int(compact[2:4]), int(compact[4:6]))
                return False
            if re.fullmatch(r"[0-9]{8}-[0-9]{3}", raw):
                date(int(compact[4:8]), int(compact[2:4]), int(compact[:2]))
                return False
        except ValueError:
            pass
    if re.search(r"(?<!\d)\d{1,2}/\d{1,2}/$", text[:span.start]):
        return False
    if re.fullmatch(r"[0-9]{6}[ -][0-9]{4}", raw) and role != "MY_PHONE":
        return False
    # Only the MY-only locale can unambiguously delegate local shapes to its
    # strict recognizer. Other configured countries may use similar prefixes.
    return not (my_only and re.match(r"(?:\+?60|\(?0(?:1|[3-9]))", raw))


class MalaysiaRecognizer(Recognizer):
    country = "MY"

    def __init__(self, entity_type: str) -> None:
        super().__init__(name=f"my_{entity_type.lower()}_field")
        self.entity_type = entity_type
        self.category = "contact" if entity_type == "MY_PHONE" else "national_id"
        self.sensitivity = "medium" if entity_type == "MY_PHONE" else "high"
        self.validator: Callable[[str], bool]
        d, g = _DIGIT, _GAP
        if entity_type == "MY_NRIC":
            patterns = [rf"{d}{{6}}{g}{d}{{2}}{g}{d}{{4}}"]
            self.validator = validators.my_nric
        elif entity_type == "MY_SSM":
            patterns = [rf"{d}{{4}}{g}{d}{{2}}{g}{d}{{6}}", rf"{d}{{1,7}}-[A-Z]", r"LLP[0-9]{7}-LGN"]
            self.validator = validators.my_ssm
        elif entity_type == "MY_PHONE":
            # Separators may occur at printed group boundaries, including a
            # wrapped prefix. Area-code parentheses belong to the source span.
            country = rf"(?:\+?6[0O]{g}|[0O])"
            groups = rf"(?:{d}{{3}}{g}{d}{{4}}|{d}{{4}}{g}{d}{{3}})"
            patterns = [
                rf"{country}[1Il][15OoZB]{g}{d}{{4}}{g}{d}{{4}}",
                rf"{country}[1Il][02346789OoZB]{g}{groups}",
                rf"{country}3{g}{d}{{4}}{g}{d}{{4}}",
                rf"{country}[4-79]{g}{groups}",
                rf"{country}[8B][2-9Z]{g}{d}{{3}}{g}{d}{{3}}",
                rf"\([0O]3\){g}{d}{{4}}{g}{d}{{4}}",
                rf"\([0O][4-79]\){g}{groups}",
                rf"\([0O][8B][2-9Z]\){g}{d}{{3}}{g}{d}{{3}}",
                rf"\+?6[0O]?\*{{2,6}}{g}[0-9]{{2}}{g}[0-9]{{4}}",
            ]
            self.validator = validators.my_phone
        else:
            raise ValueError(f"unsupported Malaysian entity: {entity_type}")
        self.patterns = [
            re.compile(rf"(?<![\w+\-])(?:{p})(?![\w\-])") for p in patterns
        ]

    def analyze(self, text: str, *, entities: set[str] | None = None) -> list[Span]:
        if not self._enabled(entities):
            return []
        found: dict[tuple[int, int], Span] = {}
        for pattern in self.patterns:
            for match in pattern.finditer(text):
                start, end = match.span()
                raw = text[start:end]
                if self.entity_type == "MY_SSM" and raw.startswith("LLP"):
                    normalized = raw
                elif self.entity_type == "MY_SSM" and re.fullmatch(rf"{_DIGIT}{{1,7}}-[A-Z]", raw):
                    normalized = _numeric(raw[:-1]) + raw[-1]
                else:
                    normalized = _numeric(raw)
                errors = sum(a != b for a, b in zip(raw, normalized))
                masked_phone = self.entity_type == "MY_PHONE" and "*" in raw
                if masked_phone:
                    stars = raw.count("*")
                    visible = validators.digits(raw)
                    # Unknown subscriber digits, not an unrestricted wildcard.
                    # International form includes the country code; local 01x
                    # forms contain eleven or twelve digits in total.
                    mobile_lengths = {11, 12} if visible.startswith("0") else {12, 13}
                    if len(visible) + stars not in mobile_lengths or stars > 5:
                        continue
                if errors > 2 or (not masked_phone and not self.validator(normalized)):
                    continue
                # "xxxx" is a mask or noise, not a declaration that the value is
                # fake, and it suppressed a real IC in the QA run. Only explicit
                # placeholder words turn protection off.
                if has_negative_context(text, start, end, ("dummy", "placeholder", "redacted", "sample value")):
                    continue
                role = _role(text, start)
                line_start = text.rfind("\n", 0, start) + 1
                prefix = text[line_start:start]
                if not prefix.strip(" \t(["):
                    prefix = (text[:line_start].splitlines()[-1:] or [""])[0] + prefix
                prefix = prefix[-160:]
                bracketed = bool(re.search(r"[(\[]\s*$", prefix))
                company = _company_phrase(prefix) if self.entity_type == "MY_SSM" else False
                if (self.entity_type == "MY_SSM" and role is None
                        and re.fullmatch(rf"{_DIGIT}{{1,7}}-[A-Z]", raw)):
                    company = _company_phrase(prefix)
                # Old ROC/ROB identifiers have no year/entity-type structure;
                # keep their stronger context requirement. New grouped SSM
                # numbers carry enough structure to protect without a bracket.
                if self.entity_type == "MY_SSM" and role is None and not company:
                    if re.fullmatch(rf"{_DIGIT}{{4}}{_GAP}{_DIGIT}{{2}}{_GAP}{_DIGIT}{{6}}", raw):
                        score = 0.65
                    else:
                        continue
                if masked_phone and role != self.entity_type:
                    continue
                if role == self.entity_type:
                    score = 0.97
                elif self.entity_type == "MY_SSM" and company:
                    # A registration attached to a company name is stronger
                    # evidence than the incidental NRIC shape of YYYYTTNNNNNN.
                    score = 0.96
                elif role in _OTHER_IDENTIFIER_ROLES and self.entity_type == "MY_NRIC" \
                        and self.validator(normalized):
                    # "EPF no. 550123-45-678" is an NRIC-shaped number under the
                    # wrong label. Protecting it as an NRIC is better than
                    # forwarding it because the label disagrees.
                    score = 0.90 if bracketed else 0.65
                elif role is not None:
                    # A label for a different field is not evidence for this
                    # category, with one exception: a phone-shaped value next to
                    # another identifier's label is still a phone. Without this,
                    # "IC 900101-14-5567 \U0001F4DE +60 12-345 6789" forwarded the
                    # phone number to the provider.
                    if not (self.entity_type == "MY_PHONE" and role.startswith("MY_")
                            and self.validator(normalized)):
                        continue
                    score = 0.88
                elif self.entity_type == "MY_PHONE":
                    score = 0.88
                elif self.entity_type == "MY_SSM" and role is None and not company:
                    score = 0.65
                elif self.entity_type == "MY_NRIC" and bracketed:
                    score = 0.90
                elif self.entity_type == "MY_NRIC" and re.fullmatch(r"[0-9]{6}-[0-9]{2}-[0-9]{4}", raw):
                    score = 0.65
                elif self.entity_type == "MY_NRIC" and not errors:
                    # Retain the old default's protection for unlabelled valid
                    # compact IDs. Structural validity is not identity proof.
                    score = 0.55
                else:
                    score = 0.35
                # OCR is only a hypothesis. Require a field label or bracketed
                # identity/company convention, never repair arbitrary words.
                if errors and role != self.entity_type and not bracketed:
                    continue
                found[(start, end)] = self._span(
                    text, start, end, score=score,
                    meta={"field_role": role, "ocr_substitutions": errors},
                )
        return list(found.values())
