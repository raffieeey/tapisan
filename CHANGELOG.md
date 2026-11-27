# Changelog

## 1.4.6 (2026-11-27)

- The opt-in identifier context model now does what it says. 1.3.0 shipped it
  with two guards that kept almost every candidate: a recogniser score of 0.85
  or more, or a candidate that passed its structure check with a model
  probability of 0.05 or more. On MyPII-Bench's 3,000-document regression set
  the opt-in mode therefore changed two predictions while the notes quoted
  0.955. Both guards are gone: the model decides every candidate the text does
  not label itself.
- Measured on the four public MyPII-Bench test splits (4,000 documents, 3,446
  gold spans, exact span match), micro F1 goes from 0.9395 to 0.9545, precision
  from 0.9240 to 0.9537, recall from 0.9556 to 0.9553. False positives fall from
  271 to 160, false negatives rise from 153 to 154. `ujian2` goes 0.9282 to
  0.9527, `ujian3` 0.9294 to 0.9511, `ujian4` 0.9378 to 0.9518.
- An identifier the text labels (`IC:`, `No. KP:`, `SSM:`) is never vetoed by
  the model. A label is explicit evidence, and MyPII v2.1 gives phrase context
  the same priority. An unlabelled number that passes the NRIC structure check
  can be vetoed, which is the trade the opt-in has always documented.
- The default detector is unchanged: rules only, and a structurally valid NRIC
  in thin context stays protected. Both old guards remain available as
  `strong_rule_score` and `structural_veto_floor` on `IdentifierContextModel`
  for callers who want the stricter behaviour.
- New `bench/measure_context_model.py` measures both configurations of one
  source tree with the four dataset hashes pinned.
- `docs/EVALUATION.md`: the context-model section is rewritten around those
  measurements, and it now records that 1.3.0 to 1.4.5 quoted 0.955 while
  shipping a mode that changed two predictions in 3,000 documents.

## 1.4.5 (2026-11-22)

- Person names are found in more Malaysian shapes. New: police and armed-forces
  ranks (`Inspektor`, `Lans Koperal`, `ASP`, `Kapten`), styles and terms of
  address (`YBhg`, `Hj.`, `Cikgu`, `Kak`, `Pakcik`, `Mdm`), and the Sabah and
  Sarawak titles. Also new: `bt` and `binti` patronymics with up to three words
  on each side, initials (`G. Ravi`), Sikh names closed by `Singh` or `Kaur`,
  apostrophes and hyphens inside a name (`Nor'ain`, `Wei-Ming`) and `Mohd.`.
  Names are also read from signature lines under a valediction, chat speaker
  lines (a one-word speaker after a time stamp counts on shape, unless it is
  shaped like an English process noun such as `Builder` or `Syncing`),
  role-labelled fields (`Penerima:`, `Saksi 1:`, `Approved by:`), names
  joined to a found name, all-caps names on forms, and lower-case names after a
  lower-case form of address (`kak siti`).
- Known given names and surnames now come from bounded cuts of the JPN
  name-popularity data (malaysiannames.com, CC BY 4.0) plus the 1980s US SSA
  name list for Western given names. `docs/NAMES.md` records the source, rule,
  cutoff and size of every list. Sourced names that are also everyday words
  (`Grace`, `Shah`, `Hakim`) never open a name on their own.
- An honorific after a cue word stays outside the span: `Hi Puan Zarina` gives
  `Zarina`, not `Puan Zarina`.
- A place word now suppresses only a name inside the capitalised phrase it
  heads (`Hospital Sultanah Aminah`, `Tunku Abdul Rahman Park`). It no longer
  suppresses every name in the next 60 characters, so `Saya dari pejabat
  daerah, nama saya Siti Aminah` keeps the name. `Pusat Khidmat Encik Rahman`
  and `Ketua Kampung Zaini Rashid` keep theirs too.
- These are no longer reported as people: `to Low Priority`, `Nama Syarikat:
  …`, `Dear Valued Customer`, `Regards,\nFinance Team`, `Hong Leong Islamic
  Bank`, `Plan B. Review`, `Hong Kong` and `Kedai Kopi Ah Kow`.
