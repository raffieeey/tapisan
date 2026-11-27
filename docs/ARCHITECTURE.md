# TAPISAN architecture

TAPISAN is a local-first PII firewall for AI coding agents. The core library
uses Python's standard library for detection, rewriting and response restoration.
It ships at version 1.4.1 as beta software. The optional encrypted vault and
image and DataFrame helpers have separate dependencies.

A typical proxied request follows this path:

```text
agent -> local proxy -> JSON payload walk -> analyzer -> policy -> anonymizer
                                         |                       |
                                         |                 local vault
                                         v                       |
                                   rewritten request -> provider |
                                                                 |
agent <- response restorer <- JSON response or SSE stream <-------+
                   |
             tool restore policy

proxy -> local statistics store -> dashboard
```

The diagram describes JSON requests that reach the proxy with protection enabled.
Other paths and their limits matter: the proxy forwards non-JSON bodies without
scanning them, and the payload walker skips encoded image, PDF, audio and video
data. Structured protocol fields and parts of tool schemas are also exempt from
the content walk. Direct network calls that bypass the proxy are outside this
path. See the [threat model](THREAT-MODEL.md) for the security boundary and
[evaluation](EVALUATION.md) for measured detector results.

## Components

| Location | Responsibility |
|---|---|
| `src/tapisan/pipeline.py` | Coordinates analysis, rewriting, verification and JSON-like payload traversal. |
| `src/tapisan/analyzer/` | Registers generic recognizers and the configured country packs, then resolves overlapping findings. |
| `src/tapisan/anonymizer/` | Applies operators and manages in-memory or encrypted persistent mappings. |
| `src/tapisan/policy.py` | Selects countries, thresholds, operators and permitted tool restoration. |
| `src/tapisan/restore.py` | Restores complete responses and streaming events under the tool policy. |
| `src/tapisan/proxy/server.py` | Routes local HTTP requests and handles provider responses. |
| `src/tapisan/stats/` and `src/tapisan/dashboard/` | Store aggregate event metadata and serve the local dashboard. |
| `src/tapisan/image.py` and `src/tapisan/structured.py` | Provide separate image and tabular redaction helpers. |
| `integrations/` | Contains the Hermes plugin, Claude Code hooks and launcher, and Codex profile and MCP server. |

The same `Pipeline` can be called as a library without running the proxy. Its
`session_id` selects a vault namespace. Integrations can also pass a session per
call rather than changing shared pipeline state.

## Detection

`AnalyzerEngine` runs generic recognizers together with the configured country
packs. The default country is `MY`. A caller can add recognizers or choose a
subset of entity types. `Span` records the original character offsets, entity
type, score, recognizer and other classification metadata.

The analyzer has three recognizer families:

- `RegexRecognizer` combines a pattern with optional validation and context.
- `FunctionRecognizer` wraps Python functions for cases that need custom parsing.
- `LiteralRecognizer` matches word lists for the PDPA sensitive attributes.

For a regex match, a validator can reject the candidate before scoring.
Recognizers may also suppress matches near negative context such as placeholder
labels. Context keywords increase the score according to their distance from the
span. The default context window is 80 characters on either side, with an
exponential decay of `0.012` per character. Each recognizer sets its own maximum
boost. Scores are capped at `0.99`, and the default analyzer threshold is `0.5`.

Candidates that survive the threshold are sorted by descending score, then
descending length, then ascending start offset. The analyzer keeps a candidate
only if it does not overlap one already kept. It returns the remaining spans in
text order. Malaysia also has rules to suppress some generic phone collisions.

`Pipeline.analyze` scans longer strings in overlapping windows rather than
truncating them. The default window is 200,000 characters, with a 4,000-character
overlap. Window boundaries can still affect patterns that need more context than
the overlap provides.

### Detection cache

Hermes and the proxy re-send the whole conversation every turn, and detection is
almost all of the redaction cost: on a 2,000,000-character payload it takes about
18 s, against 0.7 s for replacement and 0.01 s for restore. `src/tapisan/scan_cache.py`
lets `redact`, `redact_obj` and `redact_json` reuse detection results for strings
they have already scanned. `Pipeline.analyze` itself is never cached.

The cache stores the output of `Pipeline.analyze(x)`, where `x` is the exact
detector input. For an embedded JSON value that input includes the `"key: "`
prefix. `redact_obj` scans each string on its own, so a neighbouring message
never reaches the detector and is not part of the key;
`test_detection_never_sees_a_neighbouring_message` pins that.

