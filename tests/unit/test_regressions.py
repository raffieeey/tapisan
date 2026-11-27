"""Regression tests for defects that were found and fixed.

Each test names the behaviour that was wrong, so a future refactor that
reintroduces it fails here rather than in production.
"""

from __future__ import annotations

import importlib.util
import json
import sys
from pathlib import Path

import pytest

from tapisan import Pipeline, Policy
from tapisan.anonymizer import Vault
from tapisan.policy import OperatorConfig
from tapisan.stats import StatsStore

ROOT = Path(__file__).resolve().parents[2]


# --------------------------------------------------------------------------- #
# Payload coverage
# --------------------------------------------------------------------------- #
def test_tool_input_name_and_id_are_redacted():
    """`name`/`id` were exempt everywhere, not just in tool schemas."""
    pipe = Pipeline(policy=Policy(countries=["MY"]))
    payload = {
        "tools": [{"type": "function", "function": {"name": "lookup", "description": "Find a customer"}}],
        "messages": [
            {
                "role": "assistant",
                "tool_calls": [
                    {
                        "id": "call_1",
                        "type": "function",
                        "function": {
                            "name": "lookup",
                            "arguments": json.dumps({"name": "Ahmad bin Ali", "id": "900101-14-5567"}),
                        },
                    }
                ],
            }
        ],
    }
    redacted, stats = pipe.redact_obj(payload)
    assert payload["tools"][0]["function"]["name"] == redacted["tools"][0]["function"]["name"]
    dumped = json.dumps(redacted)
    assert "900101-14-5567" not in dumped
    assert "Ahmad bin Ali" not in dumped
    assert stats.spans >= 2


# A provider-minted tool-call id can contain a digit run that passes a card
# checksum.  Pseudonymising it put `[[...]]` into the id, and Anthropic rejects
# any tool id outside [a-zA-Z0-9_-] with HTTP 400.
_CARD = "4111" + "1" * 12  # the standard Visa test number
_CALL_ID = f"call_5f2d{_CARD}eb3d"


@pytest.fixture(scope="module")
def card_pipe():
    pipe = Pipeline(policy=Policy(countries=["MY"]))
    # Guard the premise: the id really is detected when it is plain content.
    assert pipe.redact(_CALL_ID).text != _CALL_ID
    return pipe


def test_anthropic_tool_ids_reach_the_provider_unchanged(card_pipe):
    payload = {"messages": [
        {"role": "assistant", "content": [
            {"type": "tool_use", "id": _CALL_ID, "name": "lookup", "input": {"id": _CARD}}]},
        {"role": "user", "content": [
            {"type": "tool_result", "tool_use_id": _CALL_ID, "content": f"card {_CARD}"}]},
    ]}
    out, _ = card_pipe.redact_obj(payload, session_id="t")
    tool_use = out["messages"][0]["content"][0]
    tool_result = out["messages"][1]["content"][0]
    assert tool_use["id"] == _CALL_ID
    assert tool_result["tool_use_id"] == _CALL_ID
    # The call's arguments and result are still content.
    assert _CARD not in json.dumps(tool_use["input"])
    assert _CARD not in tool_result["content"]


def test_openai_chat_tool_ids_reach_the_provider_unchanged(card_pipe):
    payload = {"messages": [
        {"role": "assistant", "content": None, "tool_calls": [
            {"id": _CALL_ID, "type": "function", "function": {"name": "lookup", "arguments": "{}"}},
            # Some clients omit the type on a replayed call.
            {"id": _CALL_ID + "b", "function": {"name": "lookup", "arguments": "{}"}}]},
        {"role": "tool", "tool_call_id": _CALL_ID, "content": "ok"},
    ]}
    out, _ = card_pipe.redact_obj(payload, session_id="t")
    assert [c["id"] for c in out["messages"][0]["tool_calls"]] == [_CALL_ID, _CALL_ID + "b"]
    assert out["messages"][1]["tool_call_id"] == _CALL_ID


def test_responses_api_call_ids_reach_the_provider_unchanged(card_pipe):
    item_id = f"fc_{_CARD}"
    payload = {"input": [
        {"type": "function_call", "id": item_id, "call_id": _CALL_ID, "name": "lookup", "arguments": "{}"},
        {"type": "function_call_output", "call_id": _CALL_ID, "output": "ok"},
    ]}
    out, _ = card_pipe.redact_obj(payload, session_id="t")
    assert out["input"][0]["id"] == item_id
    assert out["input"][0]["call_id"] == _CALL_ID
    assert out["input"][1]["call_id"] == _CALL_ID


