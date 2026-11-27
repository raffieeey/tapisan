# Country packs

Malaysia is the primary pack and the only pack covered by the public benchmark described in [evaluation](EVALUATION.md). The other packs are experimental and have smaller regression coverage. A match is a detection candidate, not proof of issuance or ownership. A valid-looking number can also be an unrelated reference.

The pack definitions live in `src/tapisan/analyzer/countries.py`. Regex shape, validation and nearby context determine whether a candidate reaches the configured threshold. Some formats have only a weak public basis; no pack queries an issuing registry.

## Malaysia

| Entity | Detector scope | Limit |
|---|---|---|
| `MY_NRIC` | Date and JPN place-code structure, with formatted and compact forms | No check digit or issuance check; compact references can be false positives. |
| `MY_SSM` | Current 12-digit year/type/sequence format and the legacy company and LLP formats | Structural checks and context only; legacy ROB coverage is limited. |
| `MY_PHONE` | Mobile, fixed-line and 015 numbers, including international forms | Length and prefix checks do not establish allocation or connectivity. |
| `MY_PASSPORT` | `A`, `H` or `K` followed by eight digits | Narrow pattern and context; no registry check. |
| `MY_BANK_ACCOUNT` | Context-gated 10 to 17 digits, single spaces or hyphens allowed | Bank formats vary; no national validation. |
| `MY_EPF` | Context-gated eight-digit pattern | Convention is unverified and may not cover legacy formats. |
| `MY_TIN` | Context-gated prefix and digit patterns | Format only. |
| `MY_POSTCODE` | Context-gated five-digit postcode pattern | A postcode does not identify a person on its own. |
| `MY_VEHICLE_PLATE` | Context-gated letter and digit pattern | Format only. |
| `MY_RELIGION`, `MY_POLITICAL_OPINION`, `MY_HEALTH_INFO`, `MY_CRIMINAL_OFFENCE` | Literal word lists | Mentions can refer to no person; paraphrases and unfamiliar terms can be missed. |

The Malaysian NRIC, SSM and phone recognizers accept some line breaks and bounded OCR-like substitutions when context permits. This processes text, not images. The challenge results show that many such cases are missed. Sensitive-attribute dictionaries can be disabled with `Policy.pdpa_sensitive`.

`PHONE_NUMBER` acts as a parent policy label for country-specific phone labels. A type-specific operator takes precedence. A query restricted to `PHONE_NUMBER` returns that generic label for Malaysian phone detections.

## Other experimental packs

| Pack | Entity types | Checks and limits |
|---|---|---|
| Singapore (`SG`) | `SG_NRIC_FIN`, `SG_PHONE`, `SG_POSTCODE` | NRIC/FIN check letter; other entries use format and context. |
| Indonesia (`ID`) | `ID_NIK`, `ID_NPWP`, `ID_BPJS`, `ID_PHONE` | NIK checks province and date structure; BPJS format is unverified. |
| Thailand (`TH`) | `TH_NATIONAL_ID`, `TH_PHONE` | National ID checksum and phone format. |
| Philippines (`PH`) | `PH_PHILSYS`, `PH_TIN`, `PH_PHONE` | Format and context; no registry validation. |
| India (`IN`) | `IN_AADHAAR`, `IN_PAN`, `IN_PHONE` | Aadhaar Verhoeff checksum and PAN structure. |
| United States (`US`) | `US_SSN`, `US_ITIN`, `US_EIN`, `US_ROUTING` | Structural restrictions and routing checksum. |
| United Kingdom (`GB`) | `UK_NINO`, `UK_NHS_NUMBER`, `UK_UTR`, `UK_SORT_CODE`, `UK_PHONE` | NINO prefix rules, NHS and UTR mod-11 check digits, and context. |
| European Union (`EU`) | `DE_VAT`, `FR_VAT`, `NL_VAT`, `ES_NIF`, `IT_FISCAL_CODE` | Format rules; VAT treatment differs between countries. |
| Australia (`AU`) | `AU_TFN`, `AU_ABN`, `AU_MEDICARE`, `AU_PHONE` | TFN, ABN and Medicare checksums; phone format. |

Generic recognizers include email, international telephone numbers, payment cards, IBAN, IP addresses, names with a title or label, addresses, and credential patterns. They are not a general named-entity recognition system. SST registration numbers and biometric templates have no dedicated detector.

The [references](REFERENCES.md) list public format sources. Validator tests in `tests/unit/test_validators.py` cover examples for each format, not every valid variant.
