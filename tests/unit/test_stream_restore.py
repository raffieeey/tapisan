"""Streamed text held back for a split surrogate stays in its own position.

The end of a fragment that could still become a surrogate (`[`, `[[MY_NR`) is
held until more text arrives.  It belongs to one position in the stream: a Chat
choice, an Anthropic content block, a Responses output item.  One carry for
the whole stream handed it to whichever position spoke next.  Tool arguments
are held the same way, per call, and have to come out when the call ends.
"""

from __future__ import annotations

import pytest

from tapisan import Pipeline, Policy
from tapisan.anonymizer import Vault
from tapisan.restore import StreamRestorer

NRIC = "900101-14-5567"


def _pipe(restore_tools=None):
    pipe = Pipeline(policy=Policy(countries=["MY"], restore_tools=restore_tools), vault=Vault())
    token = pipe.redact(f"NRIC {NRIC}").text.split()[-1]
    return pipe, token


def _chunk(*contents, **fields):
    return {
        "id": "c1", "object": "chat.completion.chunk", "created": 0, "model": "m",
        "choices": [{"index": i, "delta": {"content": c}, **fields} for i, c in enumerate(contents)],
    }


def _contents(event):
    return [choice["delta"].get("content", "") for choice in event["choices"]]


# --------------------------------------------------------------------------- #
# Positions
# --------------------------------------------------------------------------- #
def test_two_choices_in_one_chunk_keep_their_own_held_text():
    pipe, _token = _pipe()
    stream = StreamRestorer(pipe)
    first = stream.restore_event(_chunk("see a[", "other answer"))
    second = stream.restore_event(_chunk("1] done", " here"))
    assert _contents(first) == ["see a", "other answer"]
    assert _contents(second) == ["[1] done", " here"]


def test_a_surrogate_split_in_one_choice_is_restored_while_another_holds_a_bracket():
    pipe, token = _pipe()
    half = len(token) // 2
    stream = StreamRestorer(pipe)
    out = [
        stream.restore_event(_chunk("see a[", f"id {token[:half]}")),
        stream.restore_event(_chunk("1]", f"{token[half:]}.")),
    ]
    assert ["".join(texts) for texts in zip(*map(_contents, out))] == ["see a[1]", f"id {NRIC}."]


def test_anthropic_blocks_keep_their_own_held_text():
    pipe, _token = _pipe()
    stream = StreamRestorer(pipe)

    def delta(index, text):
        return {"type": "content_block_delta", "index": index, "delta": {"type": "text_delta", "text": text}}

    out = _replay(stream, [delta(0, "see a["), delta(1, "Next")])
    assert [e["delta"]["text"] for e in out] == ["see a", "Next"]


def test_responses_items_keep_their_own_held_text():
    pipe, _token = _pipe()
    stream = StreamRestorer(pipe)
    out = _replay(stream, [
        {"type": "response.reasoning_summary_text.delta", "output_index": 0,
         "summary_index": 0, "item_id": "rs_1", "delta": "check [["},
        {"type": "response.output_text.delta", "output_index": 1,
         "content_index": 0, "item_id": "msg_1", "delta": "Answer"},
    ])
    assert [e["delta"] for e in out] == ["check ", "Answer"]


def test_a_reasoning_items_content_and_summary_hold_text_separately():
    """Content part 0 and summary part 0 of one reasoning item are two parts.

    Both used to be position (output 0, part 0): the summary took the content's
    held "[", and the summary's .done released the content's text.
    """
    pipe, _token = _pipe()
    at = {"output_index": 0, "item_id": "rs_1"}
    out = _replay(StreamRestorer(pipe), [
        {"type": "response.output_item.added", "output_index": 0, "item": {"type": "reasoning", "id": "rs_1"}},
        {"type": "response.reasoning_text.delta", **at, "content_index": 0, "delta": "trace ["},
        {"type": "response.reasoning_summary_text.delta", **at, "summary_index": 0, "delta": "Summary"},
        {"type": "response.reasoning_summary_text.done", **at, "summary_index": 0, "text": "Summary"},
        {"type": "response.reasoning_text.delta", **at, "content_index": 0, "delta": "1] end"},
        {"type": "response.reasoning_text.done", **at, "content_index": 0, "text": "trace [1] end"},
        {"type": "response.output_item.done", "output_index": 0, "item": {"type": "reasoning", "id": "rs_1"}},
    ])
    assert [(e["type"], e.get("delta")) for e in out[1:]] == [
        ("response.reasoning_text.delta", "trace "),
        ("response.reasoning_summary_text.delta", "Summary"),
        ("response.reasoning_summary_text.done", None),
        ("response.reasoning_text.delta", "[1] end"),
        ("response.reasoning_text.done", None),
        ("response.output_item.done", None),
    ]


# --------------------------------------------------------------------------- #
# Releasing what a position holds when it closes
# --------------------------------------------------------------------------- #
def _replay(stream, events):
    return [out for event in events for out in stream.restore_events(event)]


def _numbered(events):
    """Number a Responses stream the way the API does, from 0."""
    return [{**event, "sequence_number": n} for n, event in enumerate(events)]


def test_a_finishing_choice_carries_its_own_held_text():
    pipe, token = _pipe()
    stream = StreamRestorer(pipe)
    first = stream.restore_event(_chunk("see a[", f"{token} and [[MY_NR"))
    done = stream.restore_event(_chunk("", "", finish_reason="length"))
    assert _contents(first) == ["see a", f"{NRIC} and "]
    assert _contents(done) == ["[", "[[MY_NR"]
    assert stream.finish() == []


def test_chat_text_still_held_when_the_stream_ends_goes_out_as_a_complete_chunk():
    pipe, _token = _pipe()
    stream = StreamRestorer(pipe)
    stream.restore_event(_chunk("see a[", "fine", "and [[MY_NR"))
    [chunk] = stream.finish()
    assert chunk == {
        "id": "c1", "created": 0, "model": "m", "object": "chat.completion.chunk",
        "choices": [{"index": 0, "delta": {"content": "["}}, {"index": 2, "delta": {"content": "[[MY_NR"}}],
    }


def test_anthropic_held_text_goes_out_before_its_block_stops():
    pipe, token = _pipe()
    stream = StreamRestorer(pipe)
    out = _replay(stream, [
        {"type": "content_block_start", "index": 0, "content_block": {"type": "text", "text": ""}},
        {"type": "content_block_delta", "index": 0, "delta": {"type": "text_delta", "text": f"{token}, next [[MY_NR"}},
        {"type": "content_block_stop", "index": 0},
        {"type": "message_delta", "delta": {"stop_reason": "max_tokens"}},
        {"type": "message_stop"},
    ])
    assert [e["type"] for e in out] == [
        "content_block_start", "content_block_delta", "content_block_delta", "content_block_stop",
        "message_delta", "message_stop",
    ]
    assert out[1]["delta"]["text"] == f"{NRIC}, next "
    assert out[2] == {"type": "content_block_delta", "index": 0, "delta": {"type": "text_delta", "text": "[[MY_NR"}}
    assert stream.finish() == []


def test_anthropic_text_held_by_a_block_that_never_stops_goes_out_before_message_stop():
    pipe, _token = _pipe()
    stream = StreamRestorer(pipe)
    out = _replay(stream, [
        {"type": "content_block_delta", "index": 2, "delta": {"type": "text_delta", "text": "see a["}},
        {"type": "message_stop"},
    ])
    assert out[1:] == [
        {"type": "content_block_delta", "index": 2, "delta": {"type": "text_delta", "text": "["}},
        {"type": "message_stop"},
    ]


def _responses_text_stream(token, *, done=True):
    """A reasoning item at output 0, so the message text lives at output 1."""
    text = f"{token}, next [[MY_NR"
    message = {"type": "message", "id": "msg_1", "role": "assistant", "content": []}
    events = [
        {"type": "response.output_item.added", "output_index": 0, "item": {"type": "reasoning", "id": "rs_1"}},
        {"type": "response.output_item.done", "output_index": 0, "item": {"type": "reasoning", "id": "rs_1"}},
        {"type": "response.output_item.added", "output_index": 1, "item": message},
        {"type": "response.output_text.delta", "output_index": 1, "content_index": 0, "item_id": "msg_1",
         "delta": text, "logprobs": []},
    ]
    if done:
        events.append({"type": "response.output_text.done", "output_index": 1, "content_index": 0,
                       "item_id": "msg_1", "text": text})
    events.append({"type": "response.completed", "response": {"output": [
        {"type": "reasoning", "id": "rs_1"}, {**message, "content": [{"type": "output_text", "text": text}]}]}})
    return _numbered(events)