The key is BLAKE2b-256 over length-framed parts: the rule-set fingerprint, the
detection settings (countries, both thresholds, `pdpa_sensitive`, scan window
sizes), today's date and `x`, with a per-process random key. The keying matters:
a message that holds a single value would otherwise be an unkeyed hash of that
value, which is a lookup table for a low-entropy identifier such as an NRIC. The
date is in the key because NRIC and SSM validation compare against
`date.today()`, and entries from an earlier day are dropped rather than kept
until eviction.

The rule-set fingerprint is a deterministic walk of the live analyzer: each
recognizer's attributes, compiled patterns, literal lists and country packs, plus
the bytecode, constants, closures and referenced globals of every non-stdlib
function involved. It is recomputed at the start of every `redact_obj` call,
because the analyzer is a public mutable object: a recognizer added or
monkeypatched after construction changes the key. If the walk meets an object it
cannot describe, that call scans without the cache and counts as `bypassed`.

A hit is used only when the entry still matches its integrity tag and every
stored span's slice matches the keyed digest recorded for it. The cache holds
offsets and detection metadata, never the matched value: on a hit the value is
rebuilt from the request text. On any failure the entry is dropped and `x` is
scanned again (`rejected`).

The cache lives in memory only, with an LRU byte budget of 64 MiB by default;
`Pipeline(scan_cache_bytes=0)` turns it off. Strings under 256 characters are
scanned directly, and a single `redact` call uses the cache only for inputs of at
least 32,768 characters, so per-cell callers such as `redact_records` do not pay
for a fingerprint. `pipeline.scan_cache.stats()` reports entries, bytes, hits,
misses, evictions, rejected and bypassed; `/tapisan status` shows them in Hermes.

The output verification rescan goes through the same cache, keyed on the redacted
text.

### Entity catalogue

These are the labels registered by the generic recognizers and country packs.
Recognition does not prove that an identifier exists or belongs to a person.
The [country pack guide](COUNTRY-PACKS.md) describes validation and coverage.

| Pack | Registered entity types |
|---|---|
| Generic | `ANTHROPIC_KEY`, `AWS_ACCESS_KEY`, `BEARER_TOKEN`, `CREDIT_CARD`, `EMAIL_ADDRESS`, `GITHUB_TOKEN`, `GOOGLE_API_KEY`, `IBAN_CODE`, `IP_ADDRESS`, `JWT`, `OPENAI_KEY`, `PASSWORD`, `PERSON`, `PHONE_NUMBER`, `PRIVATE_KEY`, `SLACK_TOKEN`, `STRIPE_KEY` |
| MY | `ADDRESS`, `MY_BANK_ACCOUNT`, `MY_CRIMINAL_OFFENCE`, `MY_EPF`, `MY_HEALTH_INFO`, `MY_NRIC`, `MY_PASSPORT`, `MY_PHONE`, `MY_POLITICAL_OPINION`, `MY_POSTCODE`, `MY_RELIGION`, `MY_SSM`, `MY_TIN`, `MY_VEHICLE_PLATE` |
| SG | `SG_NRIC_FIN`, `SG_PHONE`, `SG_POSTCODE` |
| ID | `ID_BPJS`, `ID_NIK`, `ID_NPWP`, `ID_PHONE` |
| TH | `TH_NATIONAL_ID`, `TH_PHONE` |
| PH | `PH_PHILSYS`, `PH_PHONE`, `PH_TIN` |
| IN | `IN_AADHAAR`, `IN_PAN`, `IN_PHONE` |
| US | `US_EIN`, `US_ITIN`, `US_ROUTING`, `US_SSN` |
| GB | `UK_NHS_NUMBER`, `UK_NINO`, `UK_PHONE`, `UK_SORT_CODE`, `UK_UTR` |
| EU | `DE_VAT`, `ES_NIF`, `FR_VAT`, `IT_FISCAL_CODE`, `NL_VAT` |
| AU | `AU_ABN`, `AU_MEDICARE`, `AU_PHONE`, `AU_TFN` |

Person names are recognised by `src/tapisan/analyzer/recognizers/person.py`, a
rule set rather than a model. It looks for rank honorifics (stacked or single),
patronymic connectors (`bin`, `binti`, `a/l`, `a/p`, `s/o`, `d/o`, `anak`, `ak`),
Malay name prefixes, Chinese surname-first names, Western given names with a
Chinese surname, all-caps names, and names addressed by a cue word (`Hi`,
`Dear`, `dgn`, `hubungi`). Three guards keep it from firing on the wrong thing:
a name that follows a place word such as `Jalan` or `Kompleks`, a name that sits
inside a company name, and anything touching an identifier character such as
`ahmad_service`. The span is the personal name only, so honorifics stay outside
while patronymics and name prefixes stay inside.

