#!/usr/bin/env python3
"""Minimal stdio MCP server exposing TAPISAN to Codex.

No SDK, no dependencies: newline-delimited JSON-RPC 2.0 over stdin/stdout.

    codex mcp add tapisan -- python3 /path/to/tapisan_mcp.py

Tools:
    tapisan_scan    detect sensitive entities in text
    tapisan_redact  redact text and return the mapping-free result
    tapisan_stats   privacy accounting summary
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

_ROOT = Path(__file__).resolve().parent
for candidate in (_ROOT / "_vendor", _ROOT.parent):
    if candidate.is_dir() and str(candidate) not in sys.path:
        sys.path.insert(0, str(candidate))

from tapisan import __version__  # noqa: E402
from tapisan.pipeline import Pipeline  # noqa: E402
from tapisan.policy import Policy  # noqa: E402
from tapisan.stats import default_store  # noqa: E402

_PIPELINES: dict[str, Pipeline] = {}

TOOLS = [
    {
        "name": "tapisan_scan",
        "description": "Detect personal data and credentials in text before sending it to a model.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "text": {"type": "string", "description": "Text to inspect"},
                "countries": {
                    "type": "string",
                    "description": "Comma-separated country packs (MY,SG,US) or 'all'",
                    "default": "MY",
                },
            },
            "required": ["text"],
        },
    },
    {
        "name": "tapisan_redact",
        "description": "Return text with personal data replaced by stable local pseudonyms.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "text": {"type": "string"},
                "countries": {"type": "string", "default": "MY"},
            },
            "required": ["text"],
        },
    },
    {
        "name": "tapisan_stats",
        "description": "Privacy accounting: requests inspected, characters protected, residual leaks.",
        "inputSchema": {
            "type": "object",
            "properties": {"hours": {"type": "integer", "default": 24, "minimum": 1}},
        },
    },
]


def _pipeline(countries: str) -> Pipeline:
    key = countries or "MY"
    if key not in _PIPELINES:
        _PIPELINES[key] = Pipeline(policy=Policy(countries=key))
    return _PIPELINES[key]


def _call(name: str, arguments: dict) -> str:
    if name == "tapisan_scan":
        spans = _pipeline(arguments.get("countries", "MY")).analyze(str(arguments.get("text", "")))
        return json.dumps(
            {
                "count": len(spans),
                "spans": [
                    {
                        "entity_type": s.entity_type,
                        "start": s.start,
                        "end": s.end,
                        "score": round(s.score, 4),
                    }
                    for s in spans
                ],
            },
            ensure_ascii=False,
            indent=2,
        )
    if name == "tapisan_redact":
        result = _pipeline(arguments.get("countries", "MY")).redact(str(arguments.get("text", "")))
        # Never return items[].original: this tool's output is fed back to the
        # model, and the whole point is that the model does not see the values.
        return json.dumps(
            {"text": result.text, "stats": result.stats.to_dict()},
            ensure_ascii=False,
            indent=2,
        )
    if name == "tapisan_stats":
        hours = int(arguments.get("hours", 24) or 24)
        return json.dumps(default_store().summary(hours)["totals"], indent=2)
    raise ValueError(f"unknown tool {name}")


def _reply(request_id, result=None, error=None) -> None:
    payload = {"jsonrpc": "2.0", "id": request_id}
    if error is not None:
        payload["error"] = {"code": -32603, "message": str(error)}
    else:
        payload["result"] = result
    sys.stdout.write(json.dumps(payload, ensure_ascii=False) + "\n")
    sys.stdout.flush()


def main() -> int:
    for line in sys.stdin:
        line = line.strip()
        if not line:
            continue
        try:
            message = json.loads(line)
        except json.JSONDecodeError:
            continue
        method = message.get("method")
        request_id = message.get("id")
        if method == "initialize":
            _reply(
                request_id,
                {
                    "protocolVersion": "2024-11-05",
                    "capabilities": {"tools": {}},
                    "serverInfo": {"name": "tapisan", "version": __version__},
                },
            )
        elif method == "notifications/initialized":
            continue
        elif method == "ping":
            _reply(request_id, {})
        elif method == "tools/list":
            _reply(request_id, {"tools": TOOLS})
        elif method == "tools/call":
            params = message.get("params") or {}
            try:
                text = _call(params.get("name", ""), params.get("arguments") or {})
                _reply(request_id, {"content": [{"type": "text", "text": text}], "isError": False})
            except Exception as exc:
                _reply(request_id, {"content": [{"type": "text", "text": str(exc)}], "isError": True})
        elif request_id is not None:
            _reply(request_id, error=f"unsupported method {method}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