_HELD_TAIL = {"type": "response.output_text.delta", "item_id": "msg_1", "output_index": 1, "content_index": 0,
              "logprobs": [], "delta": "[[MY_NR"}


@pytest.mark.parametrize("done", [True, False], ids=["output_text.done", "terminal"])
def test_responses_held_text_goes_out_as_a_delta_before_the_event_that_closes_it(done):
    """The .done (or the terminal event's output) repeats the whole text; a delta still carries the tail.

    Numbered last upstream (3) + 1, the closing event's own number.
    """
    pipe, token = _pipe()
    stream = StreamRestorer(pipe)
    events = _responses_text_stream(token, done=done)
    out = _replay(stream, events)
    assert out[4] == {**_HELD_TAIL, "sequence_number": 4}
    assert [(e["type"], e["sequence_number"]) for e in out[:4] + out[5:]] == [
        (e["type"], e["sequence_number"]) for e in events]
    assert out[3]["delta"] + out[4]["delta"] == f"{NRIC}, next [[MY_NR"
    if done:
        assert out[5]["text"] == f"{NRIC}, next [[MY_NR"
    assert out[-1]["response"]["output"][1]["content"][0]["text"] == f"{NRIC}, next [[MY_NR"
    assert stream.finish() == []


def test_text_whose_position_the_stream_does_not_state_is_not_held():
    """There would be no later event of its shape to release it into."""
    pipe, _token = _pipe()
    stream = StreamRestorer(pipe)
    assert stream.restore_event({"note": {"text": "see a["}}) == {"note": {"text": "see a["}}
    assert stream.finish() == []


# --------------------------------------------------------------------------- #
# The single-event API: restore_event() on its own
# --------------------------------------------------------------------------- #
@pytest.mark.parametrize("kind", ["anthropic", "responses"])
def test_single_event_api_restores_a_surrogate_split_across_two_deltas(kind):
    """restore_event() holds a possible surrogate start exactly as restore_events() does."""
    pipe, token = _pipe()
    half = len(token) // 2
    texts = [f"NRIC {token[:half]}", f"{token[half:]} done"]
    if kind == "anthropic":
        events = [{"type": "content_block_delta", "index": 0, "delta": {"type": "text_delta", "text": t}}
                  for t in texts]
    else:
        events = [{"type": "response.output_text.delta", "output_index": 0, "content_index": 0,
                   "item_id": "msg_1", "delta": t} for t in texts]
    stream = StreamRestorer(pipe)
    out = [stream.restore_event(event) for event in events]
    sent = [e["delta"]["text"] if kind == "anthropic" else e["delta"] for e in out]
    assert "".join(sent) == f"NRIC {NRIC} done"
    assert stream.flush() == []


def _text_block(index, text):
    return [
        {"type": "content_block_start", "index": index, "content_block": {"type": "text", "text": ""}},
        {"type": "content_block_delta", "index": index, "delta": {"type": "text_delta", "text": text}},
        {"type": "content_block_stop", "index": index},
    ]


def test_single_event_api_releases_a_tail_before_its_block_closes_and_the_close_one_call_later():
    """Block 0 "see a[", block 1 "NEXT", their stops and message_stop, through restore_event() alone.

    The stops passed straight through, and flush() returned the held "[" as a
    bare string after both blocks had closed: joined, "see aNEXT[".
    """
    pipe, _token = _pipe()
    stream = StreamRestorer(pipe)
    returned = [stream.restore_event(event) for event in
                [*_text_block(0, "see a["), *_text_block(1, "NEXT"), {"type": "message_stop"}]]
    assert [(e["type"], e.get("index")) for e in returned] == [
        ("content_block_start", 0), ("content_block_delta", 0),
        ("content_block_delta", 0),  # the held "[", returned instead of the stop
        ("content_block_stop", 0),  # one call late, and so is every event after it
        ("content_block_start", 1), ("content_block_delta", 1), ("content_block_stop", 1),
    ]
    rest = stream.flush()
    assert rest == [{"type": "message_stop"}]  # the last event, still owed when the stream ends
    out = returned + rest
    assert "".join(e["delta"]["text"] for e in out if e["type"] == "content_block_delta") == "see a[NEXT"
    assert [e for e in out if e["type"].endswith("_stop")] == [
        {"type": "content_block_stop", "index": 0}, {"type": "content_block_stop", "index": 1},
        {"type": "message_stop"}]
    assert stream.flush() == []


def test_single_event_api_releases_a_tool_tail_before_its_block_stops():
    pipe, _token = _pipe()
    stream = StreamRestorer(pipe)
    out = [stream.restore_event(event) for event in [
        {"type": "content_block_start", "index": 0,
         "content_block": {"type": "tool_use", "id": "t1", "name": "Write", "input": {}}},
        {"type": "content_block_delta", "index": 0,
         "delta": {"type": "input_json_delta", "partial_json": '{"values": ['}},
        {"type": "content_block_stop", "index": 0},
        {"type": "message_stop"},
    ]]
    assert [e["type"] for e in out] == ["content_block_start", "content_block_delta", "content_block_delta",
                                        "content_block_stop"]
    assert [e["delta"]["partial_json"] for e in out[1:3]] == ['{"values": ', "["]
    assert stream.flush() == [{"type": "message_stop"}]
    assert stream.flush() == []


def test_single_event_api_returns_a_closing_event_still_owed_from_flush():
    """The stream ends right after the stop whose call returned the held text instead."""
    pipe, _token = _pipe()
    stream = StreamRestorer(pipe)
    out = [stream.restore_event(event) for event in _text_block(0, "see a[")]
    assert [e["delta"]["text"] for e in out[1:]] == ["see a", "["]
    assert stream.flush() == [{"type": "content_block_stop", "index": 0}]


def test_single_event_api_releases_a_responses_tail_before_its_done_one_call_late():
    pipe, _token = _pipe()
    part = {"output_index": 0, "content_index": 0, "item_id": "msg_1"}
    stream = StreamRestorer(pipe)
    out = [stream.restore_event(event) for event in _numbered([
        {"type": "response.output_text.delta", **part, "delta": "see a["},
        {"type": "response.output_text.done", **part, "text": "see a["},
        {"type": "response.completed", "response": {"id": "r1", "output": []}},
    ])]
    assert [(e["type"], e.get("delta"), e["sequence_number"]) for e in out] == [
        ("response.output_text.delta", "see a", 0),
        ("response.output_text.delta", "[", 1),  # last upstream + 1, as restore_events() numbers it
        ("response.output_text.done", None, 1),
    ]
    assert out[2]["text"] == "see a["
    assert stream.flush() == [{"type": "response.completed", "response": {"id": "r1", "output": []},
                               "sequence_number": 2}]


def test_restore_events_and_finish_return_what_restore_event_still_owes_first():
    pipe, _token = _pipe()
    events = [*_text_block(0, "see a["), *_text_block(1, "NEXT [")]
    mixed = StreamRestorer(pipe)
    out = [mixed.restore_event(event) for event in events[:3]]  # the third returns the "[" instead of the stop
    out += mixed.restore_events(events[3])  # the stop it owes, then block 1's start
    out += [mixed.restore_event(event) for event in events[4:]]
    out += mixed.finish()  # block 1's stop, which it still owes
    assert out == _replay(StreamRestorer(pipe), events)


def test_flush_releases_held_tool_arguments_too():
    """A Chat call cut off before its choice finishes: flush() hands a single-event caller the tail as a chunk."""
    pipe, _token = _pipe()
    stream = StreamRestorer(pipe)
    out = stream.restore_event({"choices": [{"index": 0, "delta": {"tool_calls": [
        {"index": 0, "function": {"name": "write_file", "arguments": '{"values": ['}}]}}]})
    assert out["choices"][0]["delta"]["tool_calls"][0]["function"]["arguments"] == '{"values": '
    assert stream.flush() == [{"object": "chat.completion.chunk", "choices": [
        {"index": 0, "delta": {"tool_calls": [{"index": 0, "function": {"arguments": "["}}]}}]}]
    assert stream.flush() == []
    assert stream.finish() == []


