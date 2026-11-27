# Synthetic Malaysian identifier challenge

## Purpose and construction

This is a deterministic, standard-library-only, template-generated synthetic stress suite based on public format descriptions in [sources-ledger.json](sources-ledger.json). It contains no names or actual case records. The values are invented programmatically and may coincidentally match an assigned identifier; no real person or entity is associated with any value. Do not call or search the invented numbers. Do not use the results to infer whether identifiers exist, are in use or are authentic.

`generate.py` produces `challenge.jsonl`, which contains 227 documents and 172 gold spans. Every JSON line has `id`, `text` and `spans`; negative cases have an empty `spans` list. Span types are `MY_NRIC`, `MY_PHONE` and `MY_SSM`. Start offsets are inclusive and end offsets are exclusive, counted in Python Unicode code points in decoded text. Internal punctuation, spaces and line breaks belong to the labelled span; surrounding context does not. `multiple` cases contain disjoint spans.

## Groups

| Group | Purpose |
|---|---|
| `nric-place`, `nric-leap` | Place codes and leap-date cases. |
| `nric-invalid` | Impossible dates and unlisted place codes. |
| `phone-mobile`, `phone-fixed` | Mobile and fixed-line formats. |
| `phone-invalid` | Invalid phone lengths. |
| `ssm-new`, `ssm-old-company`, `ssm-old-llp`, `ssm-old-rob` | Current and legacy registration formats. |
| `ssm-invalid` | Invalid type and year combinations. |
| `hard-negative` | Non-identity values such as model, version, invoice, account and tracking references. |
| `ocr`, `linebreak` | Simulated OCR substitutions and identifiers split across lines. |
| `multiple` | More than one labelled span in a document. |

## Label policy and limits

Labels describe entities in context rather than every matching number. Mock values explicitly identified as NRIC, phone, SSM or simulated OCR output are positive. Explicitly rejected mock values and specified reference numbers are negative, even where their shapes resemble identifiers. Another deployment may choose to mask a wider class of values.

NRIC positives use a valid Gregorian month and day, a two-digit year with a possible 1900s or 2000s century, and a JPN-listed place code. State code 82 means unknown; country codes 98 and 99 cover stateless or unspecified and other categories. The labels do not establish issuance, citizenship, gender or identity.

The phone cases cover common mobile and fixed-line forms. The suite excludes 015 because available descriptions distinguish subranges; this omission does not imply that a 015 number is invalid. Labels do not establish allocation, carrier or connectivity.

Current SSM cases use four-digit years, types 01 to 06 and six-digit sequences. Types 04 to 06 in this suite use 2013 or later; 2012 is not excluded by that test convention. Legacy company, business and LLP cases cover illustrative shapes only. Their suffix letters are invented placeholders, not validated check letters. The suite does not establish that a registration was issued.

The `ocr` group labels whole printed spans containing bounded uppercase O-for-0 or I-for-1 substitutions in explicitly marked simulated scans. The `linebreak` group includes the embedded newline in the span. Neither is image OCR. A system that normalizes text without mapping offsets back to the original can fail exact matching.

The templates, wording and class balance are artificial. This suite cannot estimate population accuracy or validate all document layouts. Rejection of the invalid examples is a test convention; a safety policy may intentionally detect invalid or partial values.

## Scoring

Check the bundle with `sha256sum -c SHA256SUMS`. Compare exact `(entity_type,start,end)` spans per case. A partial span or wrong type is not a match. Report precision, recall and F1 by entity and case group, plus false positives for negative cases. Report clean, OCR and linebreak cases separately. The [published result](../../../bench/results/challenge-current.json) includes counts by group.
