# TAPISAN

[![ci](https://github.com/raffieeey/tapisan/actions/workflows/ci.yml/badge.svg)](https://github.com/raffieeey/tapisan/actions/workflows/ci.yml)

A local privacy filter for AI coding agents. *Tapisan* is Malay for "filter".

TAPISAN finds personal and sensitive data before a prompt leaves your machine,
swaps it for a stable placeholder, and puts the real value back when the model
answers, so what leaves your machine is the placeholder rather than the value.
Detection is not perfect: anything it fails to recognise goes out unchanged, and
the [limits](#limits) below say where that happens. It runs as a Python
library, a local proxy, and plugins for Hermes Agent, Claude Code and OpenAI
Codex CLI, with a small dashboard that counts what was stopped.

```
your prompt ──▶ TAPISAN ──▶ provider
   "Encik Ahmad, IC 900101-14-5567"
        │
        ├─ detects 2 entities
        ├─ sends  "Encik [[PERSON_7F3A]], IC [[MY_NRIC_C14A]]"
        └─ keeps  the mapping in a local vault

model answer ──▶ TAPISAN ──▶ you
   "[[PERSON_7F3A]]'s application is complete"
        │
        └─ restores "Ahmad's application is complete"
```

Status: beta. The detector is tested on labelled synthetic data and will miss
things. Use it as one layer of protection, not as the only control for
regulated data.

## How it differs from Presidio

Presidio is the reference here, and TAPISAN keeps its vocabulary on purpose
(analyzer, anonymizer, the `replace`/`mask`/`hash`/`encrypt` operators). The
differences come from what an agent needs:

| | Presidio | TAPISAN |
|---|---|---|
| Install weight | spaCy plus a ~560 MB model | no runtime dependencies, standard library only |
| Output | `<PERSON>`, so every person looks the same | stable pseudonyms per session, so the model can still tell entities apart |
| Re-identification | manual | automatic on the response, from a local vault |
| Agent integration | library or HTTP service | Hermes plugin, Claude Code plugin, Codex profile and MCP server, local proxy |
| Accounting | none | dashboard of protected and leaked characters by entity, country and host |

The cost is in the detection method. TAPISAN uses regular expressions,
checksums and context scoring. That is fast, deterministic and easy to inspect,
and it never sends your text to a model to decide whether it is sensitive. It
also means a name without a title or label is hard to catch. You can plug an
NER backend in through `extra_recognizers` if you need one.

## Malaysia first

The Malaysian pack is the one I measure. On the three public
[MyPII-Bench](https://github.com/sasateguh/mypii) test splits (3,000 synthetic
documents), exact-span F1 for NRIC, phone and SSM numbers is **0.940**
(precision 0.928, recall 0.952). That covers those three identifier types only,
not names, and synthetic text is not real traffic.
[docs/EVALUATION.md](docs/EVALUATION.md) has the per-split numbers, the weak
spots and the commands to reproduce them.

An optional 685 KB logistic-regression context scorer trained on MyPII-Bench
handles unlabelled NRIC, phone and SSM candidates without adding any runtime
dependency. Enable it with `TAPISAN_CONTEXT_MODEL=1` or
`AnalyzerEngine(use_context_model=True)`: on all four public MyPII-Bench test
splits (4,000 documents), exact-span micro F1 moves from **0.9395** to
**0.9545** (precision 0.9240 to 0.9537, recall 0.9556 to 0.9553). It stays off
by default because it can drop a structurally valid unlabelled NRIC when the
surrounding context looks wrong; explicitly labelled fields (`IC:`, `No. KP:`,
`SSM:`) are never vetoed.

NRIC checks include the date of birth and the JPN place-of-birth code, so
`900101-14-5567` is accepted and `901301-14-5567` (month 13) is not.

Person names are measured on two held-out sets written independently of the
rules and never used while they were developed. Exact-span F1 is 0.78 on a set
of 573 cases and 0.73 on a separate set of 154, up from 0.53 on both for 1.4.4.
Precision on the larger set is 0.92. The 638-case names suite in this repository
scores 1.000, but the rules were developed against it, so it shows they work as
designed, not how well they generalise. The limits are real: recall on names
that share no word with the name lists is 45%, a lone name with no cue,
connector, honorific or list word is still missed, a one-word chat speaker
that ends like an English process noun is treated as a log label unless the
name lists carry it, and a name written with letters outside A to Z is not
read in any position.
[docs/EVALUATION.md](docs/EVALUATION.md) has the full results and
[docs/NAMES.md](docs/NAMES.md) describes the name lists.

## Quick start

From a checkout of this repository, in its root directory:

```bash
python -m venv .venv && . .venv/bin/activate
pip install -e ".[crypto]"        # crypto is only needed for the encrypt operator
# optional: pip install -e ".[image]"       OCR image redaction
# optional: pip install -e ".[structured]"  pandas DataFrames

tapisan scan --countries MY --text "Encik Ahmad, NRIC 900101-14-5567, +60 12-345 6789"
tapisan redact --countries MY --text "..." -o redacted.txt --report
tapisan redact-csv your-data.csv -o your-data.redacted.csv
tapisan redact-image ic_scan.png -o ic_scan.redacted.png
tapisan entities --countries all
```

As a library:

```python
from tapisan import Pipeline, Policy

pipe = Pipeline(policy=Policy(countries=["MY"]))
result = pipe.redact("Customer Ahmad bin Ali, NRIC 900101-14-5567")

print(result.text)      # Customer [[PERSON_...]], NRIC [[MY_NRIC_...]]
print(result.restore()) # original text
print(result.stats.to_dict())
```

### Operators

`tokenize` (the default), `replace`, `redact`, `mask`, `hash`, `encrypt`,
`decrypt`, `custom` and `keep`. That is Presidio's set plus `tokenize`, the only
one that keeps entities consistent and can be reversed locally.

```python
from tapisan import Pipeline, Policy
from tapisan.policy import OperatorConfig

policy = Policy(
    countries=["MY", "SG"],
    operators={
        "CREDIT_CARD": OperatorConfig("mask", {"masking_char": "*", "chars_to_mask": 12, "from_end": True}),
        "EMAIL_ADDRESS": OperatorConfig("hash", {"salt": "deployment-specific"}),
    },
)
```

## Dashboard

![TAPISAN dashboard](docs/assets/dashboard.png)

That screenshot is `tapisan demo` data on a fresh database, not a measurement of
real traffic. A demo that reads 100% is the demo working, not the detector
proving anything.

```bash
tapisan serve                 # http://127.0.0.1:8787
tapisan demo --count 20       # add sample multi-country traffic to the same database
```

The dashboard tries to answer one question: how much sensitive data would have
reached a provider, and how much did?

Protected characters are the characters a detection actually replaced, so a
mask that hides one digit of fourteen counts as one. Residual characters are
what a fresh scan still finds in the outgoing payload after redaction. That is
the leak figure, and TAPISAN measures it on every request instead of assuming
zero. It can only see what the detector can see, so a zero is not proof that
nothing leaked. With no traffic the dashboard shows a dash, not 100%.

Tokens avoided is an estimate at four characters per token. The net character
change is signed, because a pseudonym can be longer than the value it replaces.

The stats database stores counts, entity types, hosts and timings. It never
stores prompt text, response text or credentials.

## Integrations

### Hermes Agent

```bash
tapisan install hermes --apply
hermes plugins enable tapisan
```

The plugin registers `llm_request` middleware, which redacts every outbound
message, and `llm_execution` middleware, which refuses anything it did not
redact and restores the response. `/tapisan` shows status and live stats. See
[integrations/hermes](integrations/hermes/README.md).

### Claude Code

```bash
tapisan install claude-code --apply
chmod +x ~/.claude/plugins/tapisan/bin/tapisan-claude
tapisan serve &
~/.claude/plugins/tapisan/bin/tapisan-claude
```

Claude Code hooks can block a prompt but cannot rewrite it, so the launcher
points Claude Code at the local proxy through `ANTHROPIC_BASE_URL` and the proxy
does the redaction. The plugin adds a `/tapisan` command, a `UserPromptSubmit`
hook that blocks live-looking credentials, and a skill. See
[integrations/claude-code](integrations/claude-code/README.md).

### OpenAI Codex CLI

```bash
tapisan install codex --apply
cp ~/.codex/tapisan/tapisan.config.toml ~/.codex/tapisan.config.toml
tapisan serve --openai-base https://chatgpt.com/backend-api/codex &
codex -p tapisan
```

The profile sends Codex traffic through the proxy, which implements the
Responses API including streamed deltas. There is also a stdio MCP server
(`tapisan_mcp.py`) with `tapisan_scan`, `tapisan_redact` and `tapisan_stats`.
API-key setups and model choice are covered in
[integrations/codex](integrations/codex/README.md).

Each integration needs its own agent installed and signed in first: `claude` for
Claude Code, `codex` for Codex CLI, and a Hermes installation for the plugin.
TAPISAN does not provide those credentials and cannot run them headless.

### Tool calls

Real values go back into the model's text and into the arguments of local file
tools. Shell, HTTP, MCP and unknown tools get the placeholder, because their
arguments can leave the machine. If you need a real value in a shell command,
allow it explicitly and accept the risk:

```bash
TAPISAN_RESTORE_TOOLS=default,Bash tapisan serve
```

## Country coverage

| Pack | Law or basis | Identifiers |
|---|---|---|
| `MY` | PDPA 2010 | NRIC, passport, phone, SSM registration, bank account, EPF, LHDN TIN, postcode, vehicle plate, and PDPA sensitive attributes (religion, political opinion, health, offences, biometric data) |
| `SG` | PDPA 2012 | NRIC/FIN (mod-11), mobile, postcode |
| `ID` | PDP Law 27/2022 | NIK (16-digit structural), NPWP, BPJS, mobile |
| `TH` | PDPA 2019 | 13-digit national ID (mod-11), mobile |
| `PH` | DPA 2012 | PhilSys PCN, TIN, mobile |
| `IN` | DPDP 2023 | Aadhaar (Verhoeff), PAN, mobile |
| `US` | sectoral | SSN, ITIN, EIN, ABA routing |
| `GB` | UK GDPR / DPA 2018 | NINO, NHS (mod-11), UTR, sort code, mobile |
| `EU` | GDPR | DE/FR/NL VAT, ES NIF, IT fiscal code, IBAN |
| `AU` | Privacy Act 1988 | TFN, ABN, Medicare, mobile |

Only Malaysia has a benchmark behind it. The other packs have unit tests for
their formats and check digits, which is a much lower bar, so treat them as
experimental. Details are in [docs/COUNTRY-PACKS.md](docs/COUNTRY-PACKS.md).

Generic recognizers run in every configuration: email, phone, payment cards
(Luhn), IBAN (mod-97), IP addresses, names with titles or labels, addresses,
and credentials (AWS, GitHub, OpenAI, Anthropic, Google, Slack, Stripe, JWTs,
bearer tokens, private keys, `password=` assignments).

A new country is data rather than code. Append a `CountryPack` in
`src/tapisan/analyzer/countries.py`.

## Limits

Detection has false positives and false negatives, and the benchmarks report
both. TAPISAN lowers the risk of sending personal data to a provider. It does
not certify compliance.

Image redaction is only as good as the OCR. If tesseract cannot read the text,
TAPISAN cannot protect it, and photos, rotated scans and handwriting do worse
than clean renders. `tapisan redact-image` works on files. The proxy passes
inline `data:image/...` payloads through untouched, because running OCR on every
request would add seconds of latency and a heavy dependency.

While protection is on, the proxy refuses any request body that is not JSON, so
multipart uploads and audio-transcription endpoints do not work through it. Pass
those directly to the provider, or turn TAPISAN off for that session.

A placeholder is restored only to the client whose credential produced it. A
token copied into history by another client, or one whose API key has since
rotated, will not resolve.

When the input looks like a source file, names inside it are not reported. A
whole file pasted into the agent still gets NRICs, phone numbers and the rest
protected, but a personal name in a string literal or a comment passes through.
That is deliberate: the alternative was redacting every `name:` key and every
`str | None`, which breaks the code the agent is working on.

TAPISAN only sees traffic that goes through it. A file the agent uploads by some
other route, or a tool that talks to the internet directly, is outside its view.
The placeholder policy for tool calls closes the direct path, but an agent can
still write a value to a file and upload the file.

A value carried as a JSON number comes back as a string after redaction, because
a placeholder cannot be a number. Restoring puts the value back but not its JSON
type. The same applies to a bare numeric literal in code: `CUSTOMER_IC = 900101...`
becomes a placeholder string, which parses but fails at run time. Keep identifiers
as strings, or keep that file out of the agent's context.

The proxy handles plaintext locally and keeps the vault in memory. Writing the
vault to disk is opt-in, and the file holds ciphertext and keyed digests, never
the original values.

When TAPISAN cannot inspect a request, it does not send it. A broken detector
therefore blocks your agent until you fix it or switch TAPISAN off. I would
rather have that than a silent leak.

Masking does not settle PDPA on its own. Cross-border transfer, retention and
breach notification are still the organisation's obligations. See
[docs/PDPA.md](docs/PDPA.md).

## Repository layout

```
src/tapisan/
  analyzer/        recognizers, context scoring, country packs
  anonymizer/      operators and the vault
  restore.py       response restoration and the tool-argument policy
  proxy/           OpenAI and Anthropic compatible local proxy, SSE aware
  stats/           SQLite accounting store
  dashboard/       single-file dashboard
  cli.py           the tapisan command
integrations/
  hermes/          plugin.yaml and middleware
  claude-code/     plugin manifest, hooks, command, skill, launcher
  codex/           config profile, MCP server, launcher
docs/              architecture, threat model, evaluation, country packs, PDPA notes
tests/             unit and integration tests, labelled corpora
bench/             precision and recall scripts
```

## Development

```bash
pip install -e ".[dev]"
pytest -q                          # full suite; OCR and pandas tests skip if those are missing
python -m ruff check src tests
python bench/run.py --min-f1 0.95  # seed corpus
python bench/run.py --corpus tests/corpus/holdout.jsonl --min-f1 0.95
./scripts/smoke.sh
```

CI runs the same steps on Python 3.11, 3.12 and 3.13, builds the wheel, and
installs every integration from it.

Tested end to end with Claude Code 2.1.283 and Codex 0.160.0. In both, the
upstream request carried `[[MY_NRIC_...]]` and the CLI showed the real NRIC
after local restoration. `scripts/hermes_host_probe.py` checks the fail-closed
behaviour against Hermes' own middleware.

## Documentation

- [Architecture](docs/ARCHITECTURE.md)
- [Threat model](docs/THREAT-MODEL.md)
- [Evaluation](docs/EVALUATION.md)
- [Country packs](docs/COUNTRY-PACKS.md)
- [Malaysia PDPA notes](docs/PDPA.md)
- [References](docs/REFERENCES.md)
- [Security policy](SECURITY.md) and [changelog](CHANGELOG.md)

MIT licensed. TAPISAN is not affiliated with Anthropic, OpenAI or Nous Research.
