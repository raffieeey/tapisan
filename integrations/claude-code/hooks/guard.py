#!/usr/bin/env python3
"""Claude Code hook: pre-flight scan and accounting.

Claude Code hooks cannot rewrite the prompt, so this hook does two things it can
do honestly:

1. block a prompt that contains a **critical credential** (exit 2, message on
   stderr) before it is sent, and
2. record PII counters for the dashboard.

The actual redaction happens in the local proxy, which the `tapisan-claude` launcher
puts in front of the Anthropic API.

If TAPISAN is not importable the hook exits 0 and says nothing: a privacy tool must
never break the agent it is supposed to protect.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

_PLUGIN_ROOT = Path(__file__).resolve().parent.parent
for candidate in (_PLUGIN_ROOT / "_vendor", _PLUGIN_ROOT.parent):
    if candidate.is_dir() and str(candidate) not in sys.path:
        sys.path.insert(0, str(candidate))

try:
    from tapisan.pipeline import Pipeline
    from tapisan.policy import Policy
    from tapisan.stats import default_store
except Exception:  # pragma: no cover - optional dependency
    sys.exit(0)

CRITICAL = {
    "PRIVATE_KEY",
    "AWS_ACCESS_KEY",
    "GITHUB_TOKEN",
    "OPENAI_KEY",
    "ANTHROPIC_KEY",
    "GOOGLE_API_KEY",
    "SLACK_TOKEN",
    "STRIPE_KEY",
    "BEARER_TOKEN",
}


def main() -> int:
    mode = sys.argv[1] if len(sys.argv) > 1 else "prompt"
    try:
        event = json.load(sys.stdin)
    except json.JSONDecodeError:
        return 0

    text = event.get("prompt") if mode == "prompt" else json.dumps(event.get("tool_input") or event.get("tool_response") or "")
    if not text:
        return 0

    pipeline = Pipeline(policy=Policy(countries="MY"))
    spans = pipeline.analyze(str(text))
    critical = [s for s in spans if s.entity_type in CRITICAL]

    try:
        default_store().record(
            host="claude-code",
            provider="hook",
            model=str(event.get("tool_name") or "prompt"),
            session=str(event.get("session_id") or "default"),
            spans=len(spans),
            by_entity=_counts(spans),
            chars_in=len(str(text)),
            chars_masked=sum(s.length for s in spans if s.entity_type in CRITICAL),
            residual_spans=len(spans),
            residual_chars=sum(s.length for s in spans),
        )
    except Exception:
        pass

    if mode == "prompt" and critical:
        kinds = ", ".join(sorted({s.entity_type for s in critical}))
        print(
            f"TAPISAN blocked this prompt: it contains what looks like a live credential ({kinds}). "
            "Remove it, or store it outside the conversation.",
            file=sys.stderr,
        )
        return 2
    return 0


def _counts(spans) -> dict[str, int]:
    out: dict[str, int] = {}
    for span in spans:
        out[span.entity_type] = out.get(span.entity_type, 0) + 1
    return out


if __name__ == "__main__":
    raise SystemExit(main())
