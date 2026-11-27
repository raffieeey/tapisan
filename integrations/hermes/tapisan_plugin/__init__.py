"""TAPISAN for Hermes.

Two middleware hooks do the work:

``llm_request``
    Rewrites every outbound provider payload: messages, system prompt, tool
    results and tool arguments are scanned and pseudonymised locally.
``llm_execution``
    Wraps the provider call.  It is the enforcement point: it forwards a request
    only if this plugin produced it, scans anything else, and restores real
    values in the response so the user sees "Ahmad", not ``[[PERSON_7F3A]]``.

Failing closed on a fail-open host
----------------------------------
Hermes middleware is fail-open by contract.  If a callback raises, Hermes logs a
warning and sends the request anyway; for ``llm_execution`` that holds whenever
the callback raises before calling ``next_call``.  So this plugin never raises
while a request with content in it is still on its way to the provider:

* a redaction failure in ``llm_request`` returns a content-free copy of the
  request and remembers that it was blocked;
* ``llm_execution`` refuses a blocked request by handing the chain an *empty*
  request and then raising :class:`TapisanBlocked`.  Whatever the host does
  next, there is nothing in that request to leak.

A ``/tapisan`` command reports status and live statistics.  Nothing is written to
disk except the metadata counters in ``~/.tapisan/tapisan.db``.
"""

from __future__ import annotations

import hashlib
import json
import os
import sys
import threading
import time
import traceback
from collections import OrderedDict
from pathlib import Path
from typing import Any

_VENDOR = Path(__file__).resolve().parent / "_vendor"
if _VENDOR.is_dir() and str(_VENDOR) not in sys.path:
    sys.path.insert(0, str(_VENDOR))

from tapisan import __version__  # noqa: E402
from tapisan.pipeline import Pipeline, withhold  # noqa: E402
from tapisan.policy import Policy  # noqa: E402
from tapisan.restore import ResponseRestorer  # noqa: E402
from tapisan.stats import default_store  # noqa: E402

_HELP = """TAPISAN: local PII firewall

/tapisan                 status
/tapisan stats [hours]   traffic summary (default 24h)
/tapisan on | off        enable or disable redaction for this process
/tapisan countries LIST  switch packs, e.g. MY,SG,US or all
/tapisan scan TEXT       show what would be detected in TEXT
/tapisan tools           tools allowed to receive real values
/tapisan dashboard       URL for the statistics dashboard"""

_state: dict[str, Any] = {
    "pipeline": None,
    "enabled": True,
    "blocked": 0,
    "last_block": "",
    "restore_denied": {},
}

_PROTECTED = "protected"
# Request keys the SDK uses to make the call and never sends: Hermes puts an
# ``httpx.Timeout`` or an HTTP client object here.  Everything else must be
# plain JSON, or the request is refused.
_TRANSPORT_KEYS = frozenset({"timeout", "http_client"})
_verdicts: "OrderedDict[str, str]" = OrderedDict()
_verdicts_lock = threading.Lock()
_MAX_VERDICTS = 512


class TapisanBlocked(ValueError):
    """A model request was withheld because it could not be sanitised.

    A ``ValueError`` on purpose: Hermes treats it as a local, non-retryable
    error and reports it, instead of backing off and retrying a request that
    will be blocked again.
    """


def _countries() -> str:
    return os.environ.get("TAPISAN_COUNTRIES", "MY")


def _pipeline() -> Pipeline:
    if _state["pipeline"] is None:
        policy = Policy(countries=_countries(), pdpa_sensitive=True)
        _state["pipeline"] = Pipeline(policy=policy, enabled=_state["enabled"])
    return _state["pipeline"]


def _session(kwargs: dict[str, Any]) -> str:
    return str(kwargs.get("session_id") or "hermes")


def _provider(request: dict[str, Any]) -> str:
    base = str(request.get("base_url") or os.environ.get("TAPISAN_PROVIDER") or "")
    if "anthropic" in base.lower():
        return "anthropic"
    if "openai" in base.lower():
        return "openai"
    return os.environ.get("TAPISAN_PROVIDER", "unknown")


