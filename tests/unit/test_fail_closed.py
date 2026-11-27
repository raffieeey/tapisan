"""The Hermes adapter must not send a request it could not sanitise.

Hermes middleware is fail-open by contract: when a callback raises, the host
logs a warning and sends the request anyway.  So "raise on error" is the bug,
not the fix.  These tests pin what the provider would actually receive.
"""

from __future__ import annotations

import copy
import importlib.util
import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
NRIC = "900101-14-5567"
REQUEST = {
    "model": "gpt-test",
    "messages": [
        {"role": "system", "content": "You are a loan officer."},
        {"role": "user", "content": f"NRIC {NRIC}"},
    ],
}


@pytest.fixture()
def plugin(monkeypatch, tmp_path):
    monkeypatch.setenv("TAPISAN_DB", str(tmp_path / "stats.db"))
    monkeypatch.delenv("TAPISAN_COUNTRIES", raising=False)
    path = ROOT / "integrations" / "hermes" / "tapisan_plugin" / "__init__.py"
    spec = importlib.util.spec_from_file_location("tapisan_plugin_fail_closed", path)
    module = importlib.util.module_from_spec(spec)
    sys.path.insert(0, str(ROOT / "src"))
    spec.loader.exec_module(module)
    return module


class Provider:
    """Stands in for the SDK call at the end of the Hermes execution chain."""

    def __init__(self) -> None:
        self.sent: list[str] = []

    def __call__(self, request):
        self.sent.append(json.dumps(request))
        if not request.get("messages"):
            raise TypeError("missing required argument: 'messages'")
        return {"choices": [{"message": {"role": "assistant", "content": "ok"}}]}


def _break_detector(plugin, monkeypatch) -> None:
    def boom(*args, **kwargs):
        raise RuntimeError("recognizer exploded")

    monkeypatch.setattr(plugin._pipeline().analyzer, "analyze", boom)


def test_request_hook_withholds_content_when_the_detector_fails(plugin, monkeypatch):
    _break_detector(plugin, monkeypatch)
    out = plugin._llm_request(copy.deepcopy(REQUEST), session_id="s")
    assert out is not None, "returning None tells Hermes to send the original request"
    request = out["request"]
    assert NRIC not in json.dumps(request)
    assert request["model"] == "gpt-test"
    assert [m["role"] for m in request["messages"]] == ["system", "user"]


def test_execution_hook_never_sends_a_request_that_was_blocked(plugin, monkeypatch):
    _break_detector(plugin, monkeypatch)
    out = plugin._llm_request(copy.deepcopy(REQUEST), session_id="s")
    provider = Provider()
    with pytest.raises(plugin.TapisanBlocked):
        plugin._llm_execution(out["request"], provider, session_id="s")
    assert provider.sent == ["{}"], "the chain may only ever see an empty request"


def test_execution_hook_redacts_when_the_request_hook_never_ran(plugin):
    provider = Provider()
    plugin._llm_execution(copy.deepcopy(REQUEST), provider, session_id="s")
    assert len(provider.sent) == 1
    assert NRIC not in provider.sent[0]
    assert "[[MY_NRIC_" in provider.sent[0]


def test_execution_hook_blocks_when_it_cannot_redact_either(plugin, monkeypatch):
    _break_detector(plugin, monkeypatch)
    provider = Provider()
    with pytest.raises(plugin.TapisanBlocked):
        plugin._llm_execution(copy.deepcopy(REQUEST), provider, session_id="s")
    assert provider.sent == ["{}"]


def test_a_config_typo_blocks_instead_of_silently_disabling_protection(plugin, monkeypatch):
    monkeypatch.setenv("TAPISAN_COUNTRIES", "ZZ")
    out = plugin._llm_request(copy.deepcopy(REQUEST), session_id="s")
    assert out is not None
    assert NRIC not in json.dumps(out["request"])
    provider = Provider()
    with pytest.raises(plugin.TapisanBlocked):
        plugin._llm_execution(out["request"], provider, session_id="s")
    assert all(NRIC not in sent for sent in provider.sent)


def test_protected_request_is_forwarded_once_and_unchanged(plugin):
    out = plugin._llm_request(copy.deepcopy(REQUEST), session_id="s")
    provider = Provider()
    # Hermes deep-copies the payload between the two hooks.
    plugin._llm_execution(copy.deepcopy(out["request"]), provider, session_id="s")
    assert provider.sent == [json.dumps(out["request"])]


def test_request_changed_after_redaction_is_scanned_again(plugin):
    """Another middleware may add content after TAPISAN's request hook has run."""
    out = plugin._llm_request(copy.deepcopy(REQUEST), session_id="s")
    request = copy.deepcopy(out["request"])
    request["messages"].append({"role": "user", "content": f"injected later: NRIC {NRIC}"})
    provider = Provider()
    plugin._llm_execution(request, provider, session_id="s")
    assert NRIC not in provider.sent[0]


