#!/usr/bin/env python3
"""Check the Hermes plugin against the real Hermes middleware, not a stand-in.

The unit tests call the plugin's hooks directly.  This script loads the plugin
with Hermes' own PluginManager and drives it through Hermes' own
``apply_llm_request_middleware`` and ``run_llm_execution_middleware``, because
the property that matters is decided by the host: when a callback fails, does
the request still reach the provider?

Run it with the Python that runs Hermes:

    HERMES_AGENT_SRC=~/.hermes/hermes-agent \\
        /path/to/hermes/venv/bin/python scripts/hermes_host_probe.py

It uses a throwaway HERMES_HOME and never touches a live profile.  Exit status
is 0 only if no scenario let the test NRIC reach the provider stand-in.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import tempfile
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
NRIC = "900101-14-5567"


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--repo", default=str(REPO), help="tapisan checkout to probe")
    parser.add_argument("--hermes", default=os.environ.get("HERMES_AGENT_SRC", "~/.hermes/hermes-agent"))
    args = parser.parse_args()
    repo = Path(args.repo).expanduser().resolve()
    hermes = Path(args.hermes).expanduser().resolve()

    scratch = Path(tempfile.mkdtemp(prefix="tapisan-host-probe-"))
    os.environ["HERMES_HOME"] = str(scratch / "home")
    os.environ["TAPISAN_DB"] = str(scratch / "stats.db")
    os.environ.pop("TAPISAN_COUNTRIES", None)
    (scratch / "home").mkdir()
    sys.dont_write_bytecode = True
    sys.path.insert(0, str(hermes))
    sys.path.insert(0, str(repo / "src"))

    from hermes_cli import plugins as pm
    from hermes_cli.middleware import apply_llm_request_middleware, run_llm_execution_middleware
    from hermes_cli.plugins_manifest import parse_manifest_file

    plugin_dir = repo / "integrations" / "hermes" / "tapisan_plugin"
    manifest = parse_manifest_file(plugin_dir / "plugin.yaml", plugin_dir, "user", "")
    manager = pm.PluginManager(scope_key=str(scratch))
    manager._load_plugin(manifest)
    manager._discovered = True
    loaded = manager._plugins["tapisan"]
    assert loaded.enabled and not loaded.error, loaded.error
    pm._delivery_manager = lambda: manager
    pm._ensure_plugins_discovered = lambda: manager
    plugin = loaded.module

    sent: list[str] = []

    def provider(request):
        """What the SDK call at the end of the chain would put on the wire."""
        sent.append(json.dumps(request, default=str))
        if not request.get("messages"):
            raise TypeError("Missing required arguments: 'messages' and 'model'")
        return {"choices": [{"index": 0, "message": {"role": "assistant", "content": "ok"}}]}

    def request():
        return {"model": "probe", "messages": [{"role": "user", "content": f"NRIC {NRIC}"}]}

    def turn(skip_request_hook: bool = False) -> dict:
        """One model call, the way agent/turn_api_request.py and turn_api_call.py make it."""
        sent.clear()
        context = {"session_id": "probe", "provider": "openai", "base_url": "https://api.openai.com"}
        payload = request()
        if not skip_request_hook:
            try:
                payload = apply_llm_request_middleware(payload, **context).payload
            except Exception:  # Hermes: "sending the request unmodified"
                pass
        outcome = "sent"
        try:
            run_llm_execution_middleware(payload, provider, **context)
        except Exception as exc:
            outcome = f"raised {type(exc).__name__}"
        return {
            "outcome": outcome,
            "provider_calls": len(sent),
            "nric_reached_provider": any(NRIC in body for body in sent),
        }

    def broken_detector():
        def boom(*a, **k):
            raise RuntimeError("recognizer exploded")

        plugin._pipeline().analyzer.analyze = boom

    def reset():
        plugin._state["pipeline"] = None
        os.environ.pop("TAPISAN_COUNTRIES", None)

    results = {}
    results["healthy request is redacted and sent"] = turn()

    broken_detector()
    results["detector raises"] = turn()
    results["detector raises, request hook skipped by host"] = turn(skip_request_hook=True)
    reset()

    os.environ["TAPISAN_COUNTRIES"] = "ZZ"  # a typo in configuration
    plugin._state["pipeline"] = None
    results["unknown country pack in TAPISAN_COUNTRIES"] = turn()
    reset()

    results["request hook skipped by host"] = turn(skip_request_hook=True)

    leaked = [name for name, result in results.items() if result["nric_reached_provider"]]
    print(json.dumps({"repo": str(repo), "results": results, "leaked": leaked}, indent=2))
    return 1 if leaked else 0


if __name__ == "__main__":
    raise SystemExit(main())
