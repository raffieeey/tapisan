# TAPISAN for Hermes

Redacts personal data from every outbound model request and restores it in the
response.

## Install

```bash
tapisan install hermes --apply
hermes plugins enable tapisan
```

The installer copies the plugin to `~/.hermes/plugins/tapisan` and vendors the
`tapisan` core into `~/.hermes/plugins/tapisan/_vendor/`, so no separate pip install is
needed inside the Hermes environment.

## Use

```
/tapisan                 status
/tapisan stats 24        traffic summary
/tapisan countries MY,SG switch packs
/tapisan scan <text>     dry-run detection
/tapisan tools           tools allowed to receive real values
/tapisan on | off        toggle for this process
```

## When redaction fails

Hermes middleware is fail-open: if a callback raises, Hermes sends the request
anyway. So this plugin does not raise while a request still has content in it.
If it cannot redact a request (a recognizer error, an unknown country pack in
`TAPISAN_COUNTRIES`, an unusable vault), the request is not sent and the turn
ends with:

```
TAPISAN blocked this model request: local redaction failed (ValueError).
Nothing was sent to the provider.
```

`/tapisan status` shows the cause. `/tapisan off` sends without protection.

`llm_execution` is the enforcement point. It forwards a request only if this
plugin redacted it; a request it has not seen is scanned first. Check the
behaviour against your Hermes version with:

```bash
HERMES_AGENT_SRC=~/.hermes/hermes-agent \
    /path/to/hermes/venv/bin/python scripts/hermes_host_probe.py
```

An execution middleware registered after TAPISAN can still replace the request.
If another plugin rewrites requests, TAPISAN has to be the last execution
middleware in the chain.

## Tool calls

Real values are restored into the assistant's text and into the arguments of
`read_file`, `write_file`, `patch`, `search_files`, `todo` and `clarify`. Every
other tool, including `terminal`, `web_extract`, `send_message` and MCP tools,
receives the surrogate, because its arguments can leave the machine.

```bash
export TAPISAN_RESTORE_TOOLS=default,terminal   # names or globs; also: *, none
```

`/tapisan status` lists the tools that had values kept back.

## What gets scanned

- `messages[].content` (string and content-block forms)
- system prompts
- tool call arguments and tool results
- nested JSON payloads, except protocol keys (`role`, `type`, `model`, `id`)

## What is stored

Only counters: entity types, character totals, latency, host and model. No
prompt text and no original values are written to the statistics database. The
mapping between a pseudonym and its real value lives in memory for the life of
the process. Set `TAPISAN_VAULT_DB` to persist it; that file holds ciphertext and
keyed digests, never the value.