Address recognition is heuristic. Malaysia's NRIC validator checks
structure including date and state code; a match is not proof that the number
is genuine. Literal matches for sensitive attributes can also occur in general
discussion. See [PDPA](PDPA.md) for the legal context and [references](REFERENCES.md)
for source material.

## Anonymization

`AnonymizerEngine` applies replacements from right to left so that the original
span offsets remain valid. Operator names follow the analyzer/anonymizer
vocabulary used by Presidio, with `tokenize` as the default.

| Operator | Behaviour |
|---|---|
| `tokenize` | Replace with a vault-backed surrogate. |
| `replace` | Use `new_value`, or `<TYPE>` if none is supplied. |
| `redact` | Remove the matched text. |
| `mask` | Replace a selected number of characters from the start or end. |
| `hash` | Return a SHA-256 or SHA-512 digest, optionally with a supplied salt. |
| `encrypt` | Produce an `enc:v1:` AES-GCM value using the optional `cryptography` package. |
| `decrypt` | Decrypt an `enc:v1:` value with the matching key. |
| `custom` | Call a supplied function that returns a string. |
| `keep` | Leave the value unchanged. |

Encryption accepts a `key` parameter or `TAPISAN_ENCRYPTION_KEY`. `Pipeline.restore`
restores vault tokens; it does not automatically decrypt `enc:v1:` values.
`keep` and partial masks deliberately leave some or all of a finding visible.

### Surrogates and vaults

A token has the shape `[[SLUG_HEX]]`, for example `[[MY_NRIC_C14A]]`. Some
entity names have short aliases, including `EMAIL_ADDRESS` to `EMAIL`. The vault
normalizes whitespace but preserves case. It derives the hexadecimal suffix from
HMAC-SHA256 over the session, slug and normalized value using the vault salt.
It starts with four hex characters and tries six, eight and twelve if another
value already holds the candidate token. An unresolved collision raises an error.

The default `Vault` keeps mappings in process memory. Values with the same
normalized identity and session reuse a mapping within that vault. A separate
session has a separate lookup namespace. Persistent mappings require setting
`TAPISAN_VAULT_DB` or constructing `SqliteVault` explicitly.

`SqliteVault` requires `cryptography`. It encrypts original values with
AES-256-GCM and binds each ciphertext to its session, slug and token as
associated data. Session IDs, slugs, tokens, timestamps and the vault salt remain
readable in the database. The persistent salt keeps tokens stable across restarts.

The vault obtains key material from the explicit `key`, `TAPISAN_VAULT_KEY`, or
a generated `<db>.key` file. It hashes that material with SHA-256 to obtain the
master key. Separate encryption, lookup and key-check subkeys are HMAC-SHA256
of the master key over `tapisan/vault/{purpose}/v2`, where the purpose is `enc`,
`lookup` or `check`. The lookup value is a keyed HMAC-SHA256 over the session,
slug and normalized value, joined by the `\x1f` separator. This avoids a
plaintext lookup column and avoids an unkeyed digest of low-entropy identifiers.
The vault rejects an incorrect key. A key file beside the database does not
protect against someone who can read both files.

### Response restoration

The vault resolves tokens in the selected session and leaves unknown tokens
unchanged. `ResponseRestorer` walks complete provider responses. It restores
ordinary response strings while treating tool-call arguments separately:
arguments regain original values only when the named tool matches the policy.
An unnamed tool call keeps its surrogate even under the wildcard setting.

The default allowlist names local file and user-interaction tools. Shell, network,
browser and MCP tools are not on that list by default. `TAPISAN_RESTORE_TOOLS`
accepts comma-separated names or globs. `default` expands the built-in list,
`none` adds no names, and `all` or `*` permits any named tool. Adding a tool
means its arguments may receive real values; the tool can then use those values
according to its own behaviour.

`StreamRestorer` handles OpenAI Chat Completions, OpenAI Responses and Anthropic
Messages event shapes. It holds a possible partial token tail separately for
each stream position and tracks tool names for argument restoration. It releases
held text when the position closes or the stream ends. For the text `feed` path,
the default maximum carry is 64 characters. The event API may emit extra deltas
before a closing event. In a numbered Responses stream, added event numbers can
collide with later upstream numbers, so resuming by sequence number can skip
upstream events. Text without a known stream position is not held across chunks.