# --------------------------------------------------------------------------- #
# Which requests has this plugin already dealt with?
# --------------------------------------------------------------------------- #
def _fingerprint(request: Any, session: str) -> str | None:
    """Identify a payload by content, so a deep copy made by the host still matches.

    Only plain JSON has a fingerprint.  An object or bytes value would have to
    be described by its type name, and two different objects would then match:
    such a request is always scanned again, which refuses it.
    """
    try:
        raw = json.dumps(_split_transport(request)[0], sort_keys=True, ensure_ascii=False)
    except Exception:
        return None
    return hashlib.sha256(f"{session}\x1f{raw}".encode("utf-8", "surrogatepass")).hexdigest()


def _remember(request: Any, session: str, verdict: str) -> None:
    key = _fingerprint(request, session)
    if key is None:
        return
    with _verdicts_lock:
        _verdicts[key] = verdict
        _verdicts.move_to_end(key)
        while len(_verdicts) > _MAX_VERDICTS:
            _verdicts.popitem(last=False)


def _verdict(request: Any, session: str) -> str | None:
    key = _fingerprint(request, session)
    if key is None:
        return None
    with _verdicts_lock:
        return _verdicts.get(key)


def _block_reason(exc: BaseException) -> str:
    """Describe a failure without quoting it: an exception message can contain the payload."""
    where = ""
    frames = traceback.extract_tb(exc.__traceback__)
    if frames:
        where = f" at {Path(frames[-1].filename).name}:{frames[-1].lineno}"
    _state["blocked"] += 1
    _state["last_block"] = f"{type(exc).__name__}{where}"
    return (
        f"TAPISAN blocked this model request: local redaction failed ({type(exc).__name__}). "
        "Nothing was sent to the provider. Run /tapisan status for the cause, "
        "or /tapisan off to send without protection."
    )


def _record(request: dict[str, Any], session: str, stats: Any, elapsed: float) -> None:
    # Accounting must never discard a rewrite that already happened.  If the
    # stats store fails, the redacted request still goes out.
    if not stats.spans:
        return
    try:
        default_store().record(
            host="hermes",
            provider=_provider(request),
            model=str(request.get("model") or ""),
            session=session,
            spans=stats.spans,
            by_entity=stats.by_entity,
            by_country=stats.by_country,
            chars_in=stats.chars_in,
            chars_out=stats.chars_out,
            chars_masked=stats.chars_masked,
            residual_spans=stats.residual_spans,
            residual_chars=stats.residual_chars,
            latency_ms=elapsed,
        )
    except Exception:
        pass


def _split_transport(request: Any) -> tuple[Any, dict[str, Any]]:
    """Separate the call options the SDK keeps local from the content it sends."""
    if not isinstance(request, dict):
        return request, {}
    content = {k: v for k, v in request.items() if k not in _TRANSPORT_KEYS}
    return content, {k: v for k, v in request.items() if k in _TRANSPORT_KEYS}


def _protect(request: dict[str, Any], session: str) -> dict[str, Any]:
    """Redact ``request``.  Raises if that is not possible; the caller blocks.

    A value that is not plain JSON (a tuple is converted) raises ``TypeError``:
    content that was never inspected must not be marked protected.
    """
    started = time.perf_counter()
    content, transport = _split_transport(request)
    redacted, stats = _pipeline().redact_obj(content, session_id=session)
    if transport:
        redacted = {**redacted, **transport}
    _remember(redacted, session, _PROTECTED)
    _record(request, session, stats, round((time.perf_counter() - started) * 1000.0, 1))
    return redacted


def _llm_request(request: dict[str, Any], **kwargs: Any) -> dict[str, Any] | None:
    if not _state["enabled"]:
        return None
    session = _session(kwargs)
    try:
        return {"request": _protect(request, session), "source": "tapisan"}
    except Exception as exc:
        # Returning None, or letting this escape, makes Hermes send the original.
        reason = _block_reason(exc)
        try:
            stub = withhold(request)
        except Exception:
            stub = {}
        _remember(stub, session, reason)
        return {"request": stub, "source": "tapisan", "reason": "blocked: redaction failed"}


def _refuse(next_call, reason: str):
    """Stop a request on a host that has no way to stop one.

    Raising before ``next_call`` would make Hermes continue with the request it
    already holds.  So the chain is given an empty request first.  The provider
    SDK rejects that locally; if anything downstream does answer, it answered an
    empty request.  Then the user is told why.
    """
    try:
        next_call({})
    except Exception:
        pass
    raise TapisanBlocked(reason)