def test_gemini_function_ids_reach_the_provider_unchanged(card_pipe):
    payload = {"contents": [
        {"role": "model", "parts": [{"functionCall": {"id": _CALL_ID, "name": "lookup", "args": {}}}]},
        {"role": "user", "parts": [{"functionResponse": {"id": _CALL_ID, "name": "lookup", "response": {}}}]},
    ]}
    out, _ = card_pipe.redact_obj(payload, session_id="t")
    assert out["contents"][0]["parts"][0]["functionCall"]["id"] == _CALL_ID
    assert out["contents"][1]["parts"][0]["functionResponse"]["id"] == _CALL_ID


def test_an_id_outside_a_tool_call_is_still_scanned(card_pipe):
    payload = {"messages": [{"role": "user", "content": [
        {"type": "text", "text": "see record", "id": _CARD}]}]}
    out, _ = card_pipe.redact_obj(payload, session_id="t")
    assert out["messages"][0]["content"][0]["id"] != _CARD


def test_a_schema_node_with_a_list_type_and_an_id_is_accepted(card_pipe):
    """Draft-04 schemas carry ``id``; a union ``type`` is a list, not a name."""
    schema = {"id": "urn:lookup", "type": ["object", "null"], "properties": {}}
    payload = {"tools": [{"name": "lookup", "input_schema": schema}]}
    out, _ = card_pipe.redact_obj(payload, session_id="t")
    assert out["tools"][0]["input_schema"]["type"] == ["object", "null"]


def test_private_key_body_is_redacted():
    """only the PEM BEGIN marker was matched."""
    key = (
        "-----BEGIN RSA PRIVATE KEY-----\n"
        "MIIEowIBAAKCAQEA1234567890abcdefghijklmnopqrstuvwxyz\n"
        "ABCDEFGHIJKLMNOPQRSTUVWXYZ0987654321\n"
        "-----END RSA PRIVATE KEY-----"
    )
    pipe = Pipeline(policy=Policy(countries=["MY"]))
    result = pipe.redact(f"here is the key\n{key}\nthanks")
    assert "MIIEowIBAAKCAQEA" not in result.text
    assert "-----END RSA PRIVATE KEY-----" not in result.text
    assert result.stats.chars_masked >= len(key)


def test_large_payload_is_chunked_not_truncated():
    """strings over 1 MB were silently cut to their prefix."""
    pipe = Pipeline(policy=Policy(countries=["MY"]))
    padding = "a" * 250_000
    text = padding + " NRIC 900101-14-5567 END-SENTINEL"
    result = pipe.redact(text)
    assert "900101-14-5567" not in result.text
    assert result.text.endswith("END-SENTINEL")
    assert len(result.text) > 250_000


# --------------------------------------------------------------------------- #
# Session isolation
# --------------------------------------------------------------------------- #
def test_sessions_do_not_share_tokens():
    """one session could restore another session's token."""
    pipe = Pipeline(policy=Policy(countries=["MY"]))
    a = pipe.redact("NRIC 900101-14-5567", session_id="A")
    b = pipe.redact("NRIC 900101-14-5567", session_id="B")
    assert a.text != b.text
    assert pipe.restore(a.text, session_id="A") == "NRIC 900101-14-5567"
    assert "[[" in pipe.restore(a.text, session_id="B")


def test_vault_case_sensitive_values_are_distinct():
    """casefolding collapsed `AbC` and `abc` into one token."""
    vault = Vault()
    upper = vault.tokenise("API_KEY", "AbCdef123456")
    lower = vault.tokenise("API_KEY", "abcdef123456")
    assert upper != lower


# --------------------------------------------------------------------------- #
# Accounting
# --------------------------------------------------------------------------- #
def test_partial_mask_reports_only_the_masked_characters():
    """masking 1 of 14 characters reported 14 protected."""
    pipe = Pipeline(
        policy=Policy(
            countries=["MY"],
            operators={"MY_NRIC": OperatorConfig("mask", {"chars_to_mask": 1, "masking_char": "*"})},
        )
    )
    result = pipe.redact("NRIC 900101-14-5567")
    assert result.stats.chars_masked == 1
    assert result.stats.residual_chars == 13


def test_empty_summary_is_unmeasured_not_perfect(tmp_path):
    """an empty dashboard used to display 100% protected."""
    store = StatsStore(tmp_path / "stats.db")
    totals = store.summary(24)["totals"]
    assert totals["protection_pct"] is None
    assert totals["leak_pct"] is None


