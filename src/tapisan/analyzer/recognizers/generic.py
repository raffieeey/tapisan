"""Generic (country-neutral) recognizers.

These cover the identifiers that appear in almost every agent transcript:
emails, phone numbers, payment cards, IBANs, IP addresses and credentials.
Credential detection is intentionally included: an API key pasted into a chat
is the highest-severity leak an agent can make.
"""

from __future__ import annotations

import re
from typing import Iterable

from ... import validators
from ...types import Span
from .base import FunctionRecognizer, RegexRecognizer
from .person import PERSON_NAMES, person_label_candidates

# --------------------------------------------------------------------------- #
# Contact and payment
# --------------------------------------------------------------------------- #
EMAIL = RegexRecognizer(
    r"\b[A-Z0-9._%+\-]+@[A-Z0-9.\-]+\.[A-Z]{2,24}\b",
    entity_type="EMAIL_ADDRESS",
    category="contact",
    sensitivity="medium",
    base_score=0.85,
    context=("email", "e-mail", "mail", "contact"),
)

PHONE = RegexRecognizer(
    r"(?<![\w.])(?:\+\d{1,3}[\s.\-]?)?(?:\(?\d{1,4}\)?[\s.\-]?){2,4}\d{2,4}(?![\w])",
    entity_type="PHONE_NUMBER",
    category="contact",
    sensitivity="medium",
    base_score=0.38,
    validator=lambda s: 7 <= len(re.sub(r"\D", "", s)) <= 15
    and (s.strip().startswith("+") or bool(re.search(r"[\s.\-()]", s.strip()))),
    context=("phone", "tel", "mobile", "call", "whatsapp", "hp", "no telefon", "nummer", "telefon"),
    context_boost=0.42,
)

CREDIT_CARD = RegexRecognizer(
    r"(?<!\d)(?:\d[ -]?){12,18}\d(?!\d)",
    entity_type="CREDIT_CARD",
    category="financial",
    sensitivity="high",
    base_score=0.55,
    validator=validators.luhn,
    context=("card", "visa", "mastercard", "amex", "credit", "debit", "kad kredit", "payment"),
    context_boost=0.35,
)

IBAN = RegexRecognizer(
    r"\b[A-Z]{2}\d{2}(?:[ ]?[A-Z0-9]{4}){3,7}[ ]?[A-Z0-9]{1,4}\b",
    entity_type="IBAN_CODE",
    category="financial",
    sensitivity="high",
    base_score=0.65,
    validator=validators.iban,
)

IP_ADDRESS = RegexRecognizer(
    r"(?<![\d.])(?:\d{1,3}\.){3}\d{1,3}(?![\d.])",
    entity_type="IP_ADDRESS",
    category="network",
    sensitivity="low",
    base_score=0.55,
    validator=lambda s: all(0 <= int(part) <= 255 for part in s.split("."))
    and not (s == "0.0.0.0" or s.startswith("127.")),
    context=("ip", "server", "host", "address"),
)

# --------------------------------------------------------------------------- #
# Credentials and secrets
# --------------------------------------------------------------------------- #
_SECRET_RULES: tuple[tuple[str, str, str, float], ...] = (
    ("PRIVATE_KEY", r"-----BEGIN (?:RSA |EC |OPENSSH |PGP )?PRIVATE KEY-----[\s\S]{0,16384}?(?:-----END (?:RSA |EC |OPENSSH |PGP )?PRIVATE KEY-----|$)", "critical", 0.99),
    ("AWS_ACCESS_KEY", r"\b(?:AKIA|ASIA)[0-9A-Z]{16}\b", "critical", 0.97),
    ("GITHUB_TOKEN", r"\b(?:gh[pousr]_[A-Za-z0-9]{36,255}|github_pat_[A-Za-z0-9_]{60,255})\b", "critical", 0.98),
    ("OPENAI_KEY", r"\bsk-(?:proj-|svcacct-|admin-)?[A-Za-z0-9_\-]{32,}\b", "critical", 0.96),
    ("ANTHROPIC_KEY", r"\bsk-ant-[A-Za-z0-9_\-]{32,}\b", "critical", 0.97),
    ("GOOGLE_API_KEY", r"\bAIza[0-9A-Za-z_\-]{35}\b", "critical", 0.95),
    ("SLACK_TOKEN", r"\bxox[abprs]-[A-Za-z0-9\-]{10,}\b", "critical", 0.96),
    ("STRIPE_KEY", r"\b(?:sk|rk)_(?:live|test)_[A-Za-z0-9]{16,}\b", "critical", 0.96),
    ("JWT", r"\beyJ[A-Za-z0-9_\-]{8,}\.[A-Za-z0-9_\-]{8,}\.[A-Za-z0-9_\-]{8,}\b", "high", 0.96),
    ("BEARER_TOKEN", r"\bBearer\s+[A-Za-z0-9\-._~+/]{16,}=*\b", "critical", 0.95),
    ("PASSWORD", r"(?i)\b(?:password|passwd|pwd|passphrase)\s*[:=]\s*[^\s,;]{6,}", "critical", 0.88),
)