def test_flush_returns_text_fed_without_a_position_as_a_string():
    """feed() with no position is the plain-text API: there is no event to put its tail in."""
    pipe, _token = _pipe()
    stream = StreamRestorer(pipe)
    assert stream.feed("see a[") == "see a"
    assert stream.flush() == ["["]
    assert stream.flush() == []


def test_text_held_by_restore_events_goes_out_with_a_later_restore_event_delta():
    pipe, _token = _pipe()
    stream = StreamRestorer(pipe)

    def delta(text):
        return {"type": "content_block_delta", "index": 0, "delta": {"type": "text_delta", "text": text}}

    [first] = stream.restore_events(delta("see a["))
    second = stream.restore_event(delta("1] done"))
    assert first["delta"]["text"] + second["delta"]["text"] == "see a[1] done"


# --------------------------------------------------------------------------- #
# Responses: held text goes out as a delta; no upstream number changes
# --------------------------------------------------------------------------- #
def _resume(events, starting_after):
    """What the OpenAI SDK's ResponseStream yields when resumed after ``starting_after``.

    ``responses.stream(response_id=..., starting_after=n)`` replays the stream
    from the start and ``ResponseStream.__stream__`` keeps an event when
    ``starting_after is None or event.sequence_number > starting_after``.
    """
    return [e for e in events if starting_after is None or e.get("sequence_number") > starting_after]


def _sdk_text(events, output_index=0, content_index=0):
    """The text the OpenAI SDK's response snapshot holds for one output_text part.

    ``ResponseStreamState.accumulate_event`` (openai-python,
    ``lib/streaming/responses``) starts the snapshot at ``response.created``,
    appends each ``output_item.added`` item and ``content_part.added`` part,
    and adds every ``output_text.delta`` to its part's text; that text is
    the ``snapshot`` of each delta event it yields.  No other event changes
    it: ``.done`` items and the terminal response are kept apart.
    """
    assert events[0]["type"] == "response.created"
    items = {}
    for event in events[1:]:
        kind = event["type"]
        if kind == "response.output_item.added":
            items[event["output_index"]] = {"type": event["item"]["type"], "content": []}
        elif kind in ("response.content_part.added", "response.output_text.delta"):
            item = items[event["output_index"]]
            if item["type"] != "message":
                continue
            if kind == "response.content_part.added":
                item["content"].append(dict(event["part"]))
            else:
                item["content"][event["content_index"]]["text"] += event["delta"]
    return items[output_index]["content"][content_index]["text"]


def _message_stream(text, *, closed=True, numbered=True):
    """A Responses stream with one message whose only delta is ``text``."""
    message = {"type": "message", "id": "msg_1", "role": "assistant", "content": []}
    part = {"output_index": 0, "content_index": 0, "item_id": "msg_1"}
    events = [
        {"type": "response.created", "response": {"id": "r1", "output": []}},
        {"type": "response.output_item.added", "output_index": 0, "item": message},
        {"type": "response.content_part.added", **part, "part": {"type": "output_text", "text": ""}},
        {"type": "response.output_text.delta", **part, "delta": text, "logprobs": []},
    ]
    if closed:
        events += [
            {"type": "response.output_text.done", **part, "text": text, "logprobs": []},
            {"type": "response.content_part.done", **part, "part": {"type": "output_text", "text": text}},
            {"type": "response.output_item.done", "output_index": 0, "item": message},
            {"type": "response.completed", "response": {"id": "r1", "output": []}},
        ]
    return _numbered(events) if numbered else events


def _deltas(events):
    return "".join(e["delta"] for e in events if e["type"] == "response.output_text.delta")


def test_a_delta_consumer_gets_a_tail_that_every_closing_event_repeats():
    """Text "see a[", then output_text.done, content_part.done, output_item.done and completed.

    The restorer let the .done carry the held "[" and added no delta.  The
    OpenAI SDK's incremental snapshot, and any client that joins deltas, only
    read deltas: they showed "see a".
    """
    pipe, _token = _pipe()
    stream = StreamRestorer(pipe)
    out = _replay(stream, _message_stream("see a["))
    out += stream.finish()
    assert _deltas(out) == "see a["
    assert _sdk_text(out) == "see a["
    assert [(e["type"], e.get("delta"), e["sequence_number"]) for e in out[3:6]] == [
        ("response.output_text.delta", "see a", 3),
        ("response.output_text.delta", "[", 4),  # last upstream + 1: the .done's own number
        ("response.output_text.done", None, 4),
    ]
    assert len(out) == 9


def test_upstream_numbers_pass_through_and_each_held_text_tail_adds_one_delta():
    """Text tails held up to three kinds of closing event each go out as a delta just before it.

    Upstream events keep their numbers: an added delta used to push every
    later number up by one, which a resume filtered upstream
    (``starting_after``) cannot follow.  The added delta takes last upstream
    + 1, the number of the closing event after it.  The argument tail is
    left to the .done that repeats the call's input: no delta for it.
    """
    pipe, token = _pipe()
    reasoning = {"type": "reasoning", "id": "rs_1", "summary": []}
    message = {"type": "message", "id": "msg_1", "role": "assistant", "content": []}
    call = {"type": "custom_tool_call", "id": "ct_1", "call_id": "c1", "name": "apply_patch"}
    summary = {"output_index": 0, "item_id": "rs_1", "summary_index": 0}
    first = {"output_index": 1, "item_id": "msg_1", "content_index": 0}
    last = {"output_index": 3, "item_id": "msg_2", "content_index": 0}
    events = _numbered([
        {"type": "response.created", "response": {"id": "r1", "output": []}},
        {"type": "response.output_item.added", "output_index": 0, "item": reasoning},
        {"type": "response.reasoning_summary_text.delta", **summary, "delta": "Checking ["},
        {"type": "response.reasoning_summary_text.done", **summary, "text": "Checking ["},
        {"type": "response.output_item.added", "output_index": 1, "item": message},
        {"type": "response.output_text.delta", **first, "delta": f"Hi {token}, see"},
        {"type": "response.output_text.delta", **first, "delta": " a["},
        {"type": "response.content_part.done", **first, "part": {"type": "output_text", "text": f"Hi {token}, see a["}},
        {"type": "response.output_item.added", "output_index": 2, "item": {**call, "input": ""}},
        {"type": "response.custom_tool_call_input.delta", "output_index": 2, "item_id": "ct_1", "delta": "+values = ["},
        {"type": "response.custom_tool_call_input.done", "output_index": 2, "item_id": "ct_1", "input": "+values = ["},
        {"type": "response.output_item.added", "output_index": 3, "item": {**message, "id": "msg_2"}},
        {"type": "response.output_text.delta", **last, "delta": "Bye ["},
        {"type": "response.completed", "response": {"id": "r1", "output": [
            {**message, "id": "msg_2", "content": [{"type": "output_text", "text": "Bye ["}]}]}},
    ])
    stream = StreamRestorer(pipe)
    out = _replay(stream, events)
    upstream = [(e["type"], e["sequence_number"]) for e in events]
    assert [(e["type"], e["sequence_number"]) for e in out] == [
        *upstream[:3], ("response.reasoning_summary_text.delta", 3), *upstream[3:7],
        ("response.output_text.delta", 7), *upstream[7:13], ("response.output_text.delta", 13), upstream[13]]
    assert [e["delta"] for e in out if e["type"].endswith(".delta")] == [
        "Checking ", "[", f"Hi {NRIC}, see", " a", "[", "+values = ", "Bye ", "["]
    assert out[4]["text"] == "Checking ["
    assert out[9]["part"]["text"] == f"Hi {NRIC}, see a["
    assert out[12]["input"] == "+values = ["
    assert stream.finish() == []
    # Resumed after an upstream event, the SDK yields exactly the rest.  Resumed
    # after an added delta, it also skips the closing event that shares its
    # number: the documented collision.
    added = {3, 8, 15}
    for position, seen in enumerate(out):
        skipped = 1 if position in added else 0
        assert _resume(out, seen["sequence_number"]) == out[position + 1 + skipped:]