# --------------------------------------------------------------------------- #
# Persistence
# --------------------------------------------------------------------------- #
def test_sqlite_vault_survives_reopen(tmp_path):
    """SqliteVault never persisted mappings."""
    pytest.importorskip("cryptography")
    from tapisan.anonymizer import SqliteVault

    path = tmp_path / "vault.db"
    first = SqliteVault(path, key=b"test-key")
    token = first.tokenise("MY_NRIC", "900101-14-5567", "s1")
    first.close()

    second = SqliteVault(path, key=b"test-key")
    assert second.restore(token, "s1") == "900101-14-5567"
    assert second.tokenise("MY_NRIC", "900101-14-5567", "s1") == token
    second.close()


# --------------------------------------------------------------------------- #
# Streaming
# --------------------------------------------------------------------------- #
def test_stream_restorer_holds_a_single_opening_bracket():
    """text ending in `[` or `[[` lost its tail."""
    from tapisan.proxy.server import StreamRestorer

    pipe = Pipeline(policy=Policy(countries=["MY"]))
    token = pipe.redact("NRIC 900101-14-5567").text.split()[-1]
    restorer = StreamRestorer(pipe, session_id="default")
    out = []
    for char in token:
        out.append(restorer.feed(char))
    out += restorer.flush()
    assert "".join(out) == "900101-14-5567"


def test_stream_restorer_restores_split_tool_arguments():
    """`function.arguments` deltas were never rehydrated."""
    from tapisan.proxy.server import StreamRestorer

    pipe = Pipeline(policy=Policy(countries=["MY"]))
    token = pipe.redact("NRIC 900101-14-5567").text.split()[-1]
    restorer = StreamRestorer(pipe, session_id="default")
    first = restorer.feed_tool((0, "arguments"), f'{{"id":"{token[:6]}')
    second = restorer.feed_tool((0, "arguments"), f'{token[6:]}"}}')
    assert "900101-14-5567" in first + second
    assert "[[MY_NRIC_" not in first + second


# --------------------------------------------------------------------------- #
# Integrations
# --------------------------------------------------------------------------- #
def _load_hermes_plugin():
    path = ROOT / "integrations" / "hermes" / "tapisan_plugin" / "__init__.py"
    spec = importlib.util.spec_from_file_location("tapisan_plugin_test", path)
    module = importlib.util.module_from_spec(spec)
    sys.path.insert(0, str(ROOT / "src"))
    spec.loader.exec_module(module)
    return module


def test_hermes_plugin_restores_openai_sdk_objects():
    """restoration missed choices[].message.content."""
    plugin = _load_hermes_plugin()
    pipe = Pipeline(policy=Policy(countries=["MY"]))
    token = pipe.redact("NRIC 900101-14-5567").text.split()[-1]

    class Message:
        def __init__(self):
            self.content = token

    class Choice:
        def __init__(self):
            self.message = Message()

    class Completion:
        def __init__(self):
            self.choices = [Choice()]

    restored = plugin._restore(Completion(), pipe, "default")
    assert restored.choices[0].message.content == "900101-14-5567"


def test_hermes_plugin_restores_anthropic_blocks():
    plugin = _load_hermes_plugin()
    pipe = Pipeline(policy=Policy(countries=["MY"]))
    token = pipe.redact("NRIC 900101-14-5567").text.split()[-1]

    class Block:
        def __init__(self):
            self.text = token

    class Message:
        def __init__(self):
            self.content = [Block()]

    restored = plugin._restore(Message(), pipe, "default")
    assert restored.content[0].text == "900101-14-5567"


def test_mcp_redact_never_returns_the_original():
    """the MCP tool returned items[].original to the model."""
    path = ROOT / "integrations" / "codex" / "tapisan_mcp.py"
    spec = importlib.util.spec_from_file_location("tapisan_mcp_test", path)
    module = importlib.util.module_from_spec(spec)
    sys.path.insert(0, str(ROOT / "src"))
    spec.loader.exec_module(module)
    output = module._call("tapisan_redact", {"text": "NRIC 900101-14-5567", "countries": "MY"})
    assert "900101-14-5567" not in output
    assert "[[MY_NRIC_" in output


def test_stats_failure_does_not_discard_the_redaction(monkeypatch):
    """an accounting error used to fall back to the original request."""
    plugin = _load_hermes_plugin()

    class Boom:
        def record(self, *args, **kwargs):
            raise OSError("disk full")

    monkeypatch.setattr(plugin, "default_store", lambda: Boom())
    out = plugin._llm_request(
        {"model": "gpt", "messages": [{"role": "user", "content": "NRIC 900101-14-5567"}]},
        session_id="s",
    )
    assert "900101-14-5567" not in json.dumps(out)
    assert "[[MY_NRIC_" in json.dumps(out)