### Why use surrogates instead of format-preserving encryption

The token exposes the entity category and retains a stable reference within a
vault session. It does not need to resemble a valid national identifier. This
keeps the mapping and restoration logic separate from the rules of each number
format.

## Images and structured data

`redact_image` uses an injectable OCR engine that returns word boxes. The default
`TesseractEngine` needs Pillow, `pytesseract` and the Tesseract executable. The
helper groups words by line, analyzes the resulting text, and paints a padded
rectangle around the boxes that overlap each finding. It returns PNG bytes.
OCR misses are not painted over. The proxy does not run this helper on encoded
images in a request.

`redact_records` scans selected top-level string fields in records; non-string
values pass through. `redact_csv` reads CSV records and writes the same headers
and field set. `redact_dataframe` copies a pandas DataFrame and scans string
cells in selected columns. pandas is optional. These helpers do not recursively
inspect nested record values.

The proxy's JSON walker is a separate path. It scans content strings, preserving
protocol fields and selected schema metadata. It also parses JSON encoded inside
strings and scans embedded keys and values. Embedded numbers can become strings
when the detector identifies them. Ordinary top-level JSON numeric values are
not scanned.

## Policy

`Policy` defaults to the `MY` pack, a `0.5` score threshold, tokenization for
each sensitivity band, and output verification. Entity-specific operator
settings take precedence over sensitivity settings, which fall back to
`tokenize`. A generic `PHONE_NUMBER` setting can also apply to country-specific
phone labels. The deny list takes precedence over the allow list; denied
findings are not rewritten. Setting `pdpa_sensitive=False` disables the four
Malaysia literal categories for religion, political opinion, health and offences.

When verification is enabled and a rewrite occurred, the pipeline scans the
rewritten text again. Its residual totals take the larger of the operator-aware
count and the rescan count. This is accounting, not an independent measurement
of all information that may remain in the payload.

## Integrations and enforcement

Hermes uses `llm_request` middleware to rewrite the provider payload and
`llm_execution` middleware to check that the request was handled by the plugin
or scan it again before calling the provider. The execution wrapper restores
supported response objects. `post_tool_call` observes string results and keeps
in-process finding counts; it does not rewrite the tool result. The `/tapisan`
command exposes status and controls, including a switch that disables protection
for the process.

Claude Code's `UserPromptSubmit` hook can block prompts containing detected
critical credentials; it does not rewrite them. `PostToolUse` scans the selected
tool event content for counters. The hooks can exit without protection if the
library cannot be imported. The `tapisan-claude` launcher checks `/healthz` and
sets `ANTHROPIC_BASE_URL` to the local proxy. The proxy, rather than the hooks,
rewrites requests on that route.

The Codex integration provides a profile using the Responses API and a launcher
that checks the proxy before starting `codex -p tapisan`. The profile disables
request compression so that its request body remains inspectable JSON. The
stdio MCP server offers `tapisan_scan`, `tapisan_redact` and `tapisan_stats`.
MCP calls are opt-in tools, not automatic interception of every model request.

| Surface | Hermes plugin | Claude Code | Codex |
|---|---|---|---|
| Assembled JSON-like request | Request and execution middleware, when enabled | Local proxy when launched through it | Local proxy when configured through the profile |
| Prompt hook | Middleware examines the assembled request | Can block live-looking credentials, cannot rewrite | No equivalent hook in this integration |
| Tool output | Observer counts findings; middleware rewrites assembled request content | Hook observes selected event content; proxy rewrites request content | Proxy rewrites request content |
| Response | Execution wrapper restores supported complete response objects | Proxy restores supported JSON and SSE shapes | Proxy restores supported JSON and SSE shapes |
| Encoded image content | Payload walker skips it | Proxy passes it through | Proxy passes it through |
| Direct traffic outside the configured route | Not intercepted | Not intercepted | Not intercepted |

These paths depend on the plugin being enabled or the client actually using the
proxy. They do not cover every possible payload format or transport.

## Statistics and dashboard

`StatsStore` stores SQLite event metadata: host, provider, model, session,
status, stream flag, entity and country counts, character totals and latency.
The event schema has no prompt, response, original-value or credential column.
Metadata fields supplied by callers can still carry information, so use them with
care. The proxy serves the dashboard from a local HTML asset.

For a normal pipeline event, `chars_masked` counts original characters the
operator removed or changed. A one-character mask contributes one; `keep`
contributes zero. `residual_chars` starts with original characters left visible
by the operator. If output verification runs, the pipeline compares that with
the rescan total and keeps the larger number. The summary uses:

```text
protected_chars = sum(chars_masked)
sensitive_chars = sum(chars_masked + residual_chars)
protection_pct = 100 * protected_chars / sensitive_chars
leak_pct = 100 - protection_pct
net_chars_delta = sum(chars_in - chars_out)
```

Both percentages are null when the denominator is zero. The store estimates
masked tokens as `chars_masked / 4`, rounded per event; this is a character
heuristic, not a tokenizer count. Net character delta is separate because a
token can be longer than the value it replaces.

Residual counts are detector-relative. The rescan cannot find what the detector
misses, and the operator-aware count covers only findings the policy processed.
The Claude Code hook writes its own observation events with different accounting
from the proxy, so combined totals can include both hook and proxy events for
related content. Hermes records protection events only when it found spans.
Neither total is a complete measurement of disclosure.

## Failure behaviour

With the default strict analyzer, a recognizer exception raises
`RecognizerError` rather than silently skipping the recognizer. In the enabled
proxy's JSON path, invalid JSON is refused and a redaction exception returns an
error before the upstream call. The proxy does not inspect non-JSON bodies and
its bypass mode does not offer that protection.

The anonymizer falls back to tokenization for `OperatorError`, `ValueError`,
`TypeError` and `KeyError` from an operator. Other exceptions propagate, as do
failures of the fallback vault itself. In Hermes, a request-stage failure
produces a content-free copy; the execution wrapper passes an empty request to
the next handler before raising its local block error. This addresses the host's
fail-open middleware behaviour, but does not mean that no empty request can reach
a downstream handler.

Hermes catches response restoration and statistics errors. The proxy records
statistics without an equivalent catch around the store call, so a statistics
failure can interrupt request handling. The proxy leaves malformed JSON response
bodies unchanged; it does not catch every possible restoration exception. See
[security](../SECURITY.md) and the [threat model](THREAT-MODEL.md) for deployment
precautions.

## Public API

The package exports `Pipeline`, `Policy`, `AnalyzerEngine`, `AnonymizerEngine`,
`Span`, `Redaction` and `RedactionItem`. A minimal library call is:

```python
from tapisan import Pipeline, Policy

pipe = Pipeline(policy=Policy(countries=["MY", "SG"]), session_id="case-1")
result = pipe.redact("Contact: person@example.com")
print(result.text)
print(pipe.restore(result.text))
```

`Pipeline.analyze`, `redact`, `restore`, `restore_obj`, `redact_obj` and
`redact_json` expose the main operations. `AnalyzerEngine.available_entities`
returns its registered entity catalogue; `describe` returns its configuration
summary. `AnonymizerEngine.anonymize` accepts spans, policy, vault and session.
`Redaction.items` and `Span` objects contain original text, so callers should
treat these objects as sensitive. The `/api/scan` and `/api/redact` endpoints
also return original text in their findings or items.

## HTTP surface

The default proxy listens on `127.0.0.1:8787`. It provides no built-in client
authentication. The following routes are local to the server unless marked as
provider routes:

| Method | Path | Purpose |
|---|---|---|
| GET | `/`, `/dashboard`, `/index.html` | Serve the dashboard. |
| GET | `/healthz` | Report version and enabled state. |
| GET | `/api/stats?hours=24` | Return a statistics summary. |
| GET | `/api/events?limit=100` | Return recent event metadata. |
| GET | `/api/config` | Return active configuration and vault statistics. |
| POST | `/api/scan` | Analyze the supplied `text`. |
| POST | `/api/redact` | Redact the supplied `text`. |
| POST | `/api/reset` | Delete statistics events. |
| POST | `/openai/*`, `/anthropic/*`, `/v1/*` | Forward to the selected provider route. |
| GET | `/openai/*`, `/anthropic/*` | Forward to the selected provider route. |
| OPTIONS | Any path | Answer `204` with no CORS headers; cross-origin callers are refused. |

`/v1/messages` routes to Anthropic; other `/v1/*` POST paths route to OpenAI.
Explicit `/openai/` and `/anthropic/` prefixes select their respective upstreams
and are removed before forwarding. The proxy retains the query string and
forwards selected headers, including provider authentication. With protection
enabled, every nonempty body must be valid JSON without duplicate keys,
whatever its content type, or it is refused; the path and query are
percent-decoded and refused if they contain any detected entity. See the [project README](../README.md) for operation and the
[documentation index](README.md) for the rest of the guides.