@pytest.mark.parametrize("closing", ["output_text.done", "content_part.done", "output_item.done"])
def test_a_closing_event_that_repeats_the_whole_text_still_gets_the_tail_as_a_delta_first(closing):
    """Exactly one delta carries the "[", just before the closing event; none follows when the stream dies."""
    pipe, _token = _pipe()
    message = {"type": "message", "id": "msg_1", "role": "assistant"}
    part = {"output_index": 0, "content_index": 0, "item_id": "msg_1"}
    carrier = {
        "output_text.done": {"type": "response.output_text.done", **part, "text": "see a["},
        "content_part.done": {"type": "response.content_part.done", **part,
                              "part": {"type": "output_text", "text": "see a["}},
        "output_item.done": {"type": "response.output_item.done", "output_index": 0,
                             "item": {**message, "content": [{"type": "output_text", "text": "see a["}]}},
    }[closing]
    stream = StreamRestorer(pipe)
    out = _replay(stream, _numbered([
        {"type": "response.output_item.added", "output_index": 0, "item": {**message, "content": []}},
        {"type": "response.output_text.delta", **part, "delta": "see a["},
        carrier,
    ]))
    assert [(e["type"], e.get("delta"), e["sequence_number"]) for e in out] == [
        ("response.output_item.added", None, 0),
        ("response.output_text.delta", "see a", 1),
        ("response.output_text.delta", "[", 2),
        (carrier["type"], None, 2),
    ]
    assert stream.finish() == []


def test_a_done_that_does_not_repeat_the_text_gets_the_tail_as_a_delta_before_it():
    pipe, _token = _pipe()
    part = {"output_index": 0, "content_index": 0, "item_id": "msg_1"}
    events = _numbered([
        {"type": "response.output_item.added", "output_index": 0, "item": {"type": "message", "id": "msg_1"}},
        {"type": "response.output_text.delta", **part, "delta": "see a["},
        {"type": "response.output_text.done", **part},  # a compatible server that leaves out `text`
    ])
    stream = StreamRestorer(pipe)
    out = _replay(stream, events)
    assert out[2:] == [{"type": "response.output_text.delta", **part, "delta": "[", "sequence_number": 2},
                       {"type": "response.output_text.done", **part, "sequence_number": 2}]
    assert stream.finish() == []


def test_a_failed_response_with_an_empty_output_loses_no_held_text():
    """Text "see a[" then response.failed whose output is empty: nothing there repeats the "["."""
    pipe, _token = _pipe()
    stream = StreamRestorer(pipe)
    out = _replay(stream, _numbered([
        *_message_stream("see a[", closed=False, numbered=False),
        {"type": "response.failed", "response": {"id": "r1", "status": "failed", "output": []}},
    ]))
    out += stream.finish()
    assert _deltas(out) == "see a["
    assert [(e["type"], e["sequence_number"]) for e in out[-2:]] == [
        ("response.output_text.delta", 4), ("response.failed", 4)]


def test_a_replay_after_an_eof_tail_gives_a_resumed_consumer_the_continuation():
    """The first stream dies at upstream 3 inside a surrogate; replayed, the upstream continues it at 4.

    Every upstream event keeps its number, so a consumer whose connection
    dropped after upstream event n resumes after n and gets the
    continuation, carrying the tail held from 3.
    """
    pipe, token = _pipe()
    cut = len(token) // 2
    message = {"type": "message", "id": "msg_1", "role": "assistant", "content": []}
    part = {"output_index": 0, "content_index": 0, "item_id": "msg_1"}
    text = f"Hi {token} done. See a["
    upstream = _numbered([
        {"type": "response.created", "response": {"id": "r1", "output": []}},
        {"type": "response.output_item.added", "output_index": 0, "item": message},
        {"type": "response.content_part.added", **part, "part": {"type": "output_text", "text": ""}},
        {"type": "response.output_text.delta", **part, "delta": f"Hi {token[:cut]}"},
        {"type": "response.output_text.delta", **part, "delta": f"{token[cut:]} done."},
        {"type": "response.output_text.delta", **part, "delta": " See a["},
        {"type": "response.output_text.done", **part, "text": text},
        {"type": "response.content_part.done", **part, "part": {"type": "output_text", "text": text}},
        {"type": "response.output_item.done", "output_index": 0,
         "item": {**message, "content": [{"type": "output_text", "text": text}]}},
        {"type": "response.completed", "response": {"id": "r1", "output": [
            {**message, "content": [{"type": "output_text", "text": text}]}]}},
    ])
    first = StreamRestorer(pipe)
    initial = _replay(first, upstream[:4])
    [tail] = first.finish()  # a dead stream: nothing closed the position
    assert [e["sequence_number"] for e in initial] == [0, 1, 2, 3]
    assert initial[3]["delta"] == "Hi " and tail["delta"] == token[:cut]
    assert tail["sequence_number"] == 4  # last upstream + 1

    replayed = _replay(StreamRestorer(pipe), upstream)
    # The "[" held from 5 goes out before the .done at 6, numbered like it.
    assert [e["sequence_number"] for e in replayed] == [0, 1, 2, 3, 4, 5, 6, 6, 7, 8, 9]
    assert replayed[4]["delta"] == f"{NRIC} done."  # the tail held from 3 rides in 4
    for cursor in range(4):
        assert _deltas(initial[:cursor + 1]) + _deltas(_resume(replayed, cursor)) == f"Hi {NRIC} done. See a["
    # The documented collision: resumed after the dead-stream tail's number,
    # the consumer skips upstream 4, the continuation.  The .done and terminal
    # event after it still carry the whole text.
    resumed = _resume(replayed, tail["sequence_number"])
    assert [e["sequence_number"] for e in resumed] == [5, 6, 6, 7, 8, 9]
    assert resumed[2]["text"] == f"Hi {NRIC} done. See a["


def test_a_tail_released_when_a_numbered_stream_ends_takes_the_next_number():
    pipe, _token = _pipe()
    stream = StreamRestorer(pipe)
    out = _replay(stream, _message_stream("see a[", closed=False))
    [tail] = stream.finish()
    assert tail["delta"] == "["
    assert tail["sequence_number"] == out[-1]["sequence_number"] + 1
    assert _resume([*out, tail], out[-1]["sequence_number"]) == [tail]


@pytest.mark.parametrize("closing", ["terminal", "item-done", "dead-stream"])
def test_deltas_added_at_one_point_take_last_upstream_plus_one_then_the_next_numbers(closing):
    """Two parts of one item still hold text when the response ends, the item ends, or the stream dies.

    The first delta shares last upstream + 1 with the closing event after it;
    the second used to share it too.
    """
    pipe, _token = _pipe()
    at = {"output_index": 0, "item_id": "rs_1"}
    reasoning = {"type": "reasoning", "id": "rs_1"}
    events = [
        {"type": "response.output_item.added", "output_index": 0, "item": reasoning},
        {"type": "response.reasoning_text.delta", **at, "content_index": 0, "delta": "trace ["},
        {"type": "response.reasoning_summary_text.delta", **at, "summary_index": 0, "delta": "Summary ["},
    ]
    if closing == "terminal":
        events.append({"type": "response.incomplete", "response": {"id": "r1", "output": []}})
    elif closing == "item-done":
        events.append({"type": "response.output_item.done", "output_index": 0, "item": reasoning})
    stream = StreamRestorer(pipe)
    out = _replay(stream, _numbered(events))
    out += stream.finish()
    assert [(e["type"], e.get("delta"), e["sequence_number"]) for e in out[3:]] == [
        ("response.reasoning_text.delta", "[", 3),
        ("response.reasoning_summary_text.delta", "[", 4),
        *([(events[3]["type"], None, 3)] if closing != "dead-stream" else []),
    ]


def _read_once(events):
    """What a consumer keeps that drops every event whose sequence number it has already read."""
    seen, kept = set(), []
    for event in events:
        if event["sequence_number"] not in seen:
            seen.add(event["sequence_number"])
            kept.append(event)
    return kept