- The new signature, chat-speaker, role-field, title and name-list rules read
  some ordinary text as names, and these are now left alone too: log lines
  (`[14:03] Warning:`, `[INFO] Server:`), teams and job titles under a
  valediction or in a role field (`Regards,\nTalent Acquisition`, `Assigned
  to: Backend Squad`), a form of address before a job (`Makcik Kantin`, `Cikgu
  Disiplin`, `Yang Berhormat Menteri`), a tool, language or unit after `to` or
  `from` (`port the code to Julia`, `from Celsius to Kelvin`), religious and
  aid-programme terms (`Surah Yasin`, `Sumbangan Tunai Rahmah`), festive and
  food phrases (`Gong Xi Fa Cai`, `Yee Sang`, `Wan Tan Mee`), places and
  companies named after people (`Bangunan Sultan Abdul Samad`, `Kasturi Walk`,
  `Shopee Express`), and `rahim` (womb) in lower case. Still reported: a brand
  or place that opens with a known given name (`Danish Butter Cookies`, `Din
  Tai Fung`, `Iskandar Puteri`), a two-word title-case log label (`[14:03]
  Health Check:`), and a lone given name after `to` with no other clue (`set
  the unit to Kelvin`). `docs/NAMES.md` records every list these rules use.
- Exact-span F1 for names rises from 0.53 to 0.78 on a held-out set of 573
  cases written independently of the rules and scored once, and from 0.53 to
  0.73 on a separate held-out set of 154 cases. On the larger set precision
  rises from 0.68 to 0.92, and cases without names that were wrongly flagged
  fall from 31 to 5 of 228.
  `docs/EVALUATION.md` has the full results.
- A duplicate-key document embedded in a tool result is now decoded with every
  pair kept, each value is scanned with its key as context, as in any embedded
  document, and the pairs are written back with the duplicate. A name found by
  its field (`Penerima`, `Saksi 1`, a signature, `nama`, a chat speaker) was
  forwarded when the document had a duplicate key; it is now redacted, and so
  is an identifier written in unicode escapes there, which 1.4.4 refused. A
  document given directly to `redact_json` walks its pairs the same way, so a
  name read by its field label is redacted there too. A document whose output
  a JSON parser would still read personal data from is refused (HTTP 400 from
  the proxy).
- The first line of a multi-line value in embedded JSON is scanned at the start
  of a line, so a chat speaker or a signature there is found.
- Replayed Responses API reasoning and message items, item references,
  `previous_response_id`, and Anthropic thinking signatures are kept as the
  provider sent them, like tool-call ids. An `rs_` id whose digits passed the
  card checksum used to become a placeholder and break the request.
- A streamed surrogate whose `[[` is split across two deltas is restored when
  the first delta already holds a complete surrogate.
- `scripts/derive_vocab.py` rebuilds the sourced name lists from the cited
  pages and checks them against the code.
- `docs/EVALUATION.md`: the MyPII-Bench per-entity rows are regenerated from a
  run and sum to their split totals, and the identifier context model is shown
  as measured: it removes two false positives in 3,000 documents (micro F1
  0.9400 to 0.9403), not the 0.955 quoted since 1.3.0.

## 1.4.4 (2026-11-21)

- Tool-call ids are no longer pseudonymised. A provider-minted id with a digit
  run that passed the card checksum became `call_…[[CARD_…]]…`, and Anthropic
  rejects any tool id outside `[a-zA-Z0-9_-]` with HTTP 400. `tool_use_id` and
  `call_id` are now protocol keys, and `id` is kept on tool-call records
  (`tool_use`, OpenAI `tool_calls`, Responses `function_call`, Gemini
  `functionCall`/`functionResponse`). An `id` inside tool arguments, or anywhere
  else, is still scanned.
- A duplicate-key document embedded in a string is scanned as written and then
  re-checked in the form any JSON parser sees. A raw scan cannot see a value
  whose characters were written as unicode escapes, but one decode makes it
  readable; such a document is now refused (`UnsafeDocument`, HTTP 400 from the
  proxy) instead of forwarded.
- The names benchmark now quotes its out-of-sample result next to the in-sample
  one: 1.000 in-sample here (0.986 at 1.2.0), about 0.53 on an independent
  hand-written test set, 0.87 when the suite's sentences are kept and only the
  names are unseen. The names corpus README counts match the data again.

## 1.4.3 (2026-11-20)

- `tapisan serve --auth-as-x-api-key` moves an `Authorization` bearer into
  `x-api-key` on the Anthropic path, for gateways such as OpenCode Go that take
  the key in that header and reject a bearer. The OpenAI path is untouched.