def test_dashboard_escapes_event_fields():
    """stored XSS through host/provider/entity values."""
    html = (ROOT / "src" / "tapisan" / "dashboard" / "index.html").read_text(encoding="utf-8")
    assert "const esc =" in html
    for needle in ("esc(r.host", "esc(r.provider", "esc(e.entity_type)", "esc(v)"):
        assert needle in html, f"dashboard no longer escapes {needle}"


def test_bench_rejects_a_gold_literal_that_is_not_in_the_text(tmp_path):
    sys.path.insert(0, str(ROOT))
    from bench.run import evaluate

    cases = [{"id": "x", "countries": "MY", "text": "nothing here", "spans": [["MY_NRIC", "900101-14-5567"]]}]
    with pytest.raises(ValueError):
        evaluate(cases, "MY")


# --- false positives found by running the detector over real agent traffic ---

@pytest.fixture(scope="module")
def engine():
    from tapisan.analyzer import AnalyzerEngine

    return AnalyzerEngine(["MY"])


def _entities(engine, text):
    return {(span.entity_type, text[span.start:span.end]) for span in engine.analyze(text, country="MY")}


def test_developer_verb_convert_is_not_a_religion(engine):
    found = _entities(engine, "We should convert the image to PNG before upload.")
    assert not any(entity == "MY_RELIGION" for entity, _ in found)


def test_bare_party_acronym_needs_political_context(engine):
    assert not any(entity == "MY_POLITICAL_OPINION" for entity, _ in _entities(engine, "MCA is an acronym in code."))
    assert not any(entity == "MY_POLITICAL_OPINION" for entity, _ in _entities(engine, "UMNO held its AGM."))
    assert any(entity == "MY_POLITICAL_OPINION" for entity, _ in _entities(engine, "UMNO party members voted."))


def test_honorifics_alone_are_not_a_person(engine):
    assert _entities(engine, "Prof Dr") == set()
    assert any(entity == "PERSON" for entity, _ in _entities(engine, "Tan Sri Muhyiddin will chair."))


def test_responses_api_item_ids_reach_the_provider_unchanged(card_pipe):
    """Replayed reasoning and message items, item references and the response chain id."""
    payload = {"previous_response_id": f"resp_{_CARD}", "input": [
        {"type": "reasoning", "id": f"rs_{_CARD}", "summary": [], "encrypted_content": f"gAAA{_CARD}=="},
        {"type": "message", "id": f"msg_{_CARD}", "role": "assistant",
         "content": [{"type": "output_text", "text": f"card {_CARD}"}]},
        {"type": "item_reference", "id": f"rs_{_CARD}"},
        {"role": "user", "content": f"my card is {_CARD}"},
    ]}
    out, _ = card_pipe.redact_obj(payload, session_id="t")
    assert out["previous_response_id"] == f"resp_{_CARD}"
    assert out["input"][0]["id"] == f"rs_{_CARD}"
    assert out["input"][0]["encrypted_content"] == f"gAAA{_CARD}=="
    assert out["input"][1]["id"] == f"msg_{_CARD}"
    assert out["input"][2]["id"] == f"rs_{_CARD}"
    # The content of those items is still content.
    assert _CARD not in out["input"][1]["content"][0]["text"]
    assert _CARD not in out["input"][3]["content"]


def test_anthropic_thinking_signatures_reach_the_provider_unchanged(card_pipe):
    payload = {"messages": [{"role": "assistant", "content": [
        {"type": "thinking", "thinking": f"the card is {_CARD}", "signature": f"EqQB{_CARD}"},
        {"type": "redacted_thinking", "data": f"EmwK{_CARD}"},
        {"type": "text", "text": "done"},
    ]}]}
    out, _ = card_pipe.redact_obj(payload, session_id="t")
    blocks = out["messages"][0]["content"]
    assert blocks[0]["signature"] == f"EqQB{_CARD}"
    assert blocks[1]["data"] == f"EmwK{_CARD}"
    assert _CARD not in blocks[0]["thinking"]


def test_a_signature_or_data_key_outside_its_block_is_still_scanned(card_pipe):
    payload = {"messages": [{"role": "user", "content": [
        {"type": "text", "text": "form", "signature": _CARD, "data": _CARD}]}]}
    out, _ = card_pipe.redact_obj(payload, session_id="t")
    block = out["messages"][0]["content"][0]
    assert block["signature"] != _CARD
    assert block["data"] != _CARD