@pytest.mark.parametrize("end", ["dead-stream", "failed", "failed-single-event"])
def test_tails_of_two_output_items_take_increasing_numbers_so_a_deduplicating_consumer_keeps_both(end):
    """Output 0 holds the "[" of "first [", output 1 the "[[MY_NR" of "second [[MY_NR".

    Then the stream dies, or the response fails with an empty output, which
    repeats neither tail.  Both tails were numbered 2 ([0, 1, 2, 2]), so a
    consumer that drops a number it has read lost the second.
    """
    pipe, _token = _pipe()
    events = [
        {"type": "response.output_text.delta", "output_index": 0, "content_index": 0, "item_id": "msg_0",
         "delta": "first ["},
        {"type": "response.output_text.delta", "output_index": 1, "content_index": 0, "item_id": "msg_1",
         "delta": "second [[MY_NR"},
    ]
    if end != "dead-stream":
        events.append({"type": "response.failed", "response": {"id": "r1", "status": "failed", "output": []}})
    stream = StreamRestorer(pipe)
    if end == "failed-single-event":
        out = [stream.restore_event(event) for event in _numbered(events)] + stream.flush()
    else:
        out = _replay(stream, _numbered(events)) + stream.finish()
    assert [(e["type"], e.get("output_index"), e.get("delta"), e["sequence_number"]) for e in out] == [
        ("response.output_text.delta", 0, "first ", 0),
        ("response.output_text.delta", 1, "second ", 1),
        ("response.output_text.delta", 0, "[", 2),
        ("response.output_text.delta", 1, "[[MY_NR", 3),
        *([("response.failed", None, None, 2)] if end != "dead-stream" else []),  # shares the first tail's number
    ]
    kept = _read_once(out)
    assert ["".join(e["delta"] for e in kept if e.get("output_index") == index) for index in (0, 1)] == [
        "first [", "second [[MY_NR"]
    assert stream.finish() == []


def test_a_stream_that_does_not_number_its_events_gets_no_numbers():
    pipe, _token = _pipe()
    stream = StreamRestorer(pipe)
    out = _replay(stream, _message_stream("see a[", closed=False, numbered=False))
    assert stream.finish() == [{"type": "response.output_text.delta", "item_id": "msg_1", "output_index": 0,
                                "content_index": 0, "logprobs": [], "delta": "["}]
    assert not any("sequence_number" in e for e in out)


# --------------------------------------------------------------------------- #
# Arguments a call still holds when it ends
# --------------------------------------------------------------------------- #
def _truncated_arguments(token):
    """Arguments cut off by the token limit in the middle of a second surrogate."""
    return f'{{"content": "NRIC {token}, next [[MY_NR'


def test_chat_call_tail_rides_in_the_chunk_that_finishes_its_choice():
    pipe, token = _pipe()
    arguments = _truncated_arguments(token)

    def chunk(function, finish=None):
        return {"choices": [{"index": 0, "delta": {"tool_calls": [{"index": 0, "function": function}]}
                             if function else {}, "finish_reason": finish}]}

    stream = StreamRestorer(pipe)
    out = [
        stream.restore_event(chunk({"name": "write_file", "arguments": ""})),
        stream.restore_event(chunk({"arguments": arguments})),
        stream.restore_event(chunk(None, finish="length")),
    ]
    sent = [e["choices"][0]["delta"].get("tool_calls", [{"function": {"arguments": ""}}])[0]["function"]["arguments"]
            for e in out]
    assert sent[1].endswith("next ")
    assert out[2]["choices"][0]["delta"] == {"tool_calls": [{"index": 0, "function": {"arguments": "[[MY_NR"}}]}
    assert "".join(sent) == f'{{"content": "NRIC {NRIC}, next [[MY_NR'
    assert stream.finish() == []


def test_chat_call_tail_of_an_unfinished_choice_goes_out_when_the_stream_ends():
    pipe, token = _pipe()
    stream = StreamRestorer(pipe)
    stream.restore_event({"choices": [{"index": 0, "delta": {"tool_calls": [
        {"index": 1, "function": {"name": "write_file", "arguments": _truncated_arguments(token)}}]}}]})
    [chunk] = stream.finish()
    assert chunk["object"] == "chat.completion.chunk"
    assert chunk["choices"] == [{"index": 0, "delta": {"tool_calls": [
        {"index": 1, "function": {"arguments": "[[MY_NR"}}]}}]


@pytest.mark.parametrize("name,held", [("Write", True), ("Bash", False)])
def test_anthropic_call_tail_goes_out_before_its_block_stops(name, held):
    pipe, token = _pipe()
    arguments = _truncated_arguments(token)
    stream = StreamRestorer(pipe)
    out = _replay(stream, [
        {"type": "content_block_start", "index": 1, "content_block": {"type": "tool_use", "id": "t1", "name": name}},
        {"type": "content_block_delta", "index": 1, "delta": {"type": "input_json_delta", "partial_json": arguments}},
        {"type": "content_block_stop", "index": 1},
        {"type": "message_stop"},
    ])
    deltas = [e["delta"]["partial_json"] for e in out if e["type"] == "content_block_delta"]
    if held:  # restored, so the possible surrogate at the end was held back
        assert deltas == [f'{{"content": "NRIC {NRIC}, next ', "[[MY_NR"]
    else:  # passed through untouched: nothing was held, nothing is repeated
        assert deltas == [arguments]
    assert [e["type"] for e in out][-2:] == ["content_block_stop", "message_stop"]
    assert stream.finish() == []


def test_responses_call_tail_is_carried_by_arguments_done_without_call_id():
    pipe, token = _pipe()
    arguments = _truncated_arguments(token)
    item = {"type": "function_call", "id": "fc_1", "call_id": "c1", "name": "apply_patch"}
    stream = StreamRestorer(pipe)
    out = _replay(stream, [
        {"type": "response.output_item.added", "output_index": 0, "item": {**item, "arguments": ""}},
        {"type": "response.function_call_arguments.delta", "output_index": 0, "item_id": "fc_1", "delta": arguments},
        {"type": "response.function_call_arguments.done", "output_index": 0, "item_id": "fc_1",
         "arguments": arguments},
        {"type": "response.output_item.done", "output_index": 0, "item": {**item, "arguments": arguments}},
    ])
    assert [e["type"] for e in out] == [
        "response.output_item.added", "response.function_call_arguments.delta",
        "response.function_call_arguments.done", "response.output_item.done",
    ]
    assert out[1]["delta"] == f'{{"content": "NRIC {NRIC}, next '
    assert out[2]["arguments"] == f'{{"content": "NRIC {NRIC}, next [[MY_NR'
    assert stream.finish() == []


def test_responses_call_tail_is_carried_by_its_done_not_into_the_next_call():
    """A compatible server that omits output_index puts every call at one position."""
    pipe, token = _pipe()

    def call(n, text):
        item = {"type": "custom_tool_call", "id": f"ct_{n}", "call_id": f"c{n}", "name": "apply_patch"}
        return [
            {"type": "response.output_item.added", "item": {**item, "input": ""}},
            {"type": "response.custom_tool_call_input.delta", "item_id": f"ct_{n}", "delta": text},
            {"type": "response.custom_tool_call_input.done", "item_id": f"ct_{n}", "input": text},
        ]

    out = _replay(StreamRestorer(pipe), call(1, "+values = [") + call(2, f"+id = {token}"))
    assert [e["delta"] for e in out if e["type"].endswith(".delta")] == [
        "+values = ", f"+id = {NRIC}"]
    assert [e["input"] for e in out if e["type"].endswith(".done")] == ["+values = [", f"+id = {NRIC}"]


_ARGUMENT_DELTA = {"custom_tool_call": "response.custom_tool_call_input.delta",
                   "function_call": "response.function_call_arguments.delta"}


def _call_with_an_open_tail(kind="custom_tool_call", text="+values = ["):
    """A call whose input so far, ``text``, ends in what could still start a surrogate."""
    return [
        {"type": "response.output_item.added", "output_index": 0,
         "item": {"type": kind, "id": "ct_1", "call_id": "c1", "name": "apply_patch"}},
        {"type": _ARGUMENT_DELTA[kind], "output_index": 0, "item_id": "ct_1", "delta": text},
    ]


