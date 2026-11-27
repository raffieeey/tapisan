"""Held-back stream text reaches the client inside its block, item or choice.

The proxy holds the end of a fragment that could still become a surrogate.
When the stream then stops there (the model hit its token limit mid-surrogate),
that text has to go out before the event that closes its position, framed the
way the official SDKs accept it: the Anthropic SDK dispatches only named
events, the OpenAI chat helper skips chunks whose `object` is not
`chat.completion.chunk`.  Anything after the terminal event is dropped by all
of them.  Responses events are numbered and resumable by number: there the held
text goes out as one more delta just before the event that closes its position,
numbered like that event, and no upstream number changes.
"""

from __future__ import annotations

import json
import threading
from http.client import HTTPConnection
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlsplit

import pytest

from tapisan.proxy.server import ProxyConfig, build_server

NRIC = "900101-14-5567"


class Upstream(BaseHTTPRequestHandler):
    body = b""
    events = ()  # the stream `GET /v1/responses/{id}?starting_after=n` resumes

    def log_message(self, *args):
        return

    def do_POST(self):
        self.rfile.read(int(self.headers.get("Content-Length") or 0))
        self._send(Upstream.body)

    def do_GET(self):
        """Resume as the API does: the events numbered after ``starting_after``, in upstream numbers."""
        after = int(parse_qs(urlsplit(self.path).query)["starting_after"][0])
        self._send(_sse([e for e in Upstream.events if e["sequence_number"] > after], named=True))

    def _send(self, body):
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)


@pytest.fixture(scope="module")
def upstream():
    server = ThreadingHTTPServer(("127.0.0.1", 0), Upstream)
    server.daemon_threads = True
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{server.server_port}"
    server.shutdown()
    server.server_close()


@pytest.fixture()
def proxy(tmp_path, upstream):
    server = build_server(ProxyConfig(port=0, openai_base=upstream, anthropic_base=upstream,
                                      db_path=str(tmp_path / "stats.db")))
    threading.Thread(target=server.serve_forever, daemon=True).start()
    token = server.tapisan_pipeline.vault.tokenise("MY_NRIC", NRIC)
    yield server.server_port, token
    server.shutdown()
    server.server_close()


def _sse(events, named):
    body = []
    for event in events:
        if event == "[DONE]":
            body.append("data: [DONE]\n\n")
            continue
        if named:
            body.append(f"event: {event['type']}\n")
        body.append(f"data: {json.dumps(event)}\n\n")
    return "".join(body).encode()


def _received(conn):
    """What the client got, as (event name, data)."""
    raw = conn.getresponse().read().decode()
    conn.close()
    received = []
    for block in raw.split("\n\n"):
        fields = dict(line.split(": ", 1) for line in block.splitlines() if ": " in line)
        if "data" in fields:
            data = fields["data"]
            received.append((fields.get("event"), data if data == "[DONE]" else json.loads(data)))
    return received


def _stream(port, path, events, *, named):
    """Replay ``events`` upstream; return what the client received as (event name, data)."""
    Upstream.body = _sse(events, named)
    Upstream.events = events
    conn = HTTPConnection("127.0.0.1", port, timeout=10)
    conn.request("POST", path, body=b'{"model": "m", "stream": true}',
                 headers={"Content-Type": "application/json"})
    return _received(conn)


def _get(port, path):
    conn = HTTPConnection("127.0.0.1", port, timeout=10)
    conn.request("GET", path)
    return _received(conn)


def _numbered(events):
    return [{**event, "sequence_number": n} for n, event in enumerate(events)]


def test_anthropic_tail_is_a_named_delta_inside_its_block(proxy):
    port, token = proxy
    received = _stream(port, "/anthropic/v1/messages", [
        {"type": "message_start", "message": {"id": "msg_1", "type": "message", "role": "assistant",
                                              "content": [], "model": "m"}},
        {"type": "content_block_start", "index": 0, "content_block": {"type": "text", "text": ""}},
        {"type": "content_block_delta", "index": 0, "delta": {"type": "text_delta", "text": f"Hi {token}, next [[MY_NR"}},
        {"type": "content_block_stop", "index": 0},
        {"type": "message_delta", "delta": {"stop_reason": "max_tokens"}},
        {"type": "message_stop"},
    ], named=True)

    assert [name for name, _data in received] == [
        "message_start", "content_block_start", "content_block_delta", "content_block_delta",
        "content_block_stop", "message_delta", "message_stop",
    ]
    assert all(name == data["type"] for name, data in received)
    text = "".join(data["delta"]["text"] for name, data in received if name == "content_block_delta")
    assert text == f"Hi {NRIC}, next [[MY_NR"