def _secret_recognizers() -> list[RegexRecognizer]:
    out: list[RegexRecognizer] = []
    for entity_type, pattern, sensitivity, score in _SECRET_RULES:
        out.append(
            RegexRecognizer(
                pattern,
                entity_type=entity_type,
                category="credential",
                sensitivity=sensitivity,
                base_score=score,
                context_boost=0.0,
                negative_context=(),
                name=f"secret_{entity_type.lower()}",
            )
        )
    return out


SECRETS = _secret_recognizers()


# --------------------------------------------------------------------------- #
# Names and addresses (heuristic, no NLP dependency)
# --------------------------------------------------------------------------- #
# "Nama: Ahmad bin Ali". The value must be shaped like a name and must not sit in
# source code; the rules live with the other name rules in ``person.py``.
PERSON_LABEL = FunctionRecognizer(
    person_label_candidates,
    entity_type="PERSON",
    category="identity",
    sensitivity="medium",
    base_score=0.70,
    name="person_label_field",
)

ADDRESS_MY = RegexRecognizer(
    # The unit prefix is optional: "22, Jalan Kenari 5, Taman Bandar Kinrara,
    # 47100 Puchong" is a complete address with no "No." in front.
    r"(?im)\b(?:(?:no\.?|lot|unit|blok|block|tingkat|floor)\s*)?\d{1,5}[A-Za-z]?(?:[,/\-]\s*\d+[A-Za-z]?)?[,\s]+"
    r"(?:jalan|jln|lebuh|lorong|persiaran|taman|kampung|kg|bukit|seksyen|ss)\s*[^\n,;]{2,60}"
    r"(?:[,\s]+\d{5}\s+[A-Z][A-Za-z .]{2,30})?",
    entity_type="ADDRESS",
    country="MY",
    category="contact",
    sensitivity="medium",
    base_score=0.62,
    context=("alamat", "address", "tinggal", "located"),
    context_boost=0.28,
)

ADDRESS_TAMAN = RegexRecognizer(
    r"(?im)\b(?:taman|kampung|kg|bandar)\s+[A-Z][A-Za-z ]{2,40},?\s*\d{5}\s+[A-Z][A-Za-z .]{2,30}",
    entity_type="ADDRESS",
    country="MY",
    category="contact",
    sensitivity="medium",
    base_score=0.60,
    context=("alamat", "address", "tinggal", "lokasi", "located"),
    context_boost=0.25,
)


GENERIC_ADDRESS = RegexRecognizer(
    r"(?im)\b\d{1,5}\s+[A-Z][A-Za-z0-9 .]{2,40}\b(?:street|st\.?|road|rd\.?|avenue|ave\.?|lane|drive|boulevard)\b[^\n]{0,60}",
    entity_type="ADDRESS",
    category="contact",
    sensitivity="medium",
    base_score=0.58,
    context=("address", "located", "ship to", "deliver"),
    context_boost=0.28,
)

GENERIC = [
    EMAIL,
    PHONE,
    CREDIT_CARD,
    IBAN,
    IP_ADDRESS,
    PERSON_NAMES,
    PERSON_LABEL,
    ADDRESS_MY,
    ADDRESS_TAMAN,
    GENERIC_ADDRESS,
    *SECRETS,
]