@pytest.mark.parametrize("kind", ["custom_tool_call", "function_call"])
def test_responses_call_tail_goes_out_when_the_stream_ends_without_done(kind):
    pipe, _token = _pipe()
    stream = StreamRestorer(pipe)
    out = _replay(stream, _call_with_an_open_tail(kind))
    assert out[1]["delta"] == "+values = "
    assert stream.finish() == [{"type": _ARGUMENT_DELTA[kind], "item_id": "ct_1", "output_index": 0, "delta": "["}]
    assert stream.finish() == []


@pytest.mark.parametrize("terminal", ["response.completed", "response.incomplete", "response.failed"])
def test_responses_call_tail_rides_in_a_terminal_event_when_the_call_never_finished(terminal):
    """The response ends (token limit, failure) without the call's .done; its output repeats the input."""
    pipe, _token = _pipe()
    stream = StreamRestorer(pipe)
    call = {"type": "custom_tool_call", "id": "ct_1", "call_id": "c1", "name": "apply_patch", "input": "+values = ["}
    events = [*_call_with_an_open_tail(), {"type": terminal, "response": {"id": "r1", "output": [call]}}]
    out = _replay(stream, [{**event, "sequence_number": n} for n, event in enumerate(events)])
    assert [(e["type"], e.get("delta"), e["sequence_number"]) for e in out] == [
        ("response.output_item.added", None, 0),
        ("response.custom_tool_call_input.delta", "+values = ", 1),
        (terminal, None, 2),
    ]
    assert out[2]["response"]["output"][0]["input"] == "+values = ["
    assert stream.finish() == []


@pytest.mark.parametrize("output", [
    [],
    [{"type": "custom_tool_call", "id": "ct_1", "call_id": "c1", "name": "apply_patch"}],
    [{"type": "custom_tool_call", "id": "ct_2", "call_id": "c2", "name": "apply_patch", "input": "+other = []"}],
], ids=["empty-output", "call-without-input", "another-call-at-its-index"])
def test_a_terminal_event_that_does_not_repeat_the_input_gets_the_call_tail_as_a_delta_first(output):
    """Only a terminal event whose output holds this call's input carries the tail; it used to drop it anyway."""
    pipe, _token = _pipe()
    stream = StreamRestorer(pipe)
    events = [*_call_with_an_open_tail(), {"type": "response.failed", "response": {"id": "r1", "output": output}}]
    out = _replay(stream, _numbered(events))
    assert [(e["type"], e.get("delta"), e["sequence_number"]) for e in out] == [
        ("response.output_item.added", None, 0),
        ("response.custom_tool_call_input.delta", "+values = ", 1),
        ("response.custom_tool_call_input.delta", "[", 2),
        ("response.failed", None, 2),
    ]
    assert stream.finish() == []


_CALL = {"type": "custom_tool_call", "id": "ct_1", "call_id": "c1", "name": "apply_patch"}
_INPUT = "+values = [[MY_NR"
_HELD = {  # what a closing event holds for the call -> whether that carries the held "[[MY_NR"
    "same-id-empty": ({**_CALL, "input": ""}, False),
    "same-id-partial": ({**_CALL, "input": "+values = "}, False),
    "same-id-full": ({**_CALL, "input": _INPUT}, True),
    "missing-id": ({k: v for k, v in _CALL.items() if k != "id"} | {"input": _INPUT}, False),
    "different-id": ({**_CALL, "id": "ct_2", "input": _INPUT}, False),
    "different-call-id": ({**_CALL, "call_id": "c2", "input": _INPUT}, False),
}


def _closing_with(kind, item):
    """A closing event holding ``item``: in a terminal response's output, as an item .done, or as an input .done."""
    if kind in ("completed", "incomplete", "failed"):
        return {"type": f"response.{kind}", "response": {"id": "r1", "status": kind, "output": [item]}}
    if kind == "item-done":
        return {"type": "response.output_item.done", "output_index": 0, "item": item}
    if item["type"] == "function_call":
        done = {"type": "response.function_call_arguments.done", "output_index": 0, "arguments": item["arguments"]}
    else:
        done = {"type": "response.custom_tool_call_input.done", "output_index": 0, "input": item["input"]}
    if "id" in item:
        done["item_id"] = item["id"]  # an input .done names its item by item_id; it has no call_id field
    return done


def _held_input(closing):
    """The call input a closing event built by _closing_with() holds."""
    if "response" in closing:
        return closing["response"]["output"][0]["input"]
    return closing.get("item", closing)["input"]


@pytest.mark.parametrize("kind,case", [
    (kind, case) for kind in ("failed", "item-done", "input-done") for case in _HELD
    if (kind, case) != ("input-done", "different-call-id")  # input .done has no call_id (see the call_id tests below)
])
def test_a_closing_event_carries_a_call_tail_only_when_this_calls_input_there_holds_it(kind, case):
    """Input "+values = [[MY_NR" holds back "[[MY_NR"; then a closing event holds the call, or what looks like it.

    Any string input counted as the whole input, and a terminal item without
    an id as this call, so an empty or cut-off copy dropped the tail and no
    event carried "[[MY_NR".  Only this call's own input holding the tail
    carries it; before any other closing event it goes out as a delta.
    """
    item, carried = _HELD[case]
    # Input .done names the item by item_id; it has no call_id field.
    pipe, _token = _pipe()
    stream = StreamRestorer(pipe)
    closing = _closing_with(kind, item)
    out = _replay(stream, _numbered([*_call_with_an_open_tail(text=_INPUT), closing]))
    delta = "response.custom_tool_call_input.delta"
    assert [(e["type"], e.get("delta"), e["sequence_number"]) for e in out] == [
        ("response.output_item.added", None, 0),
        (delta, "+values = ", 1),
        *([] if carried else [(delta, "[[MY_NR", 2)]),
        (closing["type"], None, 2),
    ]
    # No case loses bytes: the deltas hold the whole input, or the closing event does.
    sent = "".join(e["delta"] for e in out if e["type"] == delta)
    assert sent == _INPUT or (carried and _held_input(out[-1]) == _INPUT)
    assert stream.finish() == []


@pytest.mark.parametrize("before,tail", [("+a = {token}\n+b = ", "[[MY_NR"), ("+values = [[1], ", "[")],
                         ids=["earlier-surrogate", "earlier-bracket"])
def test_a_cut_off_copy_does_not_carry_a_tail_whose_text_it_holds_only_earlier(before, tail):
    """A failed response holds this call's input cut off just before the held tail.

    The tail's text occurs earlier in that copy (the start of a whole
    surrogate, a "[" of the input), but not where the deltas left the tail.
    """
    pipe, token = _pipe()
    copy = before.format(token=token)  # the input up to the tail, as the upstream sends it
    assert tail in copy  # what a bare substring test would take for the tail
    stream = StreamRestorer(pipe)
    out = _replay(stream, _numbered([
        *_call_with_an_open_tail(text=copy + tail),
        _closing_with("failed", {**_CALL, "input": copy}),
    ]))
    assert [e["delta"] for e in out if e["type"] == "response.custom_tool_call_input.delta"] == [
        before.format(token=NRIC), tail]
    assert stream.finish() == []


@pytest.mark.parametrize("done", [
    {"type": "response.custom_tool_call_input.done", "output_index": 0, "item_id": "ct_1"},
    {"type": "response.output_item.done", "output_index": 0, "item": {"type": "custom_tool_call", "id": "ct_1"}},
], ids=["input-done", "item-done"])
def test_responses_call_tail_goes_out_as_a_delta_before_a_done_that_does_not_repeat_the_input(done):
    """The .done closes the call without its input, so the tail cannot ride in it."""
    pipe, _token = _pipe()
    stream = StreamRestorer(pipe)
    out = _replay(stream, [*_call_with_an_open_tail(), done])
    assert [(e["type"], e.get("delta")) for e in out[1:]] == [
        ("response.custom_tool_call_input.delta", "+values = "),
        ("response.custom_tool_call_input.delta", "["),
        (done["type"], None),
    ]
    assert out[2] == {"type": "response.custom_tool_call_input.delta", "item_id": "ct_1", "output_index": 0,
                      "delta": "["}
    assert stream.finish() == []


