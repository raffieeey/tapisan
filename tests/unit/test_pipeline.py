"""Pipeline: payload walking, residual measurement and restoration."""

from __future__ import annotations

import json

import pytest

from tapisan import Pipeline, Policy


def test_round_trip_restores_exactly():
    pipe = Pipeline(policy=Policy(countries=["MY"]))
    text = "Encik Ahmad, NRIC 900101-14-5567, +60 12-345 6789."
    result = pipe.redact(text)
    assert "900101-14-5567" not in result.text
    assert result.stats.residual_spans == 0
    assert pipe.restore(result.text) == text


def test_openai_payload_is_redacted_and_structure_preserved():
    pipe = Pipeline(policy=Policy(countries=["MY"]))
    payload = {
        "model": "gpt-6.1",
        "messages": [
            {"role": "system", "content": "You are a loan officer."},
            {"role": "user", "content": [{"type": "text", "text": "NRIC 900101-14-5567"}]},
            {"role": "tool", "tool_call_id": "call_1", "content": "phone +60 12-345 6789"},
        ],
        "tools": [{"type": "function", "function": {"name": "lookup", "description": "Find by NRIC"}}],
    }
    redacted, stats = pipe.redact_obj(payload)
    assert redacted["model"] == "gpt-6.1"
    assert redacted["messages"][0]["role"] == "system"
    assert redacted["messages"][2]["tool_call_id"] == "call_1"
    assert "900101-14-5567" not in json.dumps(redacted)
    assert "[[MY_NRIC_" in json.dumps(redacted)
    assert stats.spans >= 2


def test_anthropic_payload_blocks():
    pipe = Pipeline(policy=Policy(countries=["MY"]))
    payload = {
        "model": "claude-sonnet-4-6",
        "system": [{"type": "text", "text": "Handle NRIC 900101-14-5567 carefully."}],
        "messages": [
            {"role": "user", "content": [{"type": "text", "text": "Call +60 12-345 6789."}]}
        ],
    }
    redacted, stats = pipe.redact_obj(payload)
    dumped = json.dumps(redacted)
    assert "900101-14-5567" not in dumped
    assert "+60 12-345 6789" not in dumped
    assert stats.spans >= 2


def test_base64_images_are_untouched():
    pipe = Pipeline(policy=Policy(countries=["MY"]))
    image = "data:image/png;base64,iVBORw0KGgoAAAANSUhEUg=="
    payload = {"messages": [{"role": "user", "content": [{"type": "image_url", "image_url": {"url": image}}]}]}
    redacted, _ = pipe.redact_obj(payload)
    assert redacted["messages"][0]["content"][0]["image_url"]["url"] == image


def test_disabled_pipeline_is_a_passthrough():
    pipe = Pipeline(policy=Policy(countries=["MY"]), enabled=False)
    payload = {"messages": [{"role": "user", "content": "NRIC 900101-14-5567"}]}
    redacted, stats = pipe.redact_obj(payload)
    assert redacted == payload
    assert stats.spans == 0


def test_keep_operator_is_reported_as_a_leak():
    # A policy that keeps values must be reported as a leak, not as protection.
    pipe = Pipeline(policy=Policy(countries=["MY"], operators={"MY_NRIC": _keep()}))
    result = pipe.redact("NRIC 900101-14-5567")
    assert result.items == []
    assert result.stats.chars_masked == 0
    assert result.stats.residual_spans == 1
    assert result.stats.residual_chars == 14


def _keep():
    from tapisan.policy import OperatorConfig

    return OperatorConfig("keep")


# --- structured-field gaps found by adversarial QA ---

@pytest.fixture()
def pipe():
    return Pipeline(policy=Policy(countries=["MY"]))


def test_tool_description_is_scanned(pipe):
    payload = {"model": "m", "messages": [{"role": "user", "content": "hi"}],
               "tools": [{"type": "function", "function": {"name": "lookup",
                                                          "description": "customer NRIC 900101-14-5567",
                                                          "parameters": {"type": "object"}}}]}
    out, stats = pipe.redact_obj(payload, session_id="desc")
    assert "900101-14-5567" not in str(out)
    assert stats.spans >= 1


def test_numeric_identifier_is_not_forwarded_raw(pipe):
    out, _stats = pipe.redact_obj({"model": "m", "customer_nric": 900101145567}, session_id="num")
    assert "900101145567" not in str(out)


