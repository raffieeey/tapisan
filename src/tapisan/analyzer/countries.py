"""Country packs.

A pack is data, not code: a list of entity specs plus (optionally) literal
dictionaries for sensitive attributes.  Adding a country means appending one
``CountryPack`` here; nothing in the engine changes.

Formats were taken from the issuing authority where one exists, otherwise from
the published checksum algorithm.  Every spec carries a ``source`` note so the
provenance survives into the docs.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any, Sequence

from .. import validators
from .recognizers.base import LiteralRecognizer, Recognizer, RegexRecognizer
from .recognizers.malaysia import MalaysiaRecognizer


@dataclass(frozen=True)
class EntitySpec:
    entity_type: str
    pattern: str
    validator: Any = None
    context: Sequence[str] = ()
    base_score: float = 0.5
    context_boost: float = 0.38
    category: str = "national_id"
    sensitivity: str = "high"
    group: int = 0
    flags: int = 0
    source: str = ""


@dataclass(frozen=True)
class LiteralSpec:
    entity_type: str
    terms: Sequence[str]
    category: str = "sensitive_attribute"
    sensitivity: str = "high"
    context: Sequence[str] = ()
    base_score: float = 0.58


@dataclass(frozen=True)
class CountryPack:
    code: str
    name: str
    law: str
    entities: Sequence[EntitySpec]
    literals: Sequence[LiteralSpec] = field(default_factory=tuple)


# --------------------------------------------------------------------------- #
# Malaysia - PDPA 2010 (Act 709), as amended 2024
# --------------------------------------------------------------------------- #
MALAYSIA = CountryPack(
    code="MY",
    name="Malaysia",
    law="Personal Data Protection Act 2010 (Act 709)",
    entities=(
        EntitySpec(
            "MY_NRIC",
            r"\b\d{6}[- ]?\d{2}[- ]?\d{4}\b",
            validators.my_nric,
            ("nric", "ic", "kad pengenalan", "identity card", "ic no", "no kp"),
            0.55,
            0.40,
            "national_id",
            "high",
            source="JPN NRIC structure: YYMMDD-PB-###G",
        ),
        EntitySpec(
            "MY_PASSPORT",
            # Any letter plus eight digits is worth protecting when the text says
            # passport: Malaysian series letters change, and a miss is worse.
            r"\b[A-Z]\d{8}\b",
            None,
            ("passport", "pasport", "travel document"),
            0.30,
            0.55,
            "national_id",
            "high",
            source="Malaysian passport: one letter + 8 digits",
        ),
        EntitySpec(
            "MY_PHONE",
            r"(?<![\d+])(?:\+?60[\s\-]?|0)1[0-46-9][\s\-]?\d{3,4}[\s\-]?\d{4}(?!\d)",
            validators.my_phone,
            ("phone", "tel", "mobile", "whatsapp", "call", "hp", "telefon"),
            0.66,
            0.30,
            "contact",
            "medium",
            source="MCMC numbering plan: 01x mobile ranges",
        ),
        EntitySpec(
            "MY_SSM",
            r"\b[0-9]{12}\b",
            validators.my_ssm,
            ("ssm", "registration", "pendaftaran", "roc", "rob", "llp"),
            0.35,
            0.60,
            "identity",
            "high",
            source="SSM YYYYTTNNNNNN (types 01-06); old company and LLP references require context",
        ),
        EntitySpec(
            "MY_BANK_ACCOUNT",
            r"(?<!\d)\d(?:[ -]?\d){9,16}(?!\d)",
            None,
            ("account", "akaun", "acc no", "bank", "maybank", "cimb", "rhb", "public bank",
             "hong leong", "ambank", "bank islam", "bsn", "affin", "transfer", "duitnow"),
            0.30,
            0.55,
            "financial",
            "high",
            source="Malaysian bank account numbers are 10-17 digits; context is required",
        ),
        EntitySpec(
            "MY_EPF",
            r"(?<!\d)\d{8}(?!\d)",
            None,
            ("kwsp", "epf", "employees provident", "no kwsp"),
            0.25,
            0.60,
            "financial",
            "high",
            source="EPF member number: 8 digits (context required)",
        ),
        EntitySpec(
            "MY_TIN",
            r"\b(?:IG|SG|OG|PG|JG|CG|TG|EG|MG|AG|LG|FG|WG|HG|QG)\s?\d{9,10}\b",
            None,
            ("tin", "tax", "lhdn", "income tax", "cukai"),
            0.62,
            0.30,
            "financial",
            "high",
            source="LHDN individual TIN: two-letter prefix + 9-10 digits",
        ),
        EntitySpec(
            "MY_POSTCODE",
            r"(?<!\d)\d{5}(?!\d)",
            validators.my_postcode,
            ("postcode", "poskod", "zip", "kod pos"),
            0.22,
            0.60,
            "contact",
            "low",
            source="Pos Malaysia 5-digit postcode",
        ),
        EntitySpec(
            "MY_VEHICLE_PLATE",
            # A currency amount is not a plate: "RM 2,564" and "RM1564" both
            # produced plate false positives in the persona dogfood.
            # No trailing whitespace, and "RM1,564" (currency) is not a plate.
            r"(?<![A-Z])\b[A-Z]{1,3}[ ]?\d{1,4}(?:[ ]?[A-Z])?\b",
            lambda value: not value.upper().startswith("RM"),
            ("plate", "no plat", "registration", "kereta", "vehicle"),
            0.20,
            0.62,
            "identity",
            "medium",
            source="JPJ vehicle registration format",
        ),
    ),
    literals=(
        LiteralSpec(
            "MY_RELIGION",
            ("Islam", "Muslim", "Christian", "Catholic", "Buddhist", "Hindu", "Sikh", "Taoist",
             "Jewish", "atheist", "murtad", "convert to islam", "convert to christianity", "syariah", "church", "mosque", "surau",
             "kuil", "tokong"),
            context=("religion", "agama", "faith", "belief"),
        ),
        LiteralSpec(
            "MY_POLITICAL_OPINION",
            ("UMNO", "MCA", "MIC", "DAP", "PKR", "PAS", "Bersatu", "Amanah", "Pejuang",
             "Barisan Nasional", "Pakatan Harapan", "Perikatan Nasional", "GPS", "GRS",
             "political party", "parti politik"),
            context=("politic", "party", "vote", "election", "pilihan raya"),
            # A bare three-letter acronym is also an everyday acronym ("MCA",
            # "PAS", "MIC"). Require a political word nearby before flagging it.
            base_score=0.42,
        ),
        LiteralSpec(
            "MY_HEALTH_INFO",
            ("diabetes", "hypertension", "HIV", "AIDS", "cancer", "depression", "anxiety",
             "bipolar", "schizophrenia", "pregnant", "pregnancy", "diagnosis", "medication",
             "chemotherapy", "dialysis", "mental illness", "disability", "OKU", "autism",
             "thalassemia", "hepatitis",
             # Malay clinical terms, as written in case notes
             "kencing manis", "darah tinggi", "penyakit jantung", "masalah jantung",
             "sakit jantung", "kanser", "strok", "buah pinggang", "sakit buah pinggang",
             "asma", "sawan", "hepatitis", "batuk kering", "demam kuning", "sakit jiwa",
             "kemurungan", "mengandung", "hamil", "keguguran", "migrain", "gout",
             "kolesterol", "dialisis", "pembedahan", "kemoterapi", "radioterapi",
             # English terms a Malaysian clinic would also use
             "diabetes", "hypertension", "heart disease", "kidney failure", "cancer",
             "stroke", "epilepsy", "tuberculosis", "depression", "pregnancy",
             "miscarriage", "mental illness", "dialysis", "chemotherapy", "surgery",
             "denggi", "demam denggi", "dengue", "dengue fever", "demam panas", "demam",
             "asthma", "diabetic", "tonsil", "sakit kepala", "sakit belakang",
             "alahan", "alahan kacang", "fisioterapi", "cedera", "medical leave",
             "cuti sakit", "mc panjang"),

            context=("health", "medical", "doctor", "hospital", "clinic", "sakit", "ubat"),
            base_score=0.60,
        ),
        LiteralSpec(
            "MY_CRIMINAL_OFFENCE",
            ("convicted", "charged in court", "arrested", "criminal record", "jailed", "prison",
             "mahkamah", "sabitan", "didakwa", "ditangkap", "kes jenayah"),
            context=("court", "police", "offence", "crime", "jenayah"),
            base_score=0.60,
        ),
    ),
)


# --------------------------------------------------------------------------- #
# Singapore - PDPA 2012
# --------------------------------------------------------------------------- #
SINGAPORE = CountryPack(
    code="SG",
    name="Singapore",
    law="Personal Data Protection Act 2012",
    entities=(
        EntitySpec(
            "SG_NRIC_FIN",
            r"\b[STFGM]\d{7}[A-Z]\b",
            validators.sg_nric,
            ("nric", "fin", "ic", "identity card"),
            0.70,
            0.28,
            flags=re.IGNORECASE,
            source="ICA NRIC/FIN mod-11 checksum",
        ),
        EntitySpec(
            "SG_PHONE",
            r"(?<![\d+])(?:\+?65)?[\s\-]?[689]\d{3}[\s\-]?\d{4}(?!\d)",
            None,
            ("phone", "mobile", "contact", "whatsapp"),
            0.50,
            0.38,
            "contact",
            "medium",
            source="IMDA 8-digit numbering plan",
        ),
        EntitySpec(
            "SG_POSTCODE",
            r"(?<!\d)\d{6}(?!\d)",
            None,
            ("postcode", "postal code", "singapore"),
            0.20,
            0.60,
            "contact",
            "low",
            source="SingPost 6-digit postcode",
        ),
    ),
)


# --------------------------------------------------------------------------- #
# Indonesia - PDP Law 27/2022
# --------------------------------------------------------------------------- #
INDONESIA = CountryPack(
    code="ID",
    name="Indonesia",
    law="Law No. 27 of 2022 on Personal Data Protection",
    entities=(
        EntitySpec(
            "ID_NIK",
            r"(?<!\d)\d{16}(?!\d)",
            validators.id_nik,
            ("nik", "ktp", "e-ktp", "identity", "kartu tanda"),
            0.62,
            0.34,
            source="Dukcapil NIK: province+regency+district+DDMMYY+serial",
        ),
        EntitySpec(
            "ID_NPWP",
            r"\b\d{2}\.\d{3}\.\d{3}\.\d-\d{3}\.\d{3}\b",
            None,
            ("npwp", "tax", "pajak"),
            0.72,
            0.25,
            "financial",
            "high",
            source="DJP NPWP 15-digit format",
        ),
        EntitySpec(
            "ID_PHONE",
            r"(?<![\d+])(?:\+?62|0)8\d{8,11}(?!\d)",
            None,
            ("phone", "hp", "whatsapp", "telepon"),
            0.62,
            0.30,
            "contact",
            "medium",
            source="Indonesian mobile: 08xx",
        ),
        EntitySpec(
            "ID_BPJS",
            r"(?<!\d)\d{13}(?!\d)",
            None,
            ("bpjs", "kesehatan", "ketenagakerjaan", "jkn"),
            0.28,
            0.60,
            "financial",
            "high",
            source="BPJS 13-digit member number (context required)",
        ),
    ),
)


# --------------------------------------------------------------------------- #
# Thailand - PDPA B.E. 2562 (2019)
# --------------------------------------------------------------------------- #
THAILAND = CountryPack(
    code="TH",
    name="Thailand",
    law="Personal Data Protection Act B.E. 2562 (2019)",
    entities=(
        EntitySpec(
            "TH_NATIONAL_ID",
            r"(?<!\d)\d{13}(?!\d)",
            validators.th_id,
            ("national id", "citizen id", "id card", "บัตรประชาชน", "เลขประจำตัว"),
            0.66,
            0.30,
            source="Thai 13-digit national ID mod-11 checksum",
        ),
        EntitySpec(
            "TH_PHONE",
            r"(?<![\d+])(?:\+?66|0)[689]\d{8}(?!\d)",
            None,
            ("phone", "mobile", "โทร"),
            0.58,
            0.30,
            "contact",
            "medium",
            source="Thai mobile ranges 06/08/09",
        ),
    ),
)


# --------------------------------------------------------------------------- #
# Philippines - Data Privacy Act 2012
# --------------------------------------------------------------------------- #
PHILIPPINES = CountryPack(
    code="PH",
    name="Philippines",
    law="Data Privacy Act of 2012 (RA 10173)",
    entities=(
        EntitySpec(
            "PH_PHILSYS",
            r"(?<!\d)\d{4}[\s\-]?\d{4}[\s\-]?\d{4}[\s\-]?\d{4}(?!\d)",
            None,
            ("philsys", "phil id", "psn", "national id"),
            0.30,
            0.60,
            source="PhilSys 16-digit PCN (context required; no public checksum)",
        ),
        EntitySpec(
            "PH_TIN",
            r"\b\d{3}-\d{3}-\d{3}(?:-\d{3,5})?\b",
            None,
            ("tin", "bir", "tax"),
            0.55,
            0.35,
            "financial",
            "high",
            source="BIR TIN 3-3-3(-3/5)",
        ),
        EntitySpec(
            "PH_PHONE",
            r"(?<![\d+])(?:\+?63|0)9\d{9}(?!\d)",
            None,
            ("phone", "mobile", "cellphone"),
            0.60,
            0.30,
            "contact",
            "medium",
            source="Philippine mobile: 09xx",
        ),
    ),
)


# --------------------------------------------------------------------------- #
# India - DPDP Act 2023
# --------------------------------------------------------------------------- #
INDIA = CountryPack(
    code="IN",
    name="India",
    law="Digital Personal Data Protection Act 2023",
    entities=(
        EntitySpec(
            "IN_AADHAAR",
            r"(?<!\d)\d{4}[\s\-]?\d{4}[\s\-]?\d{4}(?!\d)",
            validators.in_aadhaar,
            ("aadhaar", "aadhar", "uid", "uidai"),
            0.70,
            0.28,
            source="UIDAI Aadhaar: 12 digits + Verhoeff",
        ),
        EntitySpec(
            "IN_PAN",
            r"\b[A-Z]{5}\d{4}[A-Z]\b",
            validators.in_pan,
            ("pan", "income tax", "permanent account"),
            0.74,
            0.24,
            "financial",
            "high",
            source="CBDT PAN: AAAAA9999A",
        ),
        EntitySpec(
            "IN_PHONE",
            r"(?<![\d+])(?:\+?91)?[\s\-]?[6-9]\d{9}(?!\d)",
            None,
            ("phone", "mobile", "whatsapp"),
            0.42,
            0.42,
            "contact",
            "medium",
            source="Indian mobile: 10 digits starting 6-9",
        ),
    ),
)


# --------------------------------------------------------------------------- #
# United States
# --------------------------------------------------------------------------- #
UNITED_STATES = CountryPack(
    code="US",
    name="United States",
    law="Sectoral federal and state privacy law",
    entities=(
        EntitySpec(
            "US_SSN",
            r"\b\d{3}-\d{2}-\d{4}\b",
            validators.us_ssn,
            ("ssn", "social security", "taxpayer"),
            0.80,
            0.18,
            source="SSA SSN with area/group/serial exclusions",
        ),
        EntitySpec(
            "US_SSN",
            r"(?<!\d)\d{9}(?!\d)",
            validators.us_ssn,
            ("ssn", "social security"),
            0.28,
            0.60,
            source="SSA SSN without separators (context required)",
        ),
        EntitySpec(
            "US_ITIN",
            r"\b9\d{2}-[78]\d-\d{4}\b",
            None,
            ("itin", "tax id", "irs"),
            0.75,
            0.20,
            "financial",
            "high",
            source="IRS ITIN 9xx-7x/8x/9x-xxxx",
        ),
        EntitySpec(
            "US_EIN",
            r"\b\d{2}-\d{7}\b",
            validators.us_ein,
            ("ein", "employer identification", "irs"),
            0.45,
            0.40,
            "financial",
            "medium",
            source="IRS EIN prefix set",
        ),
        EntitySpec(
            "US_ROUTING",
            r"(?<!\d)\d{9}(?!\d)",
            validators.us_routing,
            ("routing", "aba", "bank routing"),
            0.30,
            0.55,
            "financial",
            "high",
            source="ABA routing checksum 3-7-1",
        ),
    ),
)


# --------------------------------------------------------------------------- #
# United Kingdom - UK GDPR / DPA 2018
# --------------------------------------------------------------------------- #
UNITED_KINGDOM = CountryPack(
    code="GB",
    name="United Kingdom",
    law="UK GDPR and Data Protection Act 2018",
    entities=(
        EntitySpec(
            "UK_NINO",
            r"\b[A-Z]{2}\s?\d{2}\s?\d{2}\s?\d{2}\s?[A-D]\b",
            validators.uk_nino,
            ("nino", "national insurance", "ni number"),
            0.78,
            0.20,
            source="HMRC NINO format with prefix exclusions",
        ),
        EntitySpec(
            "UK_NHS_NUMBER",
            r"\b\d{3}\s?\d{3}\s?\d{4}\b",
            validators.nhs_number,
            ("nhs", "nhs number", "patient"),
            0.45,
            0.45,
            source="NHS number mod-11",
        ),
        EntitySpec(
            "UK_UTR",
            r"(?<!\d)\d{10}(?!\d)",
            validators.uk_utr,
            ("utr", "unique taxpayer", "self assessment"),
            0.30,
            0.55,
            "financial",
            "high",
            source="HMRC UTR mod-11",
        ),
        EntitySpec(
            "UK_SORT_CODE",
            r"\b\d{2}-\d{2}-\d{2}\b",
            None,
            ("sort code", "account", "bank"),
            0.35,
            0.50,
            "financial",
            "high",
            source="UK sort code 6 digits",
        ),
        EntitySpec(
            "UK_PHONE",
            r"(?<![\d+])(?:\+?44|0)7\d{3}[\s\-]?\d{6}(?!\d)",
            None,
            ("phone", "mobile", "whatsapp"),
            0.62,
            0.28,
            "contact",
            "medium",
            source="UK mobile 07xxx",
        ),
    ),
)


# --------------------------------------------------------------------------- #
# European Union (core member-state tax identifiers)
# --------------------------------------------------------------------------- #
EUROPEAN_UNION = CountryPack(
    code="EU",
    name="European Union",
    law="GDPR (Regulation 2016/679)",
    entities=(
        EntitySpec("DE_VAT", r"\bDE\d{9}\b", None, ("vat", "ust", "tax"), 0.55, 0.35, "financial", "medium",
                   source="German USt-IdNr."),
        EntitySpec("FR_VAT", r"\bFR[A-Z0-9]{2}\d{9}\b", None, ("vat", "tva", "tax"), 0.55, 0.35,
                   "financial", "medium", source="French TVA"),
        EntitySpec("NL_VAT", r"\bNL\d{9}B\d{2}\b", None, ("vat", "btw", "tax"), 0.55, 0.35,
                   "financial", "medium", source="Dutch BTW"),
        EntitySpec("ES_NIF", r"\b\d{8}[A-Z]\b", None, ("nif", "nie", "dni", "tax"), 0.30, 0.55,
                   "national_id", "high", source="Spanish NIF/NIE"),
        EntitySpec("IT_FISCAL_CODE", r"\b[A-Z]{6}\d{2}[A-EHLMPRST]\d{2}[A-Z]\d{3}[A-Z]\b", None,
                   ("codice fiscale", "fiscal code", "cf"), 0.60, 0.30, "national_id", "high",
                   source="Italian codice fiscale"),
    ),
)


# --------------------------------------------------------------------------- #
# Australia - Privacy Act 1988
# --------------------------------------------------------------------------- #
AUSTRALIA = CountryPack(
    code="AU",
    name="Australia",
    law="Privacy Act 1988 (Cth)",
    entities=(
        EntitySpec(
            "AU_TFN",
            r"\b\d{3}\s?\d{3}\s?\d{3}\b",
            validators.au_tfn,
            ("tfn", "tax file number"),
            0.30,
            0.55,
            "financial",
            "high",
            source="ATO TFN mod-11",
        ),
        EntitySpec(
            "AU_ABN",
            r"\b\d{2}\s?\d{3}\s?\d{3}\s?\d{3}\b",
            validators.au_abn,
            ("abn", "business number"),
            0.32,
            0.55,
            "financial",
            "medium",
            source="ABR ABN mod-89",
        ),
        EntitySpec(
            "AU_MEDICARE",
            r"\b\d{4}\s?\d{5}\s?\d{1}\b",
            validators.au_medicare,
            ("medicare", "health"),
            0.30,
            0.55,
            "health",
            "high",
            source="Services Australia Medicare check digit",
        ),
        EntitySpec(
            "AU_PHONE",
            r"(?<![\d+])(?:\+?61|0)4\d{2}[\s\-]?\d{3}[\s\-]?\d{3}(?!\d)",
            None,
            ("phone", "mobile", "whatsapp"),
            0.62,
            0.28,
            "contact",
            "medium",
            source="Australian mobile 04xx",
        ),
    ),
)


PACKS: dict[str, CountryPack] = {
    p.code: p
    for p in (
        MALAYSIA,
        SINGAPORE,
        INDONESIA,
        THAILAND,
        PHILIPPINES,
        INDIA,
        UNITED_STATES,
        UNITED_KINGDOM,
        EUROPEAN_UNION,
        AUSTRALIA,
    )
}

COUNTRY_ALIASES = {
    "MALAYSIA": "MY",
    "SINGAPORE": "SG",
    "INDONESIA": "ID",
    "THAILAND": "TH",
    "PHILIPPINES": "PH",
    "INDIA": "IN",
    "USA": "US",
    "UNITED STATES": "US",
    "UK": "GB",
    "UNITED KINGDOM": "GB",
    "BRITAIN": "GB",
    "EU": "EU",
    "AUSTRALIA": "AU",
}


def normalise_countries(codes: Sequence[str] | str | None) -> list[str]:
    """Accept ``["MY","SG"]``, ``"MY,SG"`` or ``["all"]``."""
    if codes is None:
        return ["MY"]
    if isinstance(codes, str):
        items = [c.strip() for c in codes.replace(";", ",").split(",") if c.strip()]
    else:
        items = [str(c).strip() for c in codes if str(c).strip()]
    out: list[str] = []
    for item in items:
        key = item.upper()
        if key in ("ALL", "*"):
            return list(PACKS)
        code = COUNTRY_ALIASES.get(key, key)
        if code not in PACKS:
            raise ValueError(f"unknown country pack {item!r}; available: {', '.join(sorted(PACKS))}")
        if code not in out:
            out.append(code)
    return out or ["MY"]


def build_recognizers(pack: CountryPack, *, include_literals: bool = True) -> list[Recognizer]:
    out: list[Recognizer] = []
    for spec in pack.entities:
        if pack.code == "MY" and spec.entity_type in {"MY_NRIC", "MY_PHONE", "MY_SSM"}:
            out.append(MalaysiaRecognizer(spec.entity_type))
            continue
        out.append(
            RegexRecognizer(
                spec.pattern,
                entity_type=spec.entity_type,
                country=pack.code,
                category=spec.category,
                sensitivity=spec.sensitivity,
                base_score=spec.base_score,
                validator=spec.validator,
                context=spec.context,
                context_boost=spec.context_boost,
                group=spec.group,
                flags=spec.flags,
                name=f"{pack.code.lower()}_{spec.entity_type.lower()}",
            )
        )
    if include_literals:
        for literal in pack.literals:
            out.append(
                LiteralRecognizer(
                    literal.terms,
                    entity_type=literal.entity_type,
                    country=pack.code,
                    category=literal.category,
                    sensitivity=literal.sensitivity,
                    base_score=literal.base_score,
                    context=literal.context,
                    name=f"{pack.code.lower()}_{literal.entity_type.lower()}",
                )
            )
    return out