def test_responses_call_tail_is_not_sent_again_after_a_done_repeats_the_input_and_both_call_ids_are_absent():
    pipe, _token = _pipe()
    stream = StreamRestorer(pipe)
    open_call = _call_with_an_open_tail()
    open_call[0]["item"].pop("call_id")  # the .done event has no call_id either
    out = _replay(stream, [
        *open_call,
        {"type": "response.custom_tool_call_input.done", "output_index": 0, "item_id": "ct_1", "input": "+values = ["},
        {"type": "response.completed", "response": {"id": "r1", "output": []}},
    ])
    assert [e["type"] for e in out] == [
        "response.output_item.added", "response.custom_tool_call_input.delta",
        "response.custom_tool_call_input.done", "response.completed",
    ]
    assert out[2]["input"] == "+values = ["
    assert stream.finish() == []


_ARGUMENT_DONE = {"custom_tool_call": ("response.custom_tool_call_input.done", "input"),
                  "function_call": ("response.function_call_arguments.done", "arguments")}


@pytest.mark.parametrize("kind", ["custom_tool_call", "function_call"])
def test_an_argument_done_without_call_id_carries_the_tail_it_repeats(kind):
    """The official .done events have no call_id; they name their item by item_id alone.

    The added item has call_id c1.  A .done that repeats the input under the same
    item_id carries the tail, and a missing call_id is not a contradiction.
    """
    pipe, _token = _pipe()
    done_type, field = _ARGUMENT_DONE[kind]
    done = {"type": done_type, "output_index": 0, "item_id": "ct_1", field: _INPUT}
    assert "call_id" not in done
    events = _numbered([*_call_with_an_open_tail(kind, _INPUT), done])
    for out in _through_each_api(pipe, events):
        assert [(e["type"], e.get("delta"), e["sequence_number"]) for e in out] == [
            ("response.output_item.added", None, 0),
            (_ARGUMENT_DELTA[kind], "+values = ", 1),
            (done_type, None, 2),
        ]
        assert out[-1][field] == _INPUT


@pytest.mark.parametrize("kind", ["custom_tool_call", "function_call"])
@pytest.mark.parametrize("call_id,carried", [("c1", True), ("c2", False)], ids=["same-call-id", "different-call-id"])
def test_an_argument_done_that_does_name_a_call_id_must_name_the_added_one(kind, call_id, carried):
    """A call_id that is there is compared; only an absent one is let through."""
    pipe, _token = _pipe()
    done_type, field = _ARGUMENT_DONE[kind]
    done = {"type": done_type, "output_index": 0, "item_id": "ct_1", "call_id": call_id, field: _INPUT}
    events = _numbered([*_call_with_an_open_tail(kind, _INPUT), done])
    for out in _through_each_api(pipe, events):
        assert [(e["type"], e.get("delta"), e["sequence_number"]) for e in out] == [
            ("response.output_item.added", None, 0),
            (_ARGUMENT_DELTA[kind], "+values = ", 1),
            *([] if carried else [(_ARGUMENT_DELTA[kind], "[[MY_NR", 2)]),
            (done_type, None, 2),
        ]


# --------------------------------------------------------------------------- #
# Where a call's held tail starts: counted per call, whatever a delta's shape
# --------------------------------------------------------------------------- #
def _through_each_api(pipe, events):
    """``events`` through restore_events() and finish(), restore_event() and flush(), and the two mixed."""
    half = len(events) // 2
    multi, single, mixed = StreamRestorer(pipe), StreamRestorer(pipe), StreamRestorer(pipe)
    return [
        _replay(multi, events) + multi.finish(),
        [single.restore_event(event) for event in events] + single.flush(),
        _replay(mixed, events[:half]) + [mixed.restore_event(event) for event in events[half:]] + mixed.finish(),
    ]


_FUNCTION_CALL = {"type": "function_call", "id": "ct_1", "call_id": "c1", "name": "apply_patch"}


@pytest.mark.parametrize("closing", ["item-done", "input-done", "completed", "incomplete", "failed"])
@pytest.mark.parametrize("named", [1, 0], ids=["item_id-on-the-second-delta", "item_id-on-the-first-delta"])
def test_a_call_counts_what_its_deltas_carried_whatever_their_shape(closing, named):
    """Call ct_1 streams "[1] prefix " then "[", one delta naming its item; a closing copy stops at "[1] prefix ".

    The count of what a call's deltas carried started again when a delta's
    shape changed, so the held "[" seemed to start at 0, where the cut-off
    copy has a "[".  The copy seemed to carry it, and no event held the last
    "[".  Counted per call, the "[" starts at 11, which the copy does not reach.
    """
    pipe, _token = _pipe()
    deltas = [{"type": "response.function_call_arguments.delta", "output_index": 0, "delta": text}
              for text in ("[1] prefix ", "[")]
    deltas[named]["item_id"] = "ct_1"
    events = _numbered([
        {"type": "response.output_item.added", "output_index": 0, "item": {**_FUNCTION_CALL, "arguments": ""}},
        *deltas,
        _closing_with(closing, {**_FUNCTION_CALL, "arguments": "[1] prefix "}),
    ])
    delta = "response.function_call_arguments.delta"
    for out in _through_each_api(pipe, events):
        assert [(e["type"], e.get("delta"), e["sequence_number"]) for e in out] == [
            ("response.output_item.added", None, 0),
            (delta, "[1] prefix ", 1),
            (delta, "", 2),
            (delta, "[", 3),  # the held "[", before the closing event, numbered like it
            (events[3]["type"], None, 3),
        ]


def _shared_position_call(n, *texts, done, named=True):
    """Call ct_<n> from a server that leaves out output_index, so every call is at one position.

    Its output_item.added, a delta per text (naming the item if ``named``), and an output_item.done holding ``done``.
    """
    item = {"type": "custom_tool_call", "id": f"ct_{n}", "call_id": f"c{n}", "name": "apply_patch"}
    at = {"item_id": f"ct_{n}"} if named else {}
    return [
        {"type": "response.output_item.added", "item": {**item, "input": ""}},
        *[{"type": "response.custom_tool_call_input.delta", **at, "delta": text} for text in texts],
        {"type": "response.output_item.done", "item": {**item, "input": done}},
    ]


def test_each_call_at_a_shared_position_counts_its_own_input():
    """ct_1 then ct_2 at one position; ct_2's .done repeats its whole input "+b = [".

    ct_2's output_item.added names another item than ct_1's deltas did, so
    ct_2's input is counted from 0 and its .done carries the "[".
    """
    pipe, _token = _pipe()
    events = _shared_position_call(1, "+a = 1\n", done="+a = 1\n") + _shared_position_call(2, "+b = [", done="+b = [")
    for out in _through_each_api(pipe, events):
        assert [e["delta"] for e in out if e["type"] == "response.custom_tool_call_input.delta"] == [
            "+a = 1\n", "+b = "]
        assert out[-1] == events[-1]


@pytest.mark.parametrize("case", ["same-item-added-again", "named-delta-before-its-item",
                                  "unnamed-delta-before-its-item"])
def test_a_calls_count_goes_on_unless_its_deltas_named_another_item(case):
    """The last call's input is "[1] prefix [", and its .done holds "[1] prefix ".

    "same-item-added-again": ct_1's output_item.added comes again inside the
    call.  Otherwise a delta of ct_2 comes before ct_2's output_item.added,
    at the position ct_1 had, naming ct_2 or no item.  Counting from 0 at the
    added item would put the held "[" at 0, where the cut-off copy has one,
    and lose it.  The count starts again only if every delta counted so far
    named one other item; counting another call's delta too can cost a
    duplicate, never bytes.
    """
    pipe, _token = _pipe()
    delta = "response.custom_tool_call_input.delta"
    if case == "same-item-added-again":
        events = _shared_position_call(1, "[1] prefix ", "[", done="[1] prefix ")
        events.insert(2, events[0])
    else:
        named = case == "named-delta-before-its-item"
        early = {"type": delta, **({"item_id": "ct_2"} if named else {}), "delta": "[1] prefix "}
        events = [*_shared_position_call(1, "+a = 1\n", done="+a = 1\n"), early,
                  *_shared_position_call(2, "[", done="[1] prefix ", named=named)]
    for out in _through_each_api(pipe, events):
        assert [e["delta"] for e in out if e["type"] == delta][-3:] == ["[1] prefix ", "", "["]
        assert out[-1] == events[-1]