- The Claude Code and Codex integrations document how to run on an OpenCode Go
  subscription: `apiKeyHelper` in a settings file for Claude Code, a Responses
  API profile for Codex, both in front of `--auth-as-x-api-key`.

## 1.4.2 (2026-11-20)

Fixes for failures the tests did not cover. The proxy tests check each proxy
fix against a fake upstream that records what it receives.

Names
- The name detector fired on source code: 51 `PERSON` spans across `src/` and the
  CI workflow, from YAML keys (`name:`), `str | None`, `node.get("name")` and CI
  step titles. A code-context veto, a corrected label rule and a state-aware
  fingerprint for custom recognisers bring that to zero, and "ask john smith and
  Wei Ling" now resolves.
- `PERSON_LABEL` was compiled case-insensitively, which defeated its own
  capital-letter check and matched any `name:` field.

Proxy
- A duplicate JSON key (``{"nric": "...", "nric": null}``) leaked the first value;
  parsing keeps the last. JSON with a duplicate key is now refused as a request
  body and scanned as text when embedded in a string, because the parsed view
  dropped a value that the forwarded text still carried.
- A string starting with ``data:image/`` was skipped whole, prose included. Text
  after the base64 payload of a ``data:`` URL is now scanned.
- Schema and protocol keys were skipped inside tool *inputs*, so tool arguments
  named ``name``, ``title``, ``type``, ``model`` or ``parameters`` went out
  unchecked. A tool's input and object-valued arguments are now scanned in full.
  Schema keywords are skipped only under the top-level ``tools``, ``functions``,
  ``tool_choice`` and ``response_format``.
- A non-loopback ``Host``, any CORS origin, and a shared default session let a
  second local client restore another client's placeholders. The proxy now
  answers only loopback ``Host`` names, refuses a non-loopback ``Origin`` and no
  longer sends a wildcard CORS preflight. Placeholders are bound to a digest of
  the client's credential, so another client cannot restore a placeholder by
  sending it.
- The request path and query are percent-decoded and scanned; any detected
  entity refuses the request. 1.3.1 checked only the raw query, for high and
  critical entities.