def _chat_chunks(token, finish):
    base = {"id": "c1", "object": "chat.completion.chunk", "created": 0, "model": "m"}
    chunks = [{**base, "choices": [{"index": 0, "delta": {"role": "assistant", "content": f"Hi {token}, next [[MY_NR"},
                                    "finish_reason": None}]}]
    if finish:
        chunks.append({**base, "choices": [{"index": 0, "delta": {}, "finish_reason": "length"}]})
    return [*chunks, "[DONE]"]


def test_chat_tail_rides_in_the_chunk_that_finishes_its_choice(proxy):
    port, token = proxy
    received = [data for _name, data in _stream(port, "/openai/v1/chat/completions",
                                                 _chat_chunks(token, finish=True), named=False)]
    assert len(received) == 3 and received[-1] == "[DONE]"
    finishing = received[1]["choices"][0]
    assert finishing["finish_reason"] == "length"
    assert finishing["delta"] == {"content": "[[MY_NR"}
    assert received[0]["choices"][0]["delta"]["content"] + finishing["delta"]["content"] == f"Hi {NRIC}, next [[MY_NR"


def test_chat_tail_of_an_unfinished_choice_is_a_real_chunk_before_done(proxy):
    port, token = proxy
    received = [data for _name, data in _stream(port, "/openai/v1/chat/completions",
                                                 _chat_chunks(token, finish=False), named=False)]
    assert received[-1] == "[DONE]"
    assert received[-2] == {"id": "c1", "created": 0, "model": "m", "object": "chat.completion.chunk",
                            "choices": [{"index": 0, "delta": {"content": "[[MY_NR"}}]}


def test_responses_tail_is_a_named_delta_before_the_done_and_upstream_numbers_pass_through(proxy):
    port, token = proxy
    text = f"Hi {token}, next [[MY_NR"
    message = {"id": "msg_1", "type": "message", "role": "assistant", "content": []}
    events = _numbered([
        {"type": "response.created", "response": {"id": "r1", "output": []}},
        {"type": "response.output_item.added", "output_index": 0, "item": {"id": "rs_1", "type": "reasoning"}},
        {"type": "response.output_item.done", "output_index": 0, "item": {"id": "rs_1", "type": "reasoning"}},
        {"type": "response.output_item.added", "output_index": 1, "item": message},
        {"type": "response.output_text.delta", "output_index": 1, "content_index": 0, "item_id": "msg_1",
         "delta": text},
        {"type": "response.output_text.done", "output_index": 1, "content_index": 0, "item_id": "msg_1",
         "text": text},
        {"type": "response.completed", "response": {"id": "r1", "output": [
            {**message, "content": [{"type": "output_text", "text": text}]}]}},
    ])
    received = _stream(port, "/openai/v1/responses", events, named=True)

    upstream = [(e["type"], e["sequence_number"]) for e in events]
    assert [(name, data["sequence_number"]) for name, data in received] == [
        *upstream[:5], ("response.output_text.delta", 5), *upstream[5:]]
    assert all(name == data["type"] for name, data in received)
    deltas = [data["delta"] for name, data in received if name == "response.output_text.delta"]
    assert deltas == [f"Hi {NRIC}, next ", "[[MY_NR"]
    assert received[5][1] == {"type": "response.output_text.delta", "output_index": 1, "content_index": 0,
                              "item_id": "msg_1", "delta": "[[MY_NR", "sequence_number": 5}
    assert received[6][1]["text"] == f"Hi {NRIC}, next [[MY_NR"
    assert received[7][1]["response"]["output"][0]["content"][0]["text"] == f"Hi {NRIC}, next [[MY_NR"