def _restore(value: Any, pipeline: Pipeline, session: str, restorer: ResponseRestorer | None = None) -> Any:
    """Restore text inside plain JSON, OpenAI SDK objects and Anthropic blocks.

    Text is always restored.  Tool-call arguments are restored only for tools
    the policy allows; every other tool keeps the surrogate.
    """
    restorer = restorer or ResponseRestorer(pipeline, session)
    if isinstance(value, str):
        return restorer.text(value)
    if isinstance(value, list):
        return [_restore(item, pipeline, session, restorer) for item in value]
    if isinstance(value, dict):
        return restorer.restore(value)

    # OpenAI ChatCompletion: choices[].message.content / tool_calls[].function.arguments
    choices = getattr(value, "choices", None)
    if isinstance(choices, (list, tuple)):
        for choice in choices:
            message = getattr(choice, "message", None)
            if message is None:
                continue
            try:
                if isinstance(getattr(message, "content", None), (str, list)):
                    message.content = _restore(message.content, pipeline, session, restorer)
            except Exception:
                pass
            for call in getattr(message, "tool_calls", None) or []:
                function = getattr(call, "function", None)
                arguments = getattr(function, "arguments", None)
                if isinstance(arguments, str):
                    try:
                        function.arguments = restorer.tool_text(getattr(function, "name", None), arguments)
                    except Exception:
                        pass

    # Anthropic Message / content blocks
    content = getattr(value, "content", None)
    if isinstance(content, str):
        try:
            value.content = restorer.text(content)
        except Exception:
            pass
    elif isinstance(content, (list, tuple)):
        for block in content:
            text = getattr(block, "text", None)
            if isinstance(text, str):
                try:
                    block.text = restorer.text(text)
                except Exception:
                    pass
            block_input = getattr(block, "input", None)
            if isinstance(block_input, (dict, list, str)):
                try:
                    block.input = restorer.restore(
                        block_input, "input", getattr(block, "name", None), in_tool=True
                    )
                except Exception:
                    pass

    # Responses API objects.  An unnamed call stays unnamed: its type says what
    # kind of call it is, not which tool, so the policy must not see the type.
    arguments = getattr(value, "arguments", None)
    kind = getattr(value, "type", None)
    if isinstance(arguments, str) and isinstance(kind, str) and kind.endswith("_call"):
        try:
            value.arguments = restorer.tool_text(getattr(value, "name", None), arguments)
        except Exception:
            pass
    output = getattr(value, "output", None)
    if isinstance(output, (list, tuple)):
        try:
            value.output = _restore(list(output), pipeline, session, restorer)
        except Exception:
            pass
    return value


def _llm_execution(request: dict[str, Any], next_call, **kwargs: Any):
    if not _state["enabled"]:
        return next_call(request)
    session = _session(kwargs)
    verdict = _verdict(request, session)
    if verdict is None:
        # Not a payload the request hook produced: the hook was skipped, or
        # something changed the request afterwards.  Check it now.
        try:
            request = _protect(request, session)
            verdict = _PROTECTED
        except Exception as exc:
            verdict = _block_reason(exc)
    if verdict != _PROTECTED:
        _refuse(next_call, verdict)

    response = next_call(request)
    try:
        pipeline = _pipeline()
        restorer = ResponseRestorer(pipeline, session)
        restored = _restore(response, pipeline, session, restorer)
        for tool, count in restorer.denied.items():
            _state["restore_denied"][tool] = _state["restore_denied"].get(tool, 0) + count
        return restored
    except Exception:
        return response


def _on_post_tool_call(tool_name: str = "", result: Any = None, **kwargs: Any) -> None:
    """Observe tool output without touching the accounting stream.

    The authoritative protection event is recorded by ``llm_request`` when the
    tool result is actually assembled into a provider payload.  Recording it
    here as well would double-count spans and could report a leak for data that
    is later redacted, so this hook only keeps an in-process counter.
    """
    if not _state["enabled"] or not isinstance(result, str) or not result:
        return
    try:
        spans = _pipeline().analyze(result)
    except Exception:
        return  # an observer; the request path is where a failure is enforced
    if not spans:
        return
    _state.setdefault("tool_findings", {})
    for span in spans:
        bucket = _state["tool_findings"]
        bucket[span.entity_type] = bucket.get(span.entity_type, 0) + 1
    _state["tool_scans"] = _state.get("tool_scans", 0) + 1