def test_personal_data_as_a_field_name_is_refused(pipe):
    import pytest as _pytest

    with _pytest.raises(ValueError):
        pipe.redact_obj({"profile": {"900101-14-5567": "record"}}, session_id="key")


# --- what the payload walker must not skip ---

NRIC = "900101-14-5567"


def _tool_use(tool_input) -> dict:
    return {"model": "m", "messages": [{"role": "assistant", "content": [
        {"type": "tool_use", "id": "t1", "name": "lookup", "input": tool_input}]}]}


def test_embedded_json_with_a_duplicate_key_is_scanned_as_written(pipe):
    """The parsed view keeps only the last value; the original text keeps both."""
    tool_result = '{"customer":{"nric":"%s","nric":null}}' % NRIC
    payload = {"messages": [{"role": "user", "content": [
        {"type": "tool_result", "tool_use_id": "t1", "content": tool_result}]}]}
    out, stats = pipe.redact_obj(payload, session_id="dup")
    assert NRIC not in json.dumps(out)
    assert stats.spans >= 1


def test_a_one_line_embedded_chat_speaker_is_redacted(pipe):
    """A one-line value is scanned on its own, so its speaker keeps its anchor."""
    for line in ("[10:42] Anushka: ok", "[24/11/2026,\u202f14:03] Avani: hello"):
        tool_result = json.dumps(line)
        payload = {"messages": [{"role": "tool", "tool_call_id": "c1",
                                 "content": '{"text": %s}' % tool_result}]}
        out, stats = pipe.redact_obj(payload, session_id="chat1")
        assert stats.spans >= 1
        assert "Anushka" not in json.dumps(out)
        assert "Avani" not in json.dumps(out)


def test_a_duplicate_key_document_handed_to_redact_json_keeps_its_label_context(pipe):
    """The pairs walk scans every value with its key, as an embedded document."""
    out, stats = pipe.redact_json('{"Penerima":"Kumaresh Velappan","Penerima":null}',
                                  session_id="rj1")
    assert "Kumaresh Velappan" not in out
    assert stats.spans >= 1


def test_redact_json_walks_an_array_of_duplicate_key_documents(pipe):
    """The top level can be an array; each object keeps its pairs."""
    raw = '[{"Penerima":"Kumaresh Velappan","Penerima":"ok"}]'
    out, stats = pipe.redact_json(raw, session_id="rj2")
    assert "Kumaresh Velappan" not in out
    assert out.count('"Penerima"') == 2
    assert stats.spans >= 1


def test_redact_json_walks_a_json_string_nested_in_a_value(pipe):
    """A value that itself holds JSON is decoded and walked with its fields."""
    raw = '{"text":"{\\"Penerima\\":\\"Kumaresh Velappan\\"}","text":"ok"}'
    out, stats = pipe.redact_json(raw, session_id="rj3")
    assert "Kumaresh Velappan" not in out
    assert out.count('"text"') == 2
    assert stats.spans >= 1


def test_redact_json_reads_a_unique_key_document_with_its_field_labels(pipe):
    """The document is data, so every field label is detector context."""
    out, stats = pipe.redact_json('{"Penerima":"Kumaresh Velappan"}', session_id="rj4")
    assert "Kumaresh Velappan" not in out
    assert stats.spans >= 1


def test_redact_json_redacts_a_duplicate_key_document_as_written(pipe):
    """Not the parsed view, which silently dropped the first value."""
    out, _ = pipe.redact_json('{"note": "NRIC %s", "note": "hello"}' % NRIC, session_id="dup")
    assert NRIC not in out
    assert "[[MY_NRIC_" in out
    assert '"hello"' in out


def test_escaped_identifier_inside_a_duplicate_key_document_is_redacted(pipe):
    """The pairs are decoded like any embedded document, so the NRIC is rewritten."""
    tool_result = '{"customer":{"nric":"%s","nric":null}}' % NRIC.replace("-", "\\u002d")
    payload = {"messages": [{"role": "user", "content": [
        {"type": "tool_result", "tool_use_id": "t1", "content": tool_result}]}]}
    out, _ = pipe.redact_obj(payload, session_id="esc")
    inner = out["messages"][0]["content"][0]["content"]
    assert NRIC not in json.dumps(json.loads(inner, object_pairs_hook=list))
    assert "[[MY_NRIC_" in inner
    assert inner.count('"nric"') == 2