def test_off_switch_is_an_explicit_pass_through(plugin):
    plugin._handle_slash("off")
    try:
        assert plugin._llm_request(copy.deepcopy(REQUEST), session_id="s") is None
        provider = Provider()
        plugin._llm_execution(copy.deepcopy(REQUEST), provider, session_id="s")
        assert provider.sent == [json.dumps(REQUEST)]
    finally:
        plugin._handle_slash("on")


def test_status_reports_blocked_requests(plugin, monkeypatch):
    _break_detector(plugin, monkeypatch)
    plugin._llm_request(copy.deepcopy(REQUEST), session_id="s")
    assert "blocked" in plugin._handle_slash("status")


# --------------------------------------------------------------------------- #
# Inside the engine: one failing recognizer is not "no findings"
# --------------------------------------------------------------------------- #
class _Exploding:
    name = "exploding"
    entity_type = "MY_NRIC"
    country = "MY"
    category = "identity"
    sensitivity = "high"

    def analyze(self, text, *, entities=None):
        raise RuntimeError(f"cannot handle {text!r}")


def test_a_failing_recognizer_stops_redaction_instead_of_being_skipped():
    """The engine used to skip a recognizer that raised and report what was left."""
    from tapisan import Pipeline, Policy
    from tapisan.analyzer import AnalyzerEngine
    from tapisan.analyzer.engine import RecognizerError
    from tapisan.anonymizer import Vault

    engine = AnalyzerEngine(["MY"], extra_recognizers=[_Exploding()])
    pipe = Pipeline(policy=Policy(countries=["MY"]), analyzer=engine, vault=Vault())
    with pytest.raises(RecognizerError) as caught:
        pipe.redact(f"NRIC {NRIC}")
    assert "exploding" in str(caught.value)
    assert NRIC not in str(caught.value), "the error must name the recognizer, not quote the payload"


def test_skipping_a_failing_recognizer_is_an_explicit_choice():
    from tapisan.analyzer import AnalyzerEngine

    engine = AnalyzerEngine(["MY"], extra_recognizers=[_Exploding()], strict=False)
    assert any(span.entity_type == "MY_NRIC" for span in engine.analyze(f"NRIC {NRIC}"))


def test_hermes_blocks_when_one_recognizer_fails(plugin, monkeypatch):
    engine = plugin._pipeline().analyzer
    monkeypatch.setattr(engine, "recognizers", [*engine.recognizers, _Exploding()])
    out = plugin._llm_request(copy.deepcopy(REQUEST), session_id="s")
    assert NRIC not in json.dumps(out["request"])
    provider = Provider()
    with pytest.raises(plugin.TapisanBlocked):
        plugin._llm_execution(out["request"], provider, session_id="s")
    assert provider.sent == ["{}"]


# --- values the plugin cannot inspect ---

class _Message:
    def __init__(self, content):
        self.role = "user"
        self.content = content


class _Timeout:
    """Stands in for the ``httpx.Timeout`` Hermes passes with the request."""


def test_a_tuple_of_messages_is_redacted_before_it_is_sent(plugin):
    request = {"model": "gpt-test", "messages": ({"role": "user", "content": f"NRIC {NRIC}"},)}
    provider = Provider()
    out = plugin._llm_request(copy.deepcopy(request), session_id="s")
    plugin._llm_execution(out["request"], provider, session_id="s")
    assert len(provider.sent) == 1
    assert NRIC not in provider.sent[0]


@pytest.mark.parametrize("content", [_Message(f"NRIC {NRIC}"), f"NRIC {NRIC}".encode()])
def test_content_that_is_not_plain_json_blocks_the_request(plugin, content):
    request = {"model": "gpt-test", "messages": [content if isinstance(content, _Message)
                                                 else {"role": "user", "content": content}]}
    sent: list = []

    def provider(req):
        sent.append(req)
        return {"choices": [{"message": {"role": "assistant", "content": "ok"}}]}

    with pytest.raises(plugin.TapisanBlocked):
        plugin._llm_execution(request, provider, session_id="s")
    assert sent == [{}], "the chain may only ever see an empty request"
    out = plugin._llm_request(request, session_id="s")
    with pytest.raises(plugin.TapisanBlocked):
        plugin._llm_execution(out["request"], provider, session_id="s")
    assert all(not req for req in sent)


def test_the_call_timeout_and_client_pass_through_without_blocking(plugin):
    timeout, client = _Timeout(), object()
    request = {**copy.deepcopy(REQUEST), "timeout": timeout, "http_client": client}
    seen: list = []

    def provider(req):
        seen.append(req)
        return {"choices": [{"message": {"role": "assistant", "content": "ok"}}]}

    out = plugin._llm_request(request, session_id="s")
    plugin._llm_execution(out["request"], provider, session_id="s")
    assert len(seen) == 1
    assert seen[0]["timeout"] is timeout
    assert seen[0]["http_client"] is client
    assert NRIC not in json.dumps({k: v for k, v in seen[0].items() if k not in ("timeout", "http_client")})
