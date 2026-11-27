# TAPISAN for OpenAI Codex CLI

There are two parts. A Codex profile routes model traffic through the TAPISAN
proxy, which redacts each request and restores values in the response. An MCP
server exposes `tapisan_scan`, `tapisan_redact` and `tapisan_stats` as tools Codex
can call on purpose.

## Install

```bash
tapisan install codex --apply
cp ~/.codex/tapisan/tapisan.config.toml ~/.codex/tapisan.config.toml
chmod +x ~/.codex/tapisan/bin/tapisan-codex

tapisan serve --openai-base https://chatgpt.com/backend-api/codex &
codex -p tapisan
```

Or use the launcher, which checks the proxy is up first:

```bash
~/.codex/tapisan/bin/tapisan-codex
```

## MCP tools

```bash
codex mcp add tapisan -- python3 ~/.codex/tapisan/tapisan_mcp.py
codex mcp list
```

## How the profile works

Codex 0.160 loads `~/.codex/tapisan.config.toml` when invoked with `-p tapisan`.
This separate file overlays the normal configuration without changing it. Do
not put a legacy `[profiles.tapisan]` table or `profile = "tapisan"` selector
in the main config: this version rejects that combination. The supplied
profile has top-level selection settings and provider/feature tables:

```toml
model_provider = "tapisan"
model = "gpt-6.1-sol"

[features]
enable_request_compression = false

[model_providers.tapisan]
name = "TAPISAN local proxy"
base_url = "http://127.0.0.1:8787/openai"
wire_api = "responses"
requires_openai_auth = true
```

Choose a model your account supports. For ChatGPT login, the proxy upstream is
`https://chatgpt.com/backend-api/codex`, and the local base above intentionally
has no `/v1`: Codex appends `/responses`. Compression is disabled so TAPISAN can
inspect the JSON body. The proxy forwards authorization without persisting it.

API-key use is a separate setup: use the default OpenAI API upstream, the local
base `http://127.0.0.1:8787/openai/v1`, and `env_key = "OPENAI_API_KEY"` instead
of `requires_openai_auth`. That route bills the API key, not the ChatGPT plan.

## Limits

- Streaming text is rehydrated chunk by chunk; a pseudonym split across chunks is
  buffered, so it is never mangled.
- Tool calls receive surrogates unless the tool is allowlisted. By default
  `apply_patch`, `update_plan` and `view_image` get real values; `shell` and MCP
  tools do not, because a shell command can send its arguments anywhere. Codex
  does most of its work through `shell`, so a command that needs a real value
  will see `[[...]]` until you run the proxy with
  `TAPISAN_RESTORE_TOOLS=default,shell` and accept that trade. `GET /api/config`
  lists, under `restore_denied`, the tool names your Codex build actually uses.
- A pseudonym split across streamed `arguments` deltas is buffered and restored
  whole, for allowlisted tools.
- Invalid JSON and JSON-redaction failures return `400` or `500` without
  forwarding the model content. Non-JSON/binary uploads are not automatically
  sanitized.
- Codex's own file reads are only protected when they flow through the model
  request; the proxy cannot stop Codex from uploading a file by another channel.

## OpenCode Go instead of a ChatGPT plan

Tested end to end. Codex needs the Responses API, which Go serves at
`/zen/go/v1/responses`, and Go routes on an `x-opencode-session` header.

```bash
tapisan serve --port 8792 --auth-as-x-api-key \
  --openai-base https://opencode.ai/zen/go &
```

Then a profile in `~/.codex/tapisan-go.config.toml`:

```toml
model_provider = "tapisan"
preferred_auth_method = "apikey"
model = "<a model your plan allows>"

[features]
enable_request_compression = false

[model_providers.tapisan]
name = "TAPISAN local proxy (OpenCode Go)"
base_url = "http://127.0.0.1:8792/openai/v1"
wire_api = "responses"
env_key = "OPENCODE_GO_API_KEY"
http_headers = { "x-opencode-session" = "<stable uuid>" }
```

`codex -p tapisan-go` then runs with TAPISAN in the path. Codex still prints
`codex_login` refresh errors for the ChatGPT login it also holds; they are
harmless and unrelated to this route.
