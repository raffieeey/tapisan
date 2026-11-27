# TAPISAN for Claude Code

A plugin plus a launcher. The launcher is the enforcement point; the plugin adds
the `/tapisan` command, a pre-flight guard and a skill so Claude knows how to behave
around personal data.

## Install

```bash
tapisan install claude-code --apply
chmod +x ~/.claude/plugins/tapisan/bin/tapisan-claude
tapisan serve &
```

Start a protected session:

```bash
~/.claude/plugins/tapisan/bin/tapisan-claude
```

or load the plugin in an existing session:

```bash
claude --plugin-dir ~/.claude/plugins/tapisan
```

## Why the launcher uses a proxy

Claude Code hooks can observe and block, but they cannot rewrite an outbound
prompt. Redaction therefore happens in the local proxy:

```
claude ──▶ http://127.0.0.1:8787/anthropic ──▶ api.anthropic.com
                    │
                    ├─ redact request
                    ├─ restore response
                    └─ record counters
```

`ANTHROPIC_BASE_URL` is the supported switch; no patching of Claude Code is
involved.

## Other Anthropic-compatible endpoints

OpenCode Go is tested. Its key is not an Anthropic key, so this Claude Code
version rejects it in `ANTHROPIC_AUTH_TOKEN`; use `apiKeyHelper` instead. Go also
needs an `x-opencode-session` header, and authenticates with `x-api-key` while
Claude Code sends a bearer, so the proxy translates the header.

```bash
# 1. proxy in front of Go, translating the auth header
tapisan serve --port 8792 --auth-as-x-api-key \
  --anthropic-base https://opencode.ai/zen/go &

# 2. a settings file that hands Claude Code the key without validating it
cat > ~/.claude/tapisan-go.json <<'JSON'
{
  "apiKeyHelper": "printenv OPENCODE_GO_API_KEY",
  "env": {
    "ANTHROPIC_BASE_URL": "http://127.0.0.1:8792/anthropic",
    "ANTHROPIC_CUSTOM_HEADERS": "x-opencode-session: <stable uuid for this conversation>",
    "CLAUDE_CODE_DISABLE_UNKNOWN_MODEL_WINDOW_ENFORCEMENT": "1"
  }
}
JSON

# 3. run
tapisan-claude --settings ~/.claude/tapisan-go.json --model <a model your plan allows>
```

`CLAUDE_CODE_DISABLE_UNKNOWN_MODEL_WINDOW_ENFORCEMENT` silences the context-window
warning for a model Claude Code does not know. Keep the session id stable for the
whole conversation: Go uses it for routing.

## Hooks

- `UserPromptSubmit` blocks a prompt that contains a live-looking credential
  (exit 2 with an explanation) and records PII counters.
- `PostToolUse` records what tool output contained, so the dashboard can show
  whether leaks come from prompts, files or command output.

Hooks fail open: if the `tapisan` package is missing, they exit 0 silently rather
than breaking the session.

## Tool calls

The proxy restores real values into Claude's text and into the arguments of
`Read`, `Write`, `Edit`, `MultiEdit`, `NotebookEdit`, `Glob`, `Grep`, `LS`,
`TodoWrite`, `AskUserQuestion` and `ExitPlanMode`. `Bash`, `WebFetch`,
`WebSearch`, `Task` and MCP tools receive the surrogate, so a command such as
`curl ...?id=[[MY_NRIC_7F3A]]` is never turned back into a real NRIC.

If a shell command needs the real value, allow the tool and accept the risk:

```bash
TAPISAN_RESTORE_TOOLS=default,Bash tapisan serve
```

`GET /api/config` reports `restore_denied`: how many values were kept back, per
tool.

If the proxy cannot inspect a request it answers `400` or `500` itself and
forwards nothing.

## Limits

- Neither the hook nor the proxy sanitizes inline images, audio or binary
  uploads. Redact files first with `tapisan redact-image` (or keep them out of
  sensitive sessions).
- Bash output that Claude reads is only counted, not rewritten, by the hook; the
  proxy rewrites it when it is placed in the next model request.
