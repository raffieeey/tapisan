# Evaluation

TAPISAN is a beta text detector. These measurements cover labelled synthetic text, not the probability that an agent request will leak personal data. The corpora are small or public regression sets and do not establish real-world accuracy.

## Scoring

Precision is TP / (TP + FP), recall is TP / (TP + FN), and F1 is their harmonic mean. A false positive is an unmatched prediction; a false negative is an unmatched gold span. The leak rate in `bench/run.py` is FN / gold spans, not a measurement of provider disclosure.

MyPII-Bench and the Malaysian challenge require an exact match of entity type, start and end offsets. They use the MY locale, a threshold of 0.5, and count generic `PHONE_NUMBER` predictions as `MY_PHONE`. The seed and holdout runner instead requires matching type and any overlap with the gold literal. Do not compare scores across these methods as though they were equivalent.

## MyPII-Bench

[MyPII-Bench](https://github.com/sasateguh/mypii) is by Aiman Malib / Sasa Teguh. Its dataset is licensed CC-BY-4.0. This comparison scores only `MY_NRIC`, `MY_PHONE` and `MY_SSM`, not names. Each public synthetic test split contains 1,000 documents. These splits are regression evidence, not fresh holdouts.

| Split | TP | FP | FN | Precision | Recall | F1 | MyPII v2 reference F1 |
|---|---:|---:|---:|---:|---:|---:|---:|
| `ujian` | 971 | 4 | 78 | 0.99590 | 0.92564 | 0.95949 | 0.868 |
| `ujian2` | 776 | 75 | 45 | 0.91187 | 0.94519 | 0.92823 | 0.940 |
| `ujian3` | 875 | 123 | 10 | 0.87675 | 0.98870 | 0.92937 | 0.980 |
| Micro, 3,000 documents and 2,755 gold spans | 2622 | 202 | 133 | 0.92847 | 0.95172 | 0.93995 | not measured |

| Split | Entity | TP | FP | FN | F1 |
|---|---|---:|---:|---:|---:|
| `ujian` | `MY_NRIC` | 374 | 4 | 0 | 0.9947 |
| `ujian` | `MY_PHONE` | 451 | 0 | 0 | 1.0000 |
| `ujian` | `MY_SSM` | 146 | 0 | 78 | 0.7892 |
| `ujian2` | `MY_NRIC` | 280 | 2 | 2 | 0.9929 |
| `ujian2` | `MY_PHONE` | 337 | 0 | 4 | 0.9941 |
| `ujian2` | `MY_SSM` | 159 | 73 | 39 | 0.7395 |
| `ujian3` | `MY_NRIC` | 213 | 95 | 0 | 0.8177 |
| `ujian3` | `MY_PHONE` | 392 | 1 | 9 | 0.9874 |
| `ujian3` | `MY_SSM` | 270 | 27 | 1 | 0.9507 |

Each entity row is taken from the same run as the split totals above and sums to them (`bench/compare_mypii.py`, `results.json`, `by_entity`). The MyPII v2 reference was measured at external revision `415780e5ef0e2bbf8990f0004c39a24cf1361696` and was not rerun for this result. TAPISAN scores higher on `ujian` and lower on `ujian2` and `ujian3`. These results do not establish overall superiority or statistical significance.

## Malaysian synthetic challenge

The [challenge](../tests/corpus/malaysia_challenge/README.md) contains 227 documents and 172 gold spans. Its deterministic templates stress specific formats and contexts. The scoring policy deliberately treats some identifier-shaped references as negatives.

| TP | FP | FN | Precision | Recall | F1 |
|---:|---:|---:|---:|---:|---:|
| 150 | 17 | 22 | 0.89820 | 0.87209 | 0.88496 |

| Group | Documents | Gold spans | TP | FP | FN |
|---|---:|---:|---:|---:|---:|
| `hard-negative` | 22 | 0 | 0 | 17 | 0 |
| `linebreak` | 8 | 8 | 3 | 0 | 5 |
| `multiple` | 2 | 6 | 6 | 0 | 0 |
| `nric-invalid` | 24 | 0 | 0 | 0 | 0 |
| `nric-leap` | 4 | 4 | 4 | 0 | 0 |
| `nric-place` | 63 | 63 | 63 | 0 | 0 |
| `ocr` | 12 | 12 | 0 | 0 | 12 |
| `phone-fixed` | 28 | 28 | 28 | 0 | 0 |
| `phone-invalid` | 7 | 0 | 0 | 0 | 0 |
| `phone-mobile` | 20 | 20 | 20 | 0 | 0 |
| `ssm-invalid` | 6 | 0 | 0 | 0 | 0 |
| `ssm-new` | 18 | 18 | 18 | 0 | 0 |
| `ssm-old-company` | 5 | 5 | 5 | 0 | 0 |
| `ssm-old-llp` | 3 | 3 | 3 | 0 | 0 |
| `ssm-old-rob` | 5 | 5 | 0 | 0 | 5 |

The full recorded result is in [challenge-current.json](../bench/results/challenge-current.json). Group counts with no gold spans do not have a meaningful recall.

## Malaysian names

Names are the hardest class for a rule-based detector, and they are what people
type most. [tests/corpus/names](../tests/corpus/names/README.md) is a synthetic
stress suite for them: 638 cases in 15 groups, generated deterministically from
hand-compiled pools of common Malaysian given names and surnames. No case
describes a real person.

Only `PERSON` is scored. Exact matching requires the same entity type, start and
end. Overlap matching accepts any overlapping span, which answers the question
that matters for redaction: did anything protect the name? Negatives count any
`PERSON` prediction as a false positive.

Version 1.1.0 used three narrow rules: a title prefix, a `bin`/`binti` pattern,
and a `name:` field. Version 1.2.0 replaces them with the recogniser in
`src/tapisan/analyzer/recognizers/person.py`, which adds stacked honorifics,
`a/l`/`a/p`/`s/o`/`d/o`/`anak`, Malay name prefixes, Chinese surname-first names,
Western given names with a Chinese surname, addressee cues and lower-case chat
names, with place, organisation and code guards.

| Group | Cases | 1.1.0 recall (exact) | 1.2.0 recall (exact) |
|---|---:|---:|---:|
| `malay-patronymic` | 36 | 0.889 | 1.000 |
| `malay-prefix` | 26 | 0.538 | 1.000 |
| `honorific` | 108 | 0.442 | 1.000 |
| `chinese` | 72 | 0.000 | 1.000 |
| `indian` | 57 | 0.000 | 1.000 |
| `east-malaysian` | 36 | 0.000 | 1.000 |
| `greeting` | 52 | 0.154 | 0.962 |
| `lowercase` | 30 | 0.000 | 0.700 |
| `english` | 25 | 0.000 | 1.000 |
| `malay` | 30 | 1.000 | 1.000 |
| `manglish` | 34 | 0.471 | 1.000 |

| Measure | 1.1.0 exact | 1.2.0 exact | 1.2.0 overlap |
|---|---:|---:|---:|
| Precision | 0.839 | 0.994 | 1.000 |
| Recall | 0.291 | 0.978 | 0.984 |
| F1 | 0.432 | 0.986 | 0.992 |
| Negative false positives | 12 of 132 (9.1%) | 0 of 132 | 0 of 132 |

Read the 1.2.0 numbers with care. The rules were written against this corpus, so
0.986 is an in-sample result, not a generalisation estimate. What the table does
establish is that the failure classes the 1.1.0 baseline exposed (Chinese,
Indian and East Malaysian names, honorific boundaries, addressee cues) are now
handled by explicit, auditable rules rather than missed.

### Current tree (1.4.6)

The person rules are unchanged since 1.4.5, where they were measured on held-out
data written independently of them.
Each held-out set was built the same way: names sampled from public name lists
with a fixed seed, sentence frames written without reference to the rules, and
labels fixed before scoring. Both sets are kept out of this repository, so the
rules cannot be tuned against them. Scoring uses the exact-span rule of
`bench/run_names.py`.

Held-out set A has 573 cases (345 with names, 228 without) and 452 labelled
names. It was never seen while the rules were developed and was scored once.

| Version | Precision | Recall | Exact F1 (95% CI) | Cases without names that were flagged |
|---|---:|---:|---:|---:|
| 1.4.4 | 0.683 | 0.429 | 0.527 (0.480 to 0.573) | 31 of 228 |
| 1.4.5 | 0.925 | 0.679 | 0.783 (0.748 to 0.816) | 5 of 228 |

The difference in F1 is +0.255, with a 95% confidence interval of 0.213 to
0.297 (paired bootstrap over cases, 10,000 resamples).

Held-out set B is an earlier, separate set of 154 cases, also never used while
the rules were developed.

| Version | Precision | Recall | Exact F1 |
|---|---:|---:|---:|
| 1.4.4 | 0.680 | 0.430 | 0.527 |
| 1.4.5 | 0.783 | 0.684 | 0.730 |

Most of the gain comes from names that share a word with the
[name lists](NAMES.md). Counting names in set A individually:

| Names in set A | Count | Found by 1.4.4 | Found by 1.4.5 |
|---|---:|---:|---:|
| Share a word with the name lists | 322 | 148 (46%) | 252 (78%) |
| No word in any list | 130 | 46 (35%) | 58 (45%) |

A lone name with no cue, connector, honorific or list word is still missed.

The weakest groups in set A are Orang Ulu names (F1 0.25, 5 cases), Bajau
names (0.50, 6 cases) and Eurasian names (0.55, 6 cases). The samples are
small, so read these as notes on coverage rather than as estimates.

In-sample, the 638-case suite in `tests/corpus/names` stays at 1.000 exact F1
with no false positives on its 132 negative cases. The rules were developed
against it, so that shows they work as designed, not how well they generalise.

## Model backends (experimental)

The rules are zero-dependency, which is a design choice rather than a claim that
rules detect everything. To test the alternative, one pretrained model was
measured on the same names suite on the development laptop (Intel i5-5350U,
2 cores, no GPU).

Candidate: [okasi/gliner2-privacy-filter-pii-multi-onnx](https://huggingface.co/okasi/gliner2-privacy-filter-pii-multi-onnx),
the q8 ONNX export of [fastino/gliner2-privacy-filter-PII-multi](https://huggingface.co/fastino/gliner2-privacy-filter-pii-multi)
(Apache-2.0, 538 MB). Its card reports 704 ms mean per document on its test CPU.

| Measure | Rules (1.2.0) | GLiNER2 PII q8 |
|---|---:|---:|
| Names suite exact F1 | 0.986 | 0.757 |
| Precision | 0.994 | 0.745 |
| Recall | 0.978 | 0.769 |
| Negative cases with a false positive | 0 of 132 | 89 of 132 (67%) |
| Latency p50 at 50 characters | 0.8 ms | 335 ms |
| Latency p50 at 500 characters | 7 ms | 894 ms |
| Latency p95 at 500 characters | 7.9 ms | 942 ms |
| Peak memory | negligible | 908 MB to 1.07 GB |
| Install size | none | 1.1 GB environment plus 538 MB model |

Per group, the model handles unseen-shaped names well: `chinese` recall 0.917,
`east-malaysian` 0.944, `greeting` 0.942, `manglish` 0.912, and 1.000 on
`english`, `malay`, `lowercase` and `malay-patronymic`. It scores 0.632 on
`indian` and 0.250 on `honorific`, where it puts honorifics inside the span.

What disqualifies it here is over-redaction: it fires on 29 of 29 organisation
negatives, 31 of 46 code negatives, 15 of 32 place negatives and 14 of 25
ordinary-word negatives. For an agent proxy, redacting `Maybank`, a stack trace
or `tan leather` is a worse failure than missing a name, because it breaks the
task while adding no privacy.

On this machine it is also roughly 100 times slower than the rules and needs
about 1 GB of memory, which is a third of the laptop's RAM.

The model was then measured again the way a component would actually be used:
its spans passed through the same guards the rules use (place words,
organisation words, identifier characters) and swept across thresholds. Guards
halve the false positives and no threshold comes close to the rules:

| Configuration | Precision | Recall | F1 | Negative cases with a hit |
|---|---:|---:|---:|---:|
| Model, raw output at 0.50 | 0.745 | 0.769 | 0.757 | 89 of 132 |
| Model plus guards at 0.50 | 0.745 | 0.769 | 0.757 | 47 of 132 |
| Model plus guards at 0.90 | 0.783 | 0.735 | 0.758 | 11 of 132 |
| Model plus guards at 0.95 | 0.815 | 0.698 | 0.752 | 5 of 132 |
| Rules (1.2.0) | 0.994 | 0.978 | 0.986 | 0 of 132 |

### Combining the two (union, intersection, stacked score)

If the model and the rules made different mistakes, combining them would help.
They do not, on this suite. A name is redacted if either detector finds it
(union), only if both agree (intersection), or by a stacked logistic regression
over the rule score and the model score per candidate.

| Configuration | Precision | Recall | F1 | Negative cases with a hit |
|---|---:|---:|---:|---:|
| Rules only | 0.994 | 0.978 | **0.986** | 0 of 132 |
| Union with the model at 0.95 | 0.858 | **0.994** | 0.921 | 5 of 132 |
| Intersection with the model at 0.95 | **1.000** | 0.682 | 0.811 | 0 of 132 |
| Stacked score, 5-fold CV | 0.994 | 0.978 | **0.986** | 0 of 132 |

The union buys 1.6 points of recall and costs 13.6 points of precision plus five
negative cases. The intersection is perfect on precision and loses 30 points of
recall. The stacked scorer converges on the rules exactly, which is the data
saying the model deserves zero weight. Averaging also costs latency: it means
running the model on every request, 900 ms at 500 characters against 7 ms for
the rules.

### A learned scorer over rule candidates

MyPII-Bench takes a different shape: regex proposes candidates and a 266 KB
logistic regression scores the context. That shape was tested here as well, with
the same candidate patterns as the shipped recogniser and the guards removed, so
the classifier had to learn them. Features were character trigrams on both sides
of the candidate, the candidate shape, its token count, and the previous and
next words, trained in numpy with L2 regularisation.

| Setup | Precision | Recall | F1 | Negative cases with a hit |
|---|---:|---:|---:|---:|
| Rules | 0.994 | 0.978 | 0.986 | 0 of 132 |
| Learned scorer, 5-fold cross-validation | 0.994 | 0.962 | 0.978 | 1 of 132 |
| Learned scorer, one name family held out | 0.994 | 0.958 | 0.976 | 44 of 61 |

The learned scorer reproduces the detector but does not beat it. It does carry
recall to a name family it never saw (0.958), which is the case where gazetteers
and prefix lists are weakest. It fails to carry the negative guards to an unseen
family, which is what the hand-written place, organisation and code rules do
well.

Verdict: no model backend in 1.2.0.

Two limits on that verdict. The model was scored on the same synthetic suite the
rules were written against, so it is an in-sample comparison and it favours the
rules. And the run is not reproducible from this repository: there is no script
that downloads the model and repeats it, because the model needs a 1.1 GB
environment this project does not want to depend on. Treat the comparison as a
recorded experiment, not a benchmark you can re-run. The comparison is recorded because the
opposite claim is common. Two caveats: the rules lean on gazetteers and
name prefixes, so a name shape outside them can still be missed where a model
would generalise; and a hybrid that runs the model only on short user-typed text
at a high threshold, with rules winning conflicts, remains untested here.
`AnalyzerEngine(extra_recognizers=...)` is the hook for anyone who wants to try it.

## Identifier context model (opt-in)

The recognition rules score context with hand-written keywords. This is an
optional replacement: a small logistic regression per identifier entity that
judges the candidates the recognisers already produced. Weights are trained on
MyPII-Bench's training splits (`latih.jsonl`, `latih3.jsonl`) and evaluated on
its four public test splits, which the trainer never reads.

| Split | Rules (default) | Rules plus context model |
|---|---:|---:|
| `ujian` | 0.9595 | 0.9609 |
| `ujian2` | 0.9282 | 0.9527 |
| `ujian3` | 0.9294 | 0.9511 |
| `ujian4` | 0.9378 | 0.9518 |
| Micro F1, 4,000 documents and 3,446 gold spans | 0.9395 | 0.9545 |

| Configuration | TP | FP | FN | Precision | Recall |
|---|---:|---:|---:|---:|---:|
| Rules (default) | 3293 | 271 | 153 | 0.9240 | 0.9556 |
| Rules plus context model | 3292 | 160 | 154 | 0.9537 | 0.9553 |

The gain is precision: 111 false positives removed against one extra missed
gold span. Most of it is `MY_SSM` (46 false positives instead of 106) and
`MY_NRIC` (113 instead of 164). `bench/measure_context_model.py` reproduces the
table with the four dataset hashes pinned.

Two things bound this result. The test splits are public and were already used
during development, so treat the numbers as regression evidence, not a fresh
holdout. And 0.9545 is still below MyPII v2.1, which measured 0.9684 on the same
four splits in a local exact-span comparison: the model closes part of the gap,
not all of it.

The model is off by default. It is allowed to veto a number that passes the
NRIC structure check when the surrounding words look wrong, and in real text a
structurally valid NRIC in ordinary prose is more likely to be a real NRIC.
TAPISAN has refused since 1.1.0 to drop one because the context is thin, and
that remains the default: `Sila semak 850715143821` keeps its `MY_NRIC` span
with the model off. With the model on it is dropped, which is the trade the
opt-in asks for.

Versions 1.3.0 to 1.4.5 clamped this model shut without saying so. A candidate
scoring 0.85 or more on the recogniser, or passing its structure check with any
probability at all, was kept whatever the model said. That left the opt-in mode
changing two predictions in 3,000 documents (0.9400 to 0.9403) while the
documentation quoted 0.955. 1.4.6 removes both clamps. A candidate the text
itself labels (`IC:`, `No. KP:`, `SSM:`) is still never vetoed — the label is
explicit evidence, and MyPII v2.1 gives phrase context the same priority. Both
old clamps remain available as `strong_rule_score` and `structural_veto_floor`
for callers who want them.

Reproducing those numbers needs a local MyPII-Bench checkout, which CI does not
have, so they are not reproduced on every run. Train with
`python scripts/train_identifier_context.py --mypii-root /path/to/mypii`. The weights ship as
`src/tapisan/analyzer/models/identifier-context.json` (685 KB) and inference is
a dictionary lookup plus a dot product, so the core still runs on the standard
library alone. MyPII-Bench is CC-BY-4.0 and is credited in
[REFERENCES](REFERENCES.md).

## Seed and holdout regression sets

| Corpus | Cases | TP | FP | FN | Precision | Recall | F1 |
|---|---:|---:|---:|---:|---:|---:|---:|
| `tests/corpus/seed.jsonl` | 38 | 42 | 0 | 0 | 1.00 | 1.00 | 1.00 |
| `tests/corpus/holdout.jsonl` | 16 | 16 | 0 | 0 | 1.00 | 1.00 | 1.00 |

These are small regression checks. The holdout cases are no longer an unbiased holdout. Matching allows span overlap, so a partial match can score as correct.

## Known limitations

- `MY_SSM` misses 78 gold spans on `ujian` and makes 73 false positives on `ujian2`. `MY_NRIC` makes 95 false positives on `ujian3`.
- The challenge finds 17 hard-negative false positives, detects 3 of 8 linebreak spans and none of its 12 OCR spans. Legacy ROB cases are also missed.
- A person name with no cue word, connector, honorific or name-list word is still missed, in any casing. A named-entity recognition backend is the extension point for those names. TAPISAN does not ship one.
- Images in agent traffic are not OCR-scanned by the proxy. The separate image redactor depends on OCR quality.
- Residual-leak accounting is detector-relative: a re-scan cannot count a value the detector does not recognize.
- Person names: held-out exact F1 is 0.783 on 573 cases and 0.730 on 154 cases.
  The suite's 1.000 is in-sample and therefore not a generalisation estimate.
  Recall on names that share no word with the name lists is 45%. Lower-case
  names still need a cue word, and a name inside a file that reads as source is
  not detected.
- The code-context veto trades recall for not breaking code. Before it, the
  detector reported 51 `PERSON` spans across this repository's own `src/` and CI
  workflow; after it, zero, and a personal name inside a source file is also
  missed. That is the intended trade for a coding agent.
- A synthetic Responses stream delta may share `last + 1` with its closing event. A client resuming immediately after the delta can skip the closing or terminal event. Extra synthetic numbers after a non-terminal multi-part close can cause later upstream events to be skipped by resume or deduplication consumers.
- `restore_event()` delays queued closing events by one call. Callers must drain `flush()` or `finish()`. A dead Responses stream without a terminal event emits one delta numbered `last+1`; a later replay may reuse that number.

## Reproduce

From the repository root, run the small regression sets and tests:

```bash
python -m pytest -q
python bench/run.py
python bench/run.py --corpus tests/corpus/holdout.jsonl
python bench/run_names.py
python bench/run_names.py --overlap
```

Record the challenge with `python bench/record_challenge.py`. The integration test `tests/integration/test_published_challenge_metrics.py` checks the published counts against a recomputation.

For MyPII-Bench, supply local checkouts. The runner downloads nothing and writes results to the supplied output directory:

```bash
python bench/compare_mypii.py --mypii-root /path/to/mypii --baseline-root /path/to/other/tapisan --output results/
TAPISAN_CONTEXT_MODEL=1 python bench/compare_mypii.py --mypii-root /path/to/mypii --baseline-root /path/to/other/tapisan --output results-context/
python bench/measure_context_model.py --mypii-root /path/to/mypii
```

See [country packs](COUNTRY-PACKS.md) for detector scope and [threat model](THREAT-MODEL.md) for protection boundaries.
