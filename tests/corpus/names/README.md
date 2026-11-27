# Synthetic Malaysian names benchmark

## Purpose

Person-name detection is the weakest part of TAPISAN. This corpus exists so that
weakness has a number, and so a change to the person recognizers can be judged
before and after. It is a stress suite, not an estimate of real-world accuracy.

Every value is invented from fixed pools of common Malaysian given names and
surnames. No case describes a real person, and no value came from a customer
record, a dataset of real people or a scrape of contact data. Do not search the
names or infer anything about whether a name belongs to anyone.

## Construction

`generate.py` is standard-library only and deterministic: fixed pools, fixed
templates, no randomness and no network. Running it rewrites `names.jsonl`
byte-for-byte. `names.jsonl` is the frozen copy that is scored, and `SHA256SUMS`
pins it.

Each line is `{"id", "group", "text", "spans"}`. A span is
`{"entity_type", "start", "end"}`, with start inclusive and end exclusive, counted
in Python code points of the decoded text. Only `PERSON` appears as a positive
label; other personal data in the same sentence (an NRIC, an account number) is
left unlabelled and is ignored by the scorer.

## Label policy

A `PERSON` span covers the personal name as written:

- Patronymic connectors stay inside: `Ahmad bin Ali`, `Nur Aisyah binti Hassan`,
  `Kumar a/l Subramaniam`, `Jimmy anak Liang`.
- Royal and family prefixes stay inside: `Tengku Zafrul`, `Syed Mokhzani`.
- Rank and respect honorifics stay outside: `Tan Sri`, `Datuk Seri`, `Dato\'`,
  `Datin`, `Tun`, `Haji`, `Dr`, `Prof Dr`, `Encik`, `Puan`, `Tuan`, `Cik`.
  `Tan Sri Muhyiddin` labels `Muhyiddin`. This matches the seed corpus, where
  `Encik Ahmad bin Ali` labels `Ahmad bin Ali`.
- A single given name addressed to a person counts: `Hi Aisyah`.
- Lower-case chat text counts: `tolong check dgn ahmad`.
- Not personal data: streets, buildings and places named after people
  (`Jalan Tun Razak`, `Kompleks Siti Khadijah`), organisations (`Lim & Tan
  Holdings`, `Ahmad Zaki Resources`), ordinary words that look like surnames
  (`tan leather`, `lim x`), and code identifiers (`ahmad_service`, `class SitiConfig`).

## Groups

| Group | Cases | What it exercises |
|---|---:|---|
| `malay-patronymic` | 36 | `bin`, `binti`, `bte`, `bt.`, `b.` with Malay given and father names |
| `malay-prefix` | 26 | `Muhammad`, `Mohd`, `Nur`, `Nurul`, `Siti`, `Wan`, `Nik`, `Che`, `Megat`, `Puteri` |
| `honorific` | 108 | 20 rank prefixes, stacked ranks, royal prefixes that belong to the name |
| `chinese` | 72 | surname-first, Western given plus Chinese surname, all caps |
| `indian` | 57 | `a/l`, `a/p`, `s/o`, `d/o`, single name in context |
| `east-malaysian` | 36 | `anak`, `ak` |
| `greeting` | 52 | addressing a person: `Hi`, `Dear`, `Hai`, `Salam`, `Assalamualaikum`, `Tuan`, `Puan` |
| `lowercase` | 30 | chat style, no capitals |
| `english` | 25 | plain sentences and an email signature |
| `malay` | 30 | Malay sentences |
| `manglish` | 34 | mixed Malay and English |
| `negative-place` | 32 | streets, buildings and places named after people |
| `negative-org` | 29 | companies that contain person-like names |
| `negative-word` | 25 | ordinary words and short forms that look like surnames |
| `negative-code` | 46 | identifiers, imports, commands and stack traces |

Positive groups total 506 cases, negative groups 132.

## Scoring

`bench/run_names.py` reports precision, recall and F1 per group and overall,
scored on `PERSON` only:

- Default is exact matching: entity type, start and end must all match, the same
  rule the Malaysian identifier challenge uses.
- `--overlap` accepts any overlapping span. That is the practical question for
  redaction coverage, and it scores higher than exact matching because a
  partially bounded name still gets replaced.
- In a negative case, any `PERSON` prediction counts as one false positive.

Scores from the two matching rules are not comparable, and neither is
comparable to the MyPII-Bench numbers, which score identifiers.

## Limits

- The templates repeat. Class balance and phrasing are artificial, and a change
  that only fits these templates will not generalise.
- Names come from short hand-compiled lists of common Malaysian given names and
  surnames. Rare, foreign, transliterated and misspelled names are not covered.
- Exact matching punishes a detector that protects the name but bounds it
  differently from the label policy (for example including the honorific). Read
  the exact and overlap numbers together.
- This corpus says nothing about how often names appear in real agent traffic.

## Reproduce

From the repository root:

```bash
python tests/corpus/names/generate.py        # regenerate names.jsonl
(cd tests/corpus/names && sha256sum -c SHA256SUMS)   # confirm the frozen copy
python bench/run_names.py                    # exact matching
python bench/run_names.py --overlap          # coverage matching
```