def test_a_responses_resume_with_starting_after_continues_exactly_after_the_cursor(proxy):
    """A raw `GET /responses/{id}?starting_after=n` is filtered upstream, in upstream numbers.

    The proxy passes the cursor on as it is, so every upstream event it sends
    has to keep its upstream number.  The tail held from a surrogate split
    across two deltas moves into the second, and the "[" held at the end of
    the text goes out as a delta before the .done, numbered like the .done.
    Renumbering every later event pushed the resumed client past one.
    """
    port, token = proxy
    cut = len(token) // 2
    text = f"Hi {token}, see a["

    def message(n, content):
        return {"id": f"msg_{n}", "type": "message", "role": "assistant", "content": content}

    def part(n):
        return {"output_index": n, "content_index": 0, "item_id": f"msg_{n}"}

    events = _numbered([
        {"type": "response.created", "response": {"id": "r1", "output": []}},
        {"type": "response.output_item.added", "output_index": 0, "item": message(0, [])},
        {"type": "response.content_part.added", **part(0), "part": {"type": "output_text", "text": ""}},
        {"type": "response.output_text.delta", **part(0), "delta": f"Hi {token[:cut]}"},
        {"type": "response.output_text.delta", **part(0), "delta": f"{token[cut:]}, see"},
        {"type": "response.output_text.delta", **part(0), "delta": " a["},
        {"type": "response.output_text.done", **part(0), "text": text},
        {"type": "response.content_part.done", **part(0), "part": {"type": "output_text", "text": text}},
        {"type": "response.output_item.done", "output_index": 0,
         "item": message(0, [{"type": "output_text", "text": text}])},
        {"type": "response.output_item.added", "output_index": 1, "item": message(1, [])},
        {"type": "response.content_part.added", **part(1), "part": {"type": "output_text", "text": ""}},
        {"type": "response.output_text.delta", **part(1), "delta": "Bye"},
        {"type": "response.output_text.done", **part(1), "text": "Bye"},
        {"type": "response.content_part.done", **part(1), "part": {"type": "output_text", "text": "Bye"}},
        {"type": "response.output_item.done", "output_index": 1,
         "item": message(1, [{"type": "output_text", "text": "Bye"}])},
        {"type": "response.completed", "response": {"id": "r1", "output": [
            message(0, [{"type": "output_text", "text": text}]),
            message(1, [{"type": "output_text", "text": "Bye"}])]}},
    ])
    first = [data for _name, data in _stream(port, "/openai/v1/responses", events, named=True)]
    # The client got as far as the first message's output_item.done, then lost its connection.
    seen = first[:[e["type"] for e in first].index("response.output_item.done") + 1]
    cursor = seen[-1]["sequence_number"]
    rest = [data for _name, data in _get(port, f"/openai/v1/responses/r1?stream=true&starting_after={cursor}")]
    resumed = seen + rest

    assert [(e["type"], e["sequence_number"]) for e in resumed] == [
        *[(e["type"], e["sequence_number"]) for e in events[:6]], ("response.output_text.delta", 6),
        *[(e["type"], e["sequence_number"]) for e in events[6:]]]
    assert [e["delta"] for e in resumed if e["type"] == "response.output_text.delta"] == [
        "Hi ", f"{NRIC}, see", " a", "[", "Bye"]
    assert resumed[7]["text"] == f"Hi {NRIC}, see a["


def test_anthropic_tool_argument_tail_is_a_named_delta_inside_its_block(proxy):
    port, token = proxy
    arguments = f'{{"file_path": "/tmp/a.txt", "content": "NRIC {token}, next [[MY_NR'
    received = _stream(port, "/anthropic/v1/messages", [
        {"type": "message_start", "message": {"id": "msg_1", "type": "message", "role": "assistant",
                                              "content": [], "model": "m"}},
        {"type": "content_block_start", "index": 0,
         "content_block": {"type": "tool_use", "id": "t1", "name": "Write", "input": {}}},
        {"type": "content_block_delta", "index": 0, "delta": {"type": "input_json_delta", "partial_json": arguments}},
        {"type": "content_block_stop", "index": 0},
        {"type": "message_delta", "delta": {"stop_reason": "max_tokens"}},
        {"type": "message_stop"},
    ], named=True)

    names = [name for name, _data in received]
    assert names == ["message_start", "content_block_start", "content_block_delta", "content_block_delta",
                     "content_block_stop", "message_delta", "message_stop"]
    parts = [data["delta"]["partial_json"] for name, data in received if name == "content_block_delta"]
    assert parts[-1] == "[[MY_NR"
    assert "".join(parts) == f'{{"file_path": "/tmp/a.txt", "content": "NRIC {NRIC}, next [[MY_NR'