- With protection on, a body that is not valid JSON is refused whatever its
  ``Content-Type``. 1.3.1 refused only ``text/*`` bodies.

Cache
- Stored ``meta["raw"]``, which holds the matched value, so secrets sat in memory
  in plaintext. Only value-free metadata is kept.
- Per-span tags were not released on eviction: a 20 KB cap held 419 MB after
  200,000 inserts.
- The detection cache walks the function and arguments of a ``functools.partial``
  and the object behind a bound builtin such as ``allowed.__contains__``, and
  scans without the cache when a rule holds any other object whose state it
  cannot see.

Library
- `redact_obj` converts tuples to lists and raises `TypeError` for bytes, objects
  and other values it cannot inspect, rather than return them unchecked. The
  Hermes plugin blocks such a request; its `timeout` and `http_client` options
  still pass through.

## 1.4.1 (2026-11-20)

Hardening of the detection cache and the vault key.
- The detection cache holds no personal data. A hit is verified with a keyed
  slice digest and the matched value is rebuilt from the request, so a memory
  dump or a debug print of the cache shows offsets, not identifiers.
- The cache key is keyed per process. An unkeyed hash of a single-value message
  would be a lookup table for a low-entropy identifier such as an NRIC.
- Entries from a previous day are dropped.
- The vault key is created in `~/.config/tapisan/`, not beside the database, and
  the tool says what that protects: a copied database, not a copied directory.

## 1.4.0 (2026-11-20)

- Redaction caches detection results by content, so a Hermes or proxy turn
  that re-sends the conversation only scans what changed. On a 2,000,000-character
  session the next turn takes 0.24 s instead of 8.4 s
  (`python scripts/bench_scan_cache.py`). Redacted and restored output is
  byte-identical with the cache on or off.
- The key is BLAKE2b-256 over the exact detector input, a fingerprint of the
  live rule set, the detection settings and today's date. A hit is used only
  if every stored span still matches the text and the entry passes its
  integrity tag. Anything else is scanned again.
- The cache is in memory only, bounded at 64 MiB by default with LRU eviction,
  and holds spans, not the scanned text. `Pipeline(scan_cache_bytes=0)` turns it
  off. `pipeline.scan_cache.stats()` and `/tapisan status` report hits, misses,
  evictions and rejected entries.

## 1.3.2 (2026-11-20)

- An unchanged request body is forwarded byte-identical. Re-serialising it lost
  indentation, key order and number formatting, which corrupted JSON pasted as
  context.
- Loopback and 0.0.0.0 addresses are not treated as personal data.
- The README no longer claims the provider only ever sees a placeholder, the
  security policy lists the versions actually supported, and it now states what
  persists and how to delete it.

## 1.3.1 (2026-11-20)

Security and packaging fixes.
- A JSON body sent with any other media type is now inspected, and unstructured
  text bodies are refused instead of forwarded unchecked.
- Personal data in the request URL is refused.
- Tool descriptions, numeric values and field names are inspected; a field name
  carrying personal data refuses the request.
- A nearby masked value no longer switches protection off for a valid
  identifier, and a phone number next to another identifier's label is protected.
- `tapisan install --path` refuses to delete an existing directory unless
  `--force` replaces a previous TAPISAN install.
- The Claude Code launcher loads its plugin with `--plugin-dir`.

## 1.3.0 (2026-11-19)

Optional identifier context model
- New `src/tapisan/analyzer/context_model.py`: a per-entity logistic regression
  that judges NRIC, phone and SSM candidates using character n-grams around the
  candidate, its shape and the preceding words. Pure standard library at
  inference.
- Trained on MyPII-Bench's training splits (CC-BY-4.0, credited in the docs) with
  `scripts/train_identifier_context.py`; weights ship in the package.
- Opt-in with `TAPISAN_CONTEXT_MODEL=1` or `AnalyzerEngine(use_context_model=True)`.
  Off by default: micro F1 on MyPII-Bench goes from 0.940 to 0.955, but only
  because the model may reject a structurally valid NRIC whose context looks
  wrong, which the default policy refuses to do.

## 1.2.0 (2026-11-19)

Person names
- New person recogniser covering stacked honorifics (`Tan Sri Datuk Seri`,
  `Prof Dr`), `a/l`, `a/p`, `s/o`, `d/o`, `anak` and `ak`, Malay name prefixes,
  Chinese surname-first names, Western given names with a Chinese surname,
  all-caps names, names addressed directly and lower-case names after a cue word.
- Place, organisation, ordinary-word and code guards stop the new rules firing on
  `Jalan Tun Razak`, `Lim & Tan Holdings`, `tan leather` or `ahmad_service`.
- Fixed a span-boundary defect where `Datuk Seri Ahmad` produced a span over
  `Seri Ahmad`.
- New synthetic names suite (`tests/corpus/names`) and `bench/run_names.py`:
  exact F1 0.432 to 0.986, negative false positives 9.1% to 0.
- Bank account numbers written with spaces (`1234 5678 9012`) are now matched
  when context words are present.
- First release of the library.

## 1.1.0 (2026-11-19)

First release of the library.

Detection
- Malaysian pack with NRIC (date and JPN place-code checks), passport, phone
  (mobile and fixed line), SSM registration (old and new formats), bank account,
  EPF, LHDN TIN, postcode, vehicle plate and PDPA sensitive attributes.
- Experimental packs for SG, ID, TH, PH, IN, US, GB, EU and AU.
- Generic recognizers for email, phone, payment cards, IBAN, IP addresses,
  labelled names, addresses and common credential formats, including whole PEM
  private-key blocks.
- Long inputs are scanned in overlapping windows instead of being truncated.

Anonymization and restore
- Presidio-style operators plus `tokenize`, which gives stable per-session
  pseudonyms that can be restored locally.
- Optional persistent vault (`TAPISAN_VAULT_DB`) holding ciphertext and keyed
  digests only, with `tapisan vault status` and `tapisan vault migrate`.
- Response restoration for Chat Completions, Anthropic Messages and the
  Responses API, including streamed text and streamed tool-call arguments.
- Tool-argument restore is limited to an allowlist (`TAPISAN_RESTORE_TOOLS`).
  Shell, HTTP and MCP tools receive placeholders by default.

Integrations
- Local proxy for OpenAI-compatible and Anthropic-compatible endpoints.
- Hermes Agent plugin, Claude Code plugin and launcher, Codex CLI profile and
  MCP server.
- Redaction fails closed: a request that cannot be inspected is not sent.

Accounting
- SQLite stats store and local dashboard reporting protected and residual
  characters by entity, country pack and host. No prompt text is stored.
