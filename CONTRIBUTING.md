# Contributing

Bug reports and pull requests are welcome. For anything that could expose
data, use the private route in [SECURITY.md](SECURITY.md) instead of an issue.

## Setup

```bash
python -m venv .venv && . .venv/bin/activate
pip install -e ".[dev]"
```

OCR tests need `tesseract` on your PATH and skip without it.

## Before you open a pull request

```bash
pytest -q
python -m ruff check src tests
python bench/run.py --min-f1 0.95
python bench/run.py --corpus tests/corpus/holdout.jsonl --min-f1 0.95
```

If you change anything the analyzer imports, the recorded challenge hashes go
stale and `tests/integration/test_published_challenge_metrics.py` fails. Re-run
`python bench/record_challenge.py` and commit the updated
`bench/results/challenge-current.json` together with your change, so the diff
shows whether the scores moved.

## Test data

Use synthetic values only. Identifiers in tests and corpora should be invented,
and real names, numbers or customer records do not belong in this repository.
A detector fix should come with a test that fails without it.

## Adding a country pack

Packs are data in `src/tapisan/analyzer/countries.py`. Each spec needs a
`source` note naming the format or checksum it follows, plus validator tests in
`tests/unit/test_validators.py`.