def _handle_slash(raw_args: str) -> str:
    argv = raw_args.strip().split()
    if not argv or argv[0] in {"help", "-h", "--help"}:
        return _HELP
    cmd = argv[0].lower()

    if cmd == "on":
        _state["enabled"] = True
        _pipeline().enabled = True
        return "TAPISAN enabled: outbound requests are being redacted."
    if cmd == "off":
        _state["enabled"] = False
        _pipeline().enabled = False
        return "TAPISAN disabled for this process. Existing vault entries are kept."
    if cmd == "countries":
        if len(argv) < 2:
            return f"Countries: {', '.join(_pipeline().policy.countries)}"
        policy = Policy(countries=argv[1], pdpa_sensitive=True)
        _state["pipeline"] = Pipeline(policy=policy, enabled=_state["enabled"])
        return f"Country packs: {', '.join(policy.countries)}"
    if cmd == "scan":
        text = raw_args.split(" ", 1)[1] if " " in raw_args else ""
        if not text:
            return "Usage: /tapisan scan <text>"
        spans = _pipeline().analyze(text)
        if not spans:
            return "No sensitive entities detected."
        return "\n".join(f"{s.entity_type:<22} {s.score:.2f}  {s.text[:40]!r}" for s in spans)
    if cmd == "stats":
        hours = int(argv[1]) if len(argv) > 1 and argv[1].isdigit() else 24
        totals = default_store().summary(hours)["totals"]
        pct = totals.get("protection_pct")
        pct_text = f"{pct}%" if pct is not None else "n/a (no findings)"
        return (
            f"TAPISAN: last {hours}h\n"
            f"  requests        {totals['requests']}\n"
            f"  spans           {totals['spans']}\n"
            f"  protected chars {totals['protected_chars']:,} ({pct_text})\n"
            f"  leak chars      {totals['residual_chars']:,}\n"
            f"  tokens avoided  ~{totals['tokens_masked_est']:,}"
        )
    if cmd == "dashboard":
        return "Dashboard: run `tapisan serve` then open http://127.0.0.1:8787/"
    if cmd == "status":
        blocked = f"  blocked     {_state['blocked']} request(s)"
        if _state["last_block"]:
            blocked += f", last: {_state['last_block']}"
        try:
            pipeline = _pipeline()
        except Exception as exc:
            # A configuration error, not payload content, so it is safe to show.
            return (
                f"TAPISAN {__version__}: BLOCKING every request, cannot start "
                f"({type(exc).__name__}: {exc})\n{blocked}"
            )
        policy = pipeline.policy
        tools = "every tool" if "*" in policy.restore_tools else f"{len(policy.restore_tools)} tool(s)"
        kept = ", ".join(f"{tool} x{count}" for tool, count in sorted(_state["restore_denied"].items()))
        cache = pipeline.scan_cache.stats() if pipeline.scan_cache is not None else None
        cache_line = (
            f"{cache['hits']} hits, {cache['misses']} misses, {cache['evictions']} evictions, "
            f"{cache['rejected']} rejected, {cache['bytes']:,} bytes"
            if cache else "off"
        )
        return (
            f"TAPISAN {__version__}: {'on' if _state['enabled'] else 'off'}\n"
            f"  countries   {', '.join(policy.countries)}\n"
            f"  threshold   {policy.score_threshold}\n"
            f"  recognizers {len(pipeline.analyzer.recognizers)}\n"
            f"  vault       {pipeline.vault.stats()['entries']} entries\n"
            f"  restore     real values go to {tools}; kept as surrogates: {kept or 'none yet'}\n"
            f"  scan cache  {cache_line}\n"
            f"{blocked}"
        )
    if cmd == "tools":
        allowed = sorted(_pipeline().policy.restore_tools)
        return (
            "Tools that receive real values in their arguments "
            "(set TAPISAN_RESTORE_TOOLS to change):\n  " + (", ".join(allowed) or "none")
        )
    return f"Unknown subcommand: {cmd}\n\n{_HELP}"


def register(ctx) -> None:
    ctx.register_middleware("llm_request", _llm_request)
    ctx.register_middleware("llm_execution", _llm_execution)
    ctx.register_hook("post_tool_call", _on_post_tool_call)
    ctx.register_command(
        "tapisan",
        handler=_handle_slash,
        description="PII firewall status, statistics and scan.",
        args_hint="[status|stats|on|off|countries|scan|tools|dashboard]",
    )
