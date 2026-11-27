"""Regressions reproduced by real Claude Code/Go and Codex sessions."""
from __future__ import annotations

import json
import threading
from http.client import HTTPConnection
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from tapisan import Pipeline, Policy
from tapisan.anonymizer import Vault
from tapisan.proxy.server import ProxyConfig, build_server


def test_proxy_preserves_explicit_go_session_without_forwarding_arbitrary_headers(tmp_path):
    received = {}

    class Provider(BaseHTTPRequestHandler):
        def log_message(self, format, *args):
            pass

        def do_POST(self):
            self.rfile.read(int(self.headers.get("Content-Length", "0")))
            received.update({k.lower(): v for k, v in self.headers.items()})
            body = b'{"ok": true}'
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

    upstream = ThreadingHTTPServer(("127.0.0.1", 0), Provider)
    proxy = build_server(ProxyConfig(
        port=0,
        anthropic_base=f"http://127.0.0.1:{upstream.server_port}",
        db_path=str(tmp_path / "stats.db"),
    ))
    for server in (upstream, proxy):
        threading.Thread(target=server.serve_forever, daemon=True).start()
    conn = HTTPConnection("127.0.0.1", proxy.server_port, timeout=5)
    try:
        body = json.dumps({"model": "test", "messages": [{"role": "user", "content": "Hello"}]})
        conn.request("POST", "/anthropic/v1/messages", body=body, headers={
            "Content-Type": "application/json",
            "x-opencode-session": "94f06208-501c-4da3-b010-3b109b88d115",
            "x-unrelated-private-data": "must-not-be-forwarded",
        })
        response = conn.getresponse()
        response.read()
        assert response.status == 200
        assert received.get("x-opencode-session") == "94f06208-501c-4da3-b010-3b109b88d115"
        assert "x-unrelated-private-data" not in received
    finally:
        conn.close()
        for server in (proxy, upstream):
            server.shutdown()
            server.server_close()


def test_codex_stringified_tool_output_remains_valid_json_with_distinct_entities():
    pipe = Pipeline(policy=Policy(countries=["MY"]), vault=Vault())
    original = "Nama: Ahmad\nIC: 900101-14-5567\n"
    tool_json = json.dumps({"chunk_id": "fixture", "exit_code": 0, "output": original})
    request = {"input": [{
        "type": "custom_tool_call_output", "call_id": "call_fixture",
        "output": [{"type": "input_text", "text": tool_json}],
    }]}
    protected, stats = pipe.redact_obj(request)
    output = json.loads(protected["input"][0]["output"][0]["text"])
    assert output["chunk_id"] == "fixture"
    assert output["exit_code"] == 0
    assert "[[PERSON_" in output["output"]
    assert "[[MY_NRIC_" in output["output"]
    assert "Ahmad" not in output["output"]
    assert "900101-14-5567" not in output["output"]
    assert pipe.restore(output["output"]) == original
    assert stats.by_entity["PERSON"] == 1
    assert stats.by_entity["MY_NRIC"] == 1


def test_stringified_json_handles_nested_containers_without_changing_metadata():
    pipe = Pipeline(policy=Policy(countries=["MY"]), vault=Vault())
    encoded = json.dumps({"records": [{"type": "customer", "text": "Nama: Ahmad; IC: 900101-14-5567"}]})
    protected, _ = pipe.redact_obj({"content": " \n" + encoded})
    record = json.loads(protected["content"])["records"][0]
    assert record["type"] == "customer"
    assert "[[PERSON_" in record["text"]
    assert "[[MY_NRIC_" in record["text"]
    assert pipe.restore(record["text"]) == "Nama: Ahmad; IC: 900101-14-5567"


def test_embedded_json_numbers_and_protocol_like_keys_are_user_data():
    pipe = Pipeline(policy=Policy(countries=["MY"]), vault=Vault())
    encoded = json.dumps({
        "role": "NRIC 900101-14-5567",
        "ic": 900101145567,
        "count": 3,
        "enabled": True,
    })
    protected, _ = pipe.redact_obj({"text": encoded})
    decoded = json.loads(protected["text"])
    assert "900101-14-5567" not in protected["text"]
    assert "900101145567" not in protected["text"]
    assert "[[MY_NRIC_" in decoded["role"]
    assert "[[MY_NRIC_" in decoded["ic"]
    assert decoded["count"] == 3
    assert decoded["enabled"] is True


def test_embedded_json_retains_context_required_by_local_identifiers():
    pipe = Pipeline(policy=Policy(countries=["MY"]), vault=Vault())
    for field, value in (("epf", "12345678"), ("account", "12345678901234")):
        protected, _ = pipe.redact_obj({"text": json.dumps({field: value})})
        decoded = json.loads(protected["text"])
        assert value not in protected["text"]
        assert pipe.restore(decoded[field]) == value


def test_embedded_json_protects_identifying_dictionary_keys():
    pipe = Pipeline(policy=Policy(countries=["MY"]), vault=Vault())
    protected, _ = pipe.redact_obj({"text": json.dumps({"john@example.invalid": "ordinary value"})})
    decoded = json.loads(protected["text"])
    assert "john@example.invalid" not in protected["text"]
    assert pipe.restore(next(iter(decoded))) == "john@example.invalid"


def test_codex_headerless_stream_still_restores_response_text(tmp_path):
    """The actual Codex backend returned SSE without a Content-Type header."""
    import re

    class Provider(BaseHTTPRequestHandler):
        def log_message(self, format, *args):
            pass

        def do_POST(self):
            payload = self.rfile.read(int(self.headers.get("Content-Length", "0"))).decode()
            person_match = re.search(r"\[\[PERSON_[0-9A-F]+\]\]", payload)
            ic_match = re.search(r"\[\[MY_NRIC_[0-9A-F]+\]\]", payload)
            assert person_match is not None and ic_match is not None
            person, ic = person_match.group(0), ic_match.group(0)
            text = json.dumps({"name": person, "ic": ic})
            events = [
                {"type": "response.output_text.delta", "delta": text},
                {"type": "response.output_text.done", "text": text},
                {"type": "response.completed", "response": {"output": [{
                    "type": "message", "content": [{"type": "output_text", "text": text}],
                }]}},
            ]
            self.send_response(200)
            # Deliberately no Content-Type, matching the captured backend.
            self.end_headers()
            for event in events:
                self.wfile.write(("data: " + json.dumps(event) + "\n\n").encode())
                self.wfile.flush()

    upstream = ThreadingHTTPServer(("127.0.0.1", 0), Provider)
    proxy = build_server(ProxyConfig(
        port=0, openai_base=f"http://127.0.0.1:{upstream.server_port}",
        db_path=str(tmp_path / "stats.db"),
    ))
    for server in (upstream, proxy):
        threading.Thread(target=server.serve_forever, daemon=True).start()
    conn = HTTPConnection("127.0.0.1", proxy.server_port, timeout=5)
    try:
        body = json.dumps({"model": "test", "stream": True, "input": "Nama: Ahmad; IC: 900101-14-5567"})
        conn.request("POST", "/openai/responses", body=body, headers={"Content-Type": "application/json"})
        response = conn.getresponse()
        events = [json.loads(line[5:]) for line in response.read().decode().splitlines() if line.startswith("data:")]
        final = json.loads(next(event["delta"] for event in events if event["type"] == "response.output_text.delta"))
        assert final == {"name": "Ahmad", "ic": "900101-14-5567"}
        assert response.getheader("Content-Type") == "text/event-stream"
    finally:
        conn.close()
        for server in (proxy, upstream):
            server.shutdown()
            server.server_close()