# A name found only by its field: a role label, a signature, the "nama" label,
# a chat speaker. Each shape is checked with a duplicate key, with its value
# written in unicode escapes, and without the duplicate as the control.
CONTEXT_NAME = "Kumaresh Velappan"
CONTEXT_SHAPES = {
    "role field": ("Penerima", CONTEXT_NAME),
    "numbered role field": ("Saksi 1", CONTEXT_NAME),
    "signature": ("body", "Terima kasih atas bantuan.\n\nRegards,\n" + CONTEXT_NAME),
    "nama label": ("nama", CONTEXT_NAME),
    "chat speaker": ("transcript", "[10:42] %s: dah sampai\n[10:43] Aisyah: ok" % CONTEXT_NAME),
}


def _context_document(key: str, value: str, *, duplicate: bool, escaped: bool) -> str:
    written = json.dumps(value)
    if escaped:
        written = written.replace(CONTEXT_NAME, "".join("\\u%04x" % ord(c) for c in CONTEXT_NAME))
    pairs = [f'"{key}": {written}', '"id": 7'] + ([f'"{key}": null'] if duplicate else [])
    return '{"record": {' + ", ".join(pairs) + "}}"


def _tool_payload(path: str, content: str) -> dict:
    if path == "anthropic":
        return {"messages": [{"role": "user", "content": [
            {"type": "tool_result", "tool_use_id": "t1", "content": content}]}]}
    return {"messages": [{"role": "tool", "tool_call_id": "call_1", "content": content}]}


def _tool_content(path: str, payload: dict) -> str:
    message = payload["messages"][0]
    return message["content"][0]["content"] if path == "anthropic" else message["content"]


@pytest.mark.parametrize("path", ["anthropic", "openai"])
@pytest.mark.parametrize("escaped", [False, True], ids=["plain", "escaped"])
@pytest.mark.parametrize("duplicate", [True, False], ids=["duplicate", "control"])
@pytest.mark.parametrize("shape", list(CONTEXT_SHAPES))
def test_a_name_found_by_its_field_is_redacted_inside_a_duplicate_key_document(
    pipe, shape, duplicate, escaped, path,
):
    key, value = CONTEXT_SHAPES[shape]
    content = _context_document(key, value, duplicate=duplicate, escaped=escaped)
    out, stats = pipe.redact_obj(_tool_payload(path, content), session_id="ctx")
    inner = _tool_content(path, out)
    parsed = json.loads(inner, object_pairs_hook=list)
    assert CONTEXT_NAME not in json.dumps(parsed, ensure_ascii=False)
    assert "[[PERSON_" in inner
    assert stats.by_entity.get("PERSON", 0) + stats.by_entity.get("PERSON_LABEL", 0) >= 1
    # The duplicate pair is written back, not merged away.
    assert inner.count(f'"{key}"') == (2 if duplicate else 1)


def test_duplicate_key_document_the_walk_leaves_readable_is_refused(pipe, monkeypatch):
    """If the walk misses a value a parser-side scan finds, nothing is forwarded."""
    from tapisan.pipeline import UnsafeDocument
    from tapisan.types import Redaction, RedactionStats

    redact = pipe.redact

    def blind(text, **kwargs):
        if kwargs.get("_context_prefix"):
            return Redaction(text=text, original=text, stats=RedactionStats())
        return redact(text, **kwargs)

    monkeypatch.setattr(pipe, "redact", blind)
    content = '{"note": "NRIC %s", "note": null}' % NRIC
    with pytest.raises(UnsafeDocument):
        pipe.redact_obj(_tool_payload("anthropic", content), session_id="blind")


def test_escaped_identifier_inside_a_clean_document_is_redacted(pipe):
    """The parsed walk sees the decoded value, so a rewrite is possible."""
    tool_result = '{"customer":{"nric":"%s"}}' % NRIC.replace("-", "\\u002d")
    payload = {"messages": [{"role": "user", "content": [
        {"type": "tool_result", "tool_use_id": "t1", "content": tool_result}]}]}
    out, _ = pipe.redact_obj(payload, session_id="esc")
    dumped = json.dumps(out)
    assert NRIC not in dumped
    assert "[[MY_NRIC_" in dumped