# --------------------------------------------------------------------------- #
# An unknown call or item identity cannot prove that a closing carrier has it
# --------------------------------------------------------------------------- #
_HELD_INPUT = "+values = [[MY_NR"
_SAFE_INPUT = "+values = "


def _identity_case(streamed, carrier, closing):
    """One streamed input and the closing event's purported copy of it."""
    item = {"type": "custom_tool_call", "name": "apply_patch", **streamed}
    held = {**item, "input": _HELD_INPUT} | carrier
    events = [
        {"type": "response.output_item.added", "output_index": 0, "item": item},
        {"type": "response.custom_tool_call_input.delta", "output_index": 0, "delta": _HELD_INPUT},
        _closing_with(closing, held),
    ]
    return events


def _closing_input(event):
    """The full input as held by one of _closing_with()'s three carrier shapes."""
    if "response" in event:
        return event["response"]["output"][0].get("input")
    return event.get("item", event).get("input")


def _assert_identity_case(pipe, events, closing, carries):
    delta = "response.custom_tool_call_input.delta"
    for out in _through_each_api(pipe, events):
        emitted = [event["delta"] for event in out if event["type"] == delta]
        assert emitted == ([_SAFE_INPUT] if carries else [_SAFE_INPUT, "[[MY_NR"])
        assert _closing_input(out[-1]) == _HELD_INPUT


@pytest.mark.parametrize("closing", ["item-done", "input-done", "completed", "incomplete", "failed"])
def test_a_carrier_without_the_streamed_item_id_cannot_suppress_a_tail(closing):
    """Added ct_1/c1 streams its tail without an item_id; a full copy with no id does not prove it's ct_1's.

    A missing delta item_id used to be a wildcard, so every closing shape
    accepted the copy even when it omitted ct_1's id.  A missing carrier id
    must instead get the held tail as a delta.
    """
    pipe, _token = _pipe()
    events = _identity_case(
        {"id": "ct_1", "call_id": "c1"}, {"id": None}, closing)
    for event in events:
        if event.get("type") == "response.output_item.done":
            event["item"].pop("id", None)
        elif event.get("type") == "response.custom_tool_call_input.done":
            event.pop("item_id", None)
        elif event.get("type") in ("response.completed", "response.incomplete", "response.failed"):
            event["response"]["output"][0].pop("id", None)
    _assert_identity_case(pipe, events, closing, carries=False)


@pytest.mark.parametrize("closing", ["item-done", "input-done", "completed", "incomplete", "failed"])
def test_a_carrier_cannot_claim_a_call_id_the_added_item_did_not_have(closing):
    """An added ct_1 with no call_id is not the carrier that claims call_id c2."""
    pipe, _token = _pipe()
    events = _identity_case({"id": "ct_1"}, {"call_id": "c2"}, closing)
    if closing == "input-done":
        events[-1]["call_id"] = "c2"
    _assert_identity_case(pipe, events, closing, carries=False)


@pytest.mark.parametrize("closing", ["item-done", "completed", "incomplete", "failed"])
def test_a_carrier_missing_a_known_call_id_does_not_prove_the_same_call(closing):
    """A streamed c1 and an item snapshot without call_id are not known-equal.

    Input .done is not in this list: it never has a call_id, and names its item by item_id alone.
    """
    pipe, _token = _pipe()
    events = _identity_case({"id": "ct_1", "call_id": "c1"}, {"call_id": None}, closing)
    for event in events:
        if event.get("type") == "response.output_item.done":
            event["item"].pop("call_id", None)
        elif event.get("type") in ("response.completed", "response.incomplete", "response.failed"):
            event["response"]["output"][0].pop("call_id", None)
    _assert_identity_case(pipe, events, closing, carries=False)


@pytest.mark.parametrize("streamed,carrier", [
    ({}, {"id": "ct_1", "call_id": "c2"}),
    ({"call_id": "c1"}, {"id": "ct_1", "call_id": "c1"}),
], ids=["both-unknown", "item-id-unknown"])
@pytest.mark.parametrize("closing", ["item-done", "input-done", "completed", "incomplete", "failed"])
def test_an_unknown_streamed_identity_never_suppresses_a_tail(streamed, carrier, closing):
    """A carrier cannot establish the item or call id the added item omitted."""
    pipe, _token = _pipe()
    events = _identity_case(streamed, carrier, closing)
    _assert_identity_case(pipe, events, closing, carries=False)


@pytest.mark.parametrize("closing", ["item-done", "input-done", "completed", "incomplete", "failed"])
def test_known_item_ids_and_two_absent_call_ids_can_still_carry_a_tail(closing):
    """The same known item id and call_id absent on both sides is enough to carry the tail."""
    pipe, _token = _pipe()
    events = _identity_case({"id": "ct_1"}, {"id": "ct_1"}, closing)
    _assert_identity_case(pipe, events, closing, carries=True)


# --------------------------------------------------------------------------- #
# A carrier must agree with the item ids the call's own deltas named
# --------------------------------------------------------------------------- #
@pytest.mark.parametrize("closing", ["item-done", "input-done", "completed", "incomplete", "failed"])
@pytest.mark.parametrize("added,named,carried", [
    ("ct_B", ("ct_B", "ct_B"), True),   # the deltas name the carrier's own item
    ("ct_B", (None, None), True),       # the deltas name no item: nothing to contradict
    ("ct_B", ("ct_A", "ct_A"), False),  # every delta names A, the carrier is B
    ("ct_B", (None, "ct_A"), False),    # only the last delta names A
    ("ct_B", ("ct_A", None), False),    # only the first delta names A
    ("ct_B", ("ct_B", "ct_A"), False),  # the deltas name both
    ("ct_A", ("ct_A", "ct_A"), False),  # the added item is A too: the carrier B is not it
], ids=["names-the-carrier", "names-nothing", "names-another-item", "last-names-another-item",
        "first-names-another-item", "names-two-items", "carrier-is-not-the-added-item"])
def test_a_carrier_cannot_suppress_a_tail_the_deltas_credited_to_another_item(closing, added, named, carried):
    """Deltas named item A; a closing copy of item B at the same output index holds the tail's text.

    ``_carries`` compared the carrier with ``output_item.added`` only, and
    treated deltas that named an item inconsistently (or only some of them) as
    naming none.  The copy of B then took the tail of A's input and no event
    held it.  Whatever the deltas named must agree with the carrier's item.
    """
    pipe, _token = _pipe()
    base = {k: v for k, v in _CALL.items() if k != "call_id"}  # call ids are not what this test is about
    call = {**base, "id": "ct_B", "input": _INPUT}
    texts = ("+values = ", "[[MY_NR")
    delta = "response.custom_tool_call_input.delta"
    events = _numbered([
        {"type": "response.output_item.added", "output_index": 0, "item": {**base, "id": added}},
        *({"type": delta, "output_index": 0, **({"item_id": item} if item else {}), "delta": text}
          for item, text in zip(named, texts)),
        _closing_with(closing, call),
    ])
    for out in _through_each_api(pipe, events):
        emitted = [e["delta"] for e in out if e["type"] == delta]
        assert emitted == ["+values = ", "", *([] if carried else ["[[MY_NR"])]
        assert out[-1]["sequence_number"] == 3  # an added tail delta takes the closing event's number
        assert _closing_input(out[-1]) == _INPUT
        # Either the deltas hold the whole input, or the carrier does: no bytes are lost.
        assert "".join(emitted) == _INPUT or carried


def test_a_split_surrogate_after_a_complete_one_in_the_same_delta_is_restored():
    """The "[[" of the second surrogate is split across deltas; the first is whole."""
    pipe, token = _pipe()
    phone = "+60 12-345 6789"
    second = pipe.redact(f"phone {phone}").text.split(maxsplit=1)[-1]
    restorer = StreamRestorer(pipe)
    first_half = f"NRIC {token} and phone ["
    out = restorer.feed(first_half, slot=("c", 0)) + restorer.feed(second[1:] + " ok", slot=("c", 0))
    assert out == f"NRIC {NRIC} and phone {phone} ok"