def test_duplicate_key_document_without_personal_data_is_forwarded(pipe):
    """Escapes or not, a document with nothing to hide passes as written."""
    for content in ('{"customer":{"nric":"clean","nric":null}}',
                    '{"customer":{"nric":"cle\\u0061n","nric":null}}'):
        payload = {"messages": [{"role": "user", "content": [
            {"type": "tool_result", "tool_use_id": "t1", "content": content}]}]}
        out, stats = pipe.redact_obj(payload, session_id="clean")
        assert out["messages"][0]["content"][0]["content"] == content
        assert stats.spans == 0


def test_redact_json_redacts_a_duplicate_key_document_with_an_escaped_identifier(pipe):
    """The pairs are decoded like any embedded document, so the NRIC is rewritten."""
    raw = '{"note": "NRIC %s", "note": "hello"}' % NRIC.replace("-", "\\u002d")
    out, stats = pipe.redact_json(raw, session_id="esc")
    assert NRIC not in out
    assert stats.spans >= 1
    assert "[[MY_NRIC_" in out
    assert '"hello"' in out
    assert out.count('"note"') == 2


@pytest.mark.parametrize("value", [
    "[10:42] Kumaresh Velappan: dah sampai\n[10:43] Aisyah: ok",
    "Regards,\nKumaresh Velappan",
])
def test_the_first_line_of_a_multi_line_embedded_value_keeps_its_line_anchor(pipe, value):
    """The "key: " context prefix must not hide a chat speaker or a signature on line one."""
    content = json.dumps({"transcript": value, "id": 7})
    payload = {"messages": [{"role": "tool", "tool_call_id": "call_1", "content": content}]}
    out, _ = pipe.redact_obj(payload, session_id="anchor")
    assert "Velappan" not in out["messages"][0]["content"]


def test_text_after_a_base64_media_payload_is_scanned(pipe):
    image = "data:image/png;base64,iVBORw0KGgo="
    out, _ = pipe.redact_obj({"content": f"{image} and the customer NRIC is {NRIC}"}, session_id="img")
    assert NRIC not in out["content"]
    assert out["content"].startswith(image + " ")


def test_schema_keywords_inside_a_tool_input_are_scanned(pipe):
    out, _ = pipe.redact_obj(_tool_use({"parameters": {"name": "lookup", "title": NRIC}}), session_id="t")
    assert NRIC not in json.dumps(out)


def test_protocol_key_names_inside_a_tool_input_are_scanned(pipe):
    out, _ = pipe.redact_obj(_tool_use({"type": NRIC, "model": NRIC}), session_id="t")
    assert NRIC not in json.dumps(out)
    assert out["messages"][0]["content"][0]["type"] == "tool_use"


def test_tool_arguments_given_as_an_object_are_scanned(pipe):
    call = {"id": "c1", "type": "function", "function": {"name": "lookup", "arguments": {"type": NRIC}}}
    payload = {"messages": [{"role": "assistant", "tool_calls": [call]}]}
    out, _ = pipe.redact_obj(payload, session_id="t")
    assert NRIC not in json.dumps(out)


def test_schema_definitions_keep_their_structural_names(pipe):
    schema = {"type": "object", "title": "Lookup", "properties": {"nric": {"type": "string", "title": "NRIC"}}}
    payload = {"model": "m", "tools": [{"name": "lookup", "description": "find a record", "input_schema": schema}]}
    out, _ = pipe.redact_obj(payload, session_id="t")
    assert out["tools"] == payload["tools"]


def test_withheld_copy_blanks_a_tool_input_that_uses_protocol_key_names():
    from tapisan.pipeline import withhold

    out = withhold(_tool_use({"type": NRIC, "model": NRIC, "id": 900101145567}))
    assert NRIC not in json.dumps(out)
    assert "900101145567" not in json.dumps(out)
    assert out["messages"][0]["content"][0]["type"] == "tool_use"


def test_a_tuple_of_messages_is_scanned(pipe):
    out, _ = pipe.redact_obj({"messages": ({"role": "user", "content": f"NRIC {NRIC}"},)}, session_id="tup")
    assert NRIC not in json.dumps(out)


@pytest.mark.parametrize("value", [f"NRIC {NRIC}".encode(), object(), {f"NRIC {NRIC}"}])
def test_a_value_that_is_not_json_is_refused_rather_than_passed_on(pipe, value):
    with pytest.raises(TypeError):
        pipe.redact_obj({"messages": [{"role": "user", "content": value}]}, session_id="obj")
