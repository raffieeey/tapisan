"""Restoring surrogates in a provider response.

A response has two kinds of string.  Text is shown to the user, so it is always
restored.  Tool-call arguments are *executed*: restoring a surrogate there hands
the real value to whatever the tool does with it, and a shell or HTTP tool can
send it anywhere.  So arguments are restored only for tools the policy names
(:meth:`tapisan.policy.Policy.allows_tool_restore`); every other tool, and any
tool call whose name cannot be determined, keeps the surrogate.

``ResponseRestorer`` handles a complete JSON response.  ``StreamRestorer`` adds
the server-sent-event shapes of the three wire formats TAPISAN proxies: OpenAI
Chat Completions, OpenAI Responses and Anthropic Messages.
"""

from __future__ import annotations

import re
from typing import Any

from .anonymizer.vault import TOKEN_RE
from .pipeline import Pipeline
from .policy import Policy

# Never rewritten, wherever they appear.
_STRUCTURAL = frozenset(
    {"role", "type", "model", "object", "finish_reason", "tool_call_id", "index",
     "stop_reason", "stop_sequence"}
)
# Identity of a tool call rather than its input.
_TOOL_META = frozenset({"name", "id", "call_id", "item_id", "status", "server_label"})
_TOOL_USE_TYPES = frozenset({"tool_use", "server_tool_use", "mcp_tool_use"})

# `response.function_call_arguments.delta`, `response.custom_tool_call_input.done`,
# `response.mcp_call_arguments.delta`, `response.code_interpreter_call_code.delta` ...
_RESPONSES_TOOL_EVENT = re.compile(r"^response\.[a-z_]*_call[a-z_]*\.(?:delta|done)$")

# The tail of a buffer that could still grow into `[[TYPE_HEX]]`.
_PARTIAL_TOKEN = re.compile(r"\[(?:\[\s*(?:[A-Z][A-Za-z0-9_:]{0,60}\s*\]?)?)?$")

# After these a Responses stream carries no more deltas.
_RESPONSES_TERMINAL = frozenset({"response.completed", "response.incomplete", "response.failed"})
# The fields that place a Responses delta in the response; the rest is payload.
_RESPONSES_POSITION = ("type", "item_id", "output_index", "content_index", "summary_index")
# Where a Responses call's whole input arrives: `arguments` (function and MCP
# calls), `input` (custom tool calls), `code` (code interpreter).
_CALL_INPUT = ("arguments", "input", "code")


def _ident(value: Any) -> str | int | None:
    """``value`` if it can name or place something, else ``None``.

    An id or an index arrives in an event of the upstream's making, and it is
    used as a dict key and compared.  Only a ``str`` or an ``int`` (not a
    ``bool``, which would equal ``0`` and ``1``) can do that without raising.
    Anything else is as good as missing: an unusable id names nothing, and an
    unusable index puts the event at no position.
    """
    if isinstance(value, str) or (isinstance(value, int) and not isinstance(value, bool)):
        return value
    return None


def _part(event: dict[str, Any]) -> tuple:
    """The part of its output item a Responses event addresses; ``()`` for the item.

    Content parts and summary parts are numbered separately, so content 0
    and summary 0 of one reasoning item are two different parts.
    """
    if "content_index" in event:
        return ("content", _ident(event["content_index"]))
    if "summary_index" in event:
        return ("summary", _ident(event["summary_index"]))
    return ()


def _closes(done: dict[str, Any], key: tuple) -> bool:
    """Whether the Responses closing event ``done`` ends the stream position ``key``.

    A terminal event ends every position; a part's ``.done`` that part; any
    other ``.done`` (an item's, a call's) every position of its output item.
    """
    if key[0] != "output":
        return False
    if done.get("type") in _RESPONSES_TERMINAL:
        return True
    part = _part(done)
    return key[1] == _ident(done.get("output_index")) and (not part or key[2:] == part)


def tool_call_name(node: dict[str, Any]) -> str | None:
    """Name of the tool a JSON object is a call to; ``None`` if it is not a call.

    An empty string means "a tool call, but it does not say which tool".  The
    policy treats that as untrusted, whatever the call's type: ``tool_use`` or
    ``function_call`` says what kind of call it is, not which tool it calls.
    """
    kind = node.get("type")
    typed = isinstance(kind, str) and (kind in _TOOL_USE_TYPES or kind.endswith("_call"))
    if typed or "arguments" in node:
        name = node.get("name")
        return name if isinstance(name, str) else ""
    return None


class ResponseRestorer:
    """Restore a complete response, applying the tool policy."""

    def __init__(self, pipeline: Pipeline, session_id: str = "default", *,
                 policy: Policy | None = None) -> None:
        self.pipeline = pipeline
        self.session_id = session_id
        self.policy = policy or pipeline.policy
        # tool name -> how many distinct real values were withheld from it
        self.denied: dict[str, int] = {}
        self._denied_seen: set[tuple[str, str]] = set()

    def text(self, value: str) -> str:
        return self.pipeline.restore(value, self.session_id)

    def tool_text(self, tool: str | None, value: str) -> str:
        """Restore ``value`` only if ``tool`` may see real values."""
        if self.policy.allows_tool_restore(tool):
            return self.text(value)
        self._count_denied(tool, value)
        return value

    def _count_denied(self, tool: str | None, value: str) -> None:
        if "[[" not in value:
            return
        label = tool or "(unnamed tool call)"
        for match in TOKEN_RE.finditer(value):
            token = match.group(0)
            # A stream repeats the same arguments in several events; count once.
            if (label, token) in self._denied_seen:
                continue
            if self.pipeline.vault.resolve(token, self.session_id) is not None:
                self._denied_seen.add((label, token))
                self.denied[label] = self.denied.get(label, 0) + 1

    def restore(self, value: Any, key: str | None = None, tool: str | None = None,
                *, in_tool: bool = False) -> Any:
        """Walk JSON.  ``in_tool`` marks everything below a tool call."""
        if isinstance(value, str):
            if key in _STRUCTURAL:
                return value
            if not in_tool:
                return self.text(value)
            if key in _TOOL_META:
                return value
            return self.tool_text(tool, value)
        if isinstance(value, list):
            return [self.restore(item, key, tool, in_tool=in_tool) for item in value]
        if isinstance(value, dict):
            name = tool_call_name(value)
            # An unnamed call nested in a named one (a `.done` event, a `function`
            # object) belongs to the call around it.
            if name is not None and (name or not in_tool):
                tool, in_tool = name, True
            return {k: self.restore(v, k, tool, in_tool=in_tool) for k, v in value.items()}
        return value


class StreamRestorer(ResponseRestorer):
    """Restore a response that arrives as server-sent events.

    A surrogate can be split across chunks, so text is released only up to the
    last point that cannot be the start of one.  The rest is held for its own
    position in the stream (a Chat choice, an Anthropic content block, a
    Responses output item) until more text arrives there or the position
    closes: see :meth:`restore_events` and :meth:`finish`.  Tool arguments are
    tracked per call: the tool's name arrives in an earlier event than its
    arguments.

    :meth:`restore_event`, the single-event API, holds and releases text and
    arguments the same way, but returns one event per call: when it adds a
    delta before a closing event, the closing event comes out on the next
    call, and :meth:`flush` returns what it still owes when the stream ends.
    """

    def __init__(self, pipeline: Pipeline, *, session_id: str = "default", max_carry: int = 64,
                 policy: Policy | None = None) -> None:
        super().__init__(pipeline, session_id, policy=policy)
        self.max_carry = max_carry
        self.carry = ""  # held text that was fed without a stream position
        self.restored = 0
        # Held text per stream position: a Chat choice, an Anthropic content
        # block, a Responses output item.  One carry for the whole stream moved
        # the end of one choice onto the start of the next.
        self._carry: dict[tuple, str] = {}
        self._shape: dict[tuple, dict[str, Any]] = {}  # Responses position -> how its deltas are addressed
        self._chunk: dict[str, Any] = {}  # id, created and model of the last Chat chunk
        self._tool_carry: dict[tuple, str] = {}
        self._tool_shape: dict[tuple, dict[str, Any]] = {}  # Responses call -> how its argument deltas are addressed
        self._tool_sent: dict[tuple, int] = {}  # Responses call -> characters of input its deltas carried
        self._tool_sent_item: dict[tuple, Any] = {}  # Responses call -> the item_id each of those deltas named, or None
        self._tool_item_ids: dict[tuple, Any] = {}  # Responses output position -> the id its added item gave
        self._tool_call_ids: dict[tuple, Any] = {}  # Responses call -> the call_id its item gave
        self._tool_named: dict[tuple, set[Any]] = {}  # Responses call -> every item_id its deltas explicitly named
        self._tool_names: dict[tuple, str] = {}
        self._denied_tail: dict[tuple, str] = {}
        # The last Responses sequence number the upstream sent.  Numbers pass
        # through untouched; a delta this restorer adds takes the number after
        # both this one and the last number it gave an added delta.
        self._seq_last: int | None = None
        self._seq_added: int | None = None
        # Events restore_event() has restored but not yet returned, in order.
        self._owed: list[Any] = []

    # -- text ----------------------------------------------------------- #
    def _split(self, buf: str) -> tuple[str, str]:
        """Split ``buf`` into a safe prefix and a possibly-partial token tail."""
        start = buf.rfind("[[")
        if start != -1 and "]]" not in buf[start:] and len(buf) - start <= self.max_carry:
            return buf[:start], buf[start:]
        # A lone "[" may open the next surrogate even when the fragment already
        # holds a complete one: "[[A_1]] and [" then "[B_2]]".
        if buf.endswith("["):
            return buf[:-1], "["
        return buf, ""

    def feed(self, text: str, slot: tuple | None = None) -> str:
        """Restore one fragment of streamed text.

        ``slot`` names the stream position the text belongs to; a tail that can
        still become a surrogate is held for that position alone.
        """
        if not text:
            return text
        held = self.carry if slot is None else self._carry.pop(slot, "")
        safe, carry = self._split(held + text)
        if slot is None:
            self.carry = carry
        elif carry:
            self._carry[slot] = carry
        restored = self.text(safe)
        if restored != safe:
            self.restored += 1
        return restored

    def flush(self) -> list[Any]:
        """The end of the stream for a caller of the single-event API.

        Returns, in order, what :meth:`restore_event` still owes: the events
        it restored but has not returned yet, then one delta for every
        position still holding a tail, as :meth:`finish` sends them.  Text
        given to :meth:`feed` without a position has no event to go in; it
        comes last, as a string.
        """
        events = self.finish()
        carry = self.carry + "".join(self._carry.values()) + "".join(self._tool_carry.values())
        self.carry = ""
        self._carry.clear()
        self._tool_carry.clear()
        if carry:
            events.append(self.text(carry))
        return events

    # -- tool arguments ------------------------------------------------- #
    def feed_tool(self, key: tuple, text: str) -> str:
        """Restore one fragment of a streamed argument string.

        Only a tail that can still become a surrogate is held back, and the
        event that closes the call releases it (:meth:`restore_events`).  JSON
        is full of ``[[`` (nested arrays); the looser rule used for text would
        hold back ordinary arguments.
        """
        buf = self._tool_carry.pop(key, "") + text
        match = _PARTIAL_TOKEN.search(buf, max(0, len(buf) - 96))
        if match:
            buf, self._tool_carry[key] = buf[: match.start()], buf[match.start() :]
        restored = self.text(buf)
        if restored != buf:
            self.restored += 1
        return restored

    def _fragment(self, key: tuple, tool: str | None, text: str) -> str:
        if self.policy.allows_tool_restore(tool):
            return self.feed_tool(key, text)
        # Passed through untouched; only watched so the withheld value is counted.
        buf = self._denied_tail.pop(key, "") + text
        match = _PARTIAL_TOKEN.search(buf, max(0, len(buf) - 96))
        if match:
            buf, self._denied_tail[key] = buf[: match.start()], buf[match.start() :]
        self._count_denied(tool, buf)
        return text

    def _function(self, key: tuple, function: dict[str, Any]) -> dict[str, Any]:
        """An OpenAI ``{"name": ..., "arguments": "<fragment>"}`` object."""
        name = function.get("name")
        if isinstance(name, str) and name:
            self._tool_names[key] = name
        arguments = function.get("arguments")
        if not isinstance(arguments, str):
            return function
        return {**function, "arguments": self._fragment(key, self._tool_names.get(key, ""), arguments)}

    # -- events --------------------------------------------------------- #
    def restore_events(self, event: Any) -> list[Any]:
        """Restore one event; return it preceded by whatever it closes.

        Anthropic blocks end with an event of their own.  Text or arguments a
        block still holds go out as one more delta just before that event, so
        clients take them as part of the block, and nothing arrives after
        ``message_stop``.  A Chat choice ends inside a chunk
        (``finish_reason``); that chunk carries the rest itself.

        Responses positions end with a part's ``.done``, an item's ``.done``
        or a terminal event (``response.completed``, ``.incomplete``,
        ``.failed``).  Text a position still holds goes out as one more delta
        at that position just before the event that closes it, even when that
        event repeats the whole text: the OpenAI SDK's incremental snapshot,
        and any client that joins deltas, read only the deltas.  An argument
        tail is left to a closing event that repeats it: the call's own
        ``arguments``, ``input`` or ``code`` there (for a terminal event, in
        its ``response.output``), under the call's item id and holding the
        tail where the deltas left it (:meth:`_carries`); before one that
        does not, it gets its delta too.  Upstream numbers pass through
        untouched; the first delta added after an upstream event takes that
        event's number + 1, which the closing event after it also has, and
        each further added delta the next number (see :meth:`finish`).

        Events :meth:`restore_event` still owes come first.
        """
        out = [*self._owed, *self._with_closing(event)]
        self._owed.clear()
        return out

    def finish(self) -> list[Any]:
        """Events for anything still held when the stream ends without closing it.

        Events :meth:`restore_event` still owes come first.  A Responses tail
        is still held here only if the stream died before any event closed
        its position; it gets one delta at that position.

        Numbering: the deltas this restorer adds to a numbered Responses
        stream, here or before a closing event (:meth:`restore_events`),
        share one counter: each takes the number after both ``last``, the
        last number the upstream sent, and the last number an added delta
        took.  The deltas added at one point take ``last + 1``, ``last + 2``
        ..., so no two added deltas share a number.  Upstream numbers are
        never changed, so these collide: the upstream gives ``last + 1`` to
        its own next event, which is the closing event the deltas go out
        before (or, when a dead stream is resumed, the continuation), and
        ``last + 2`` ... to the events after that.  A resume after an
        upstream event's number continues right after that event.  A client
        whose last event was an added delta numbered ``n`` resumes with
        ``starting_after=n`` and so skips the upstream events numbered
        ``last + 1`` to ``n``: that closing ``.done`` or terminal event and
        whatever follows it up to ``n``, or the continuation.
        """
        events = [*self._owed, *self._close_blocks(None), *self._close_outputs()]
        self._owed.clear()
        choices = []
        held = (*self._carry, *self._tool_carry)
        for index in dict.fromkeys(key[1] for key in held if key[0] == "chat"):
            choice: dict[str, Any] = {"index": index, "delta": {}}
            self._close_choice(index, choice)
            choices.append(choice)
        if choices:
            events.append({**self._chunk, "object": "chat.completion.chunk", "choices": choices})
        return events

    def restore_event(self, event: Any) -> Any:
        """Restore one decoded SSE ``data:`` payload: the single-event API.

        Text and arguments are held and released exactly as
        :meth:`restore_events` does it, so a surrogate split across two
        deltas is restored and a tail goes out before the event that closes
        its position.  Each call still returns exactly one event.  When an
        event closes a position that holds a tail (an Anthropic
        ``content_block_stop`` or ``message_stop``, a Responses ``.done`` or
        terminal event), the call returns the tail's delta instead and keeps
        the closing event, which the next call returns ahead of its own
        event.  From then on every event comes out one call late (one more
        call for each further delta added); order is kept and nothing is
        dropped.  When the stream ends, call :meth:`flush` for what is still
        owed, the last event included.
        """
        self._owed.extend(self._with_closing(event))
        return self._owed.pop(0)

    def _with_closing(self, event: Any) -> list[Any]:
        """``event`` restored, preceded by the deltas for the tails it closes."""
        before = self._closing(event) if isinstance(event, dict) else []
        return [*before, self._restore_one(event)]

    def _restore_one(self, event: Any) -> Any:
        """Restore ``event`` itself."""
        if not isinstance(event, dict):
            return self._incremental(event)
        number = event.get("sequence_number")
        if isinstance(number, int) and not isinstance(number, bool):
            self._seq_last = number
        raw_kind = event.get("type")
        kind: str = raw_kind if isinstance(raw_kind, str) else ""

        # Anthropic Messages
        if kind == "content_block_start":
            block = event.get("content_block")
            name = tool_call_name(block) if isinstance(block, dict) else None
            if name is not None:
                self._tool_names[("block", _ident(event.get("index")))] = name
            return self.restore(event)
        if kind == "content_block_delta":
            delta = event.get("delta")
            key = ("block", _ident(event.get("index")))
            if isinstance(delta, dict) and isinstance(delta.get("partial_json"), str):
                fragment = self._fragment(key, self._tool_names.get(key, ""), delta["partial_json"])
                return {**event, "delta": {**delta, "partial_json": fragment}}
            return self._incremental(event, slot=key)

        # OpenAI Responses
        if kind.startswith("response."):
            if kind in _RESPONSES_TERMINAL or kind.endswith(".done"):
                self._drop_carried(event)
            position = _ident(event.get("output_index"))
            item = event.get("item")
            if isinstance(item, dict) and (name := tool_call_name(item)) is not None:
                self._tool_names[("output", position)] = name
                if kind == "response.output_item.added":
                    key = ("output", position)
                    self._tool_item_ids[key] = item.get("id")
                    self._tool_call_ids[key] = item.get("call_id")
                added_id = _ident(item.get("id"))
                if added_id:
                    self._tool_names[("item", added_id)] = name
                if kind == "response.output_item.added" and added_id:
                    # Another call starts here.  Its input is counted from 0 only if
                    # every delta counted so far named one other item: a delta naming
                    # none, or this one, may be this call's.  Counting it too can cost
                    # a duplicate delta; missing one of this call's can lose bytes.
                    at = ("output", position)
                    if self._tool_sent_item.get(at) not in (None, added_id):
                        self._tool_sent[at], self._tool_sent_item[at] = 0, None
                    # Ids named for an earlier call at this position are not this call's.
                    self._tool_named[at] = self._tool_named.get(at, set()) & {added_id}
            if _RESPONSES_TOOL_EVENT.match(kind):
                item_id = event.get("item_id")
                if not isinstance(item_id, str) or not item_id:
                    item_id = None
                key = ("output", position)
                tool = self._tool_names.get(key) or self._tool_names.get(("item", item_id), "")
                if kind.endswith(".delta"):
                    if isinstance(event.get("delta"), str):
                        # item_id and the indices go in raw, as values, on purpose: a delta this
                        # restorer adds later is addressed exactly like the upstream's own.  Only
                        # what is used as a key or compared is normalised.
                        self._tool_shape[key] = {k: event[k] for k in _RESPONSES_POSITION if k in event}
                        # Counted per call, whatever the delta's shape (see output_item.added above).
                        named, sent = item_id, self._tool_sent.get(key, 0)
                        if item_id is not None:
                            self._tool_named.setdefault(key, set()).add(item_id)  # kept even if the count below gives up
                        if sent and self._tool_sent_item.get(key) != named:
                            named = None  # the deltas counted do not all name one item
                        self._tool_sent[key], self._tool_sent_item[key] = sent + len(event["delta"]), named
                        return {**event, "delta": self._fragment(key, tool, event["delta"])}
                    return event
                return self.restore(event, tool=tool, in_tool=True)
            if kind.endswith(".delta"):
                slot = ("output", position, *_part(event))
                self._shape[slot] = {k: event[k] for k in _RESPONSES_POSITION if k in event}
                if "logprobs" in event:
                    self._shape[slot]["logprobs"] = []
                return self._incremental(event, slot=slot)
            # `.added`, `.done`, `.completed` carry whole strings, not fragments.
            return self.restore(event)

        if isinstance(event.get("choices"), list):
            self._chunk = {k: event[k] for k in ("id", "created", "model") if k in event}
        return self._incremental(event)

    def _incremental(self, obj: Any, key: str | None = None, choice: Any = 0,
                     slot: tuple | None = None) -> Any:
        """Chat Completions chunks, Anthropic text deltas and anything unrecognised.

        ``slot`` is the stream position text found here belongs to.
        """
        if isinstance(obj, dict):
            out: dict[str, Any] = {}
            for k, value in obj.items():
                if k == "tool_calls" and isinstance(value, list):
                    out[k] = [
                        {**call, "function": self._function(
                            ("chat", choice, _ident(call.get("index", pos))), call["function"])}
                        if isinstance(call, dict) and isinstance(call.get("function"), dict)
                        else call
                        for pos, call in enumerate(value)
                    ]
                elif k == "function_call" and isinstance(value, dict):
                    out[k] = self._function(("chat", choice, "function_call"), value)
                elif k in ("arguments", "partial_json") and isinstance(value, str):
                    out[k] = self._fragment(("unknown", choice, k), "", value)
                elif k in ("content", "text", "delta") and isinstance(value, str):
                    # Held text needs a position to be released into later, so
                    # text whose position the stream does not state is not held.
                    out[k] = self.feed(value, slot) if slot is not None else self.text(value)
                elif k == "choices" and isinstance(value, list):
                    out[k] = [self._choice(item, pos) for pos, item in enumerate(value)]
                elif isinstance(value, (dict, list)):
                    out[k] = self._incremental(value, k, choice, slot)
                else:
                    out[k] = value
            return out
        if isinstance(obj, list):
            return [self._incremental(item, key, choice, slot) for item in obj]
        return obj

    def _choice(self, item: Any, pos: int) -> Any:
        """One Chat Completions choice; its text is held for it alone until it finishes."""
        index = _ident(item.get("index", pos)) if isinstance(item, dict) else pos
        out = self._incremental(item, "choices", index, ("chat", index))
        if isinstance(out, dict) and out.get("finish_reason"):
            self._close_choice(index, out)
        return out

    # -- closing positions ---------------------------------------------- #
    def _closing(self, event: dict[str, Any]) -> list[dict[str, Any]]:
        """Deltas for the tails ``event`` closes, to send before it.

        Anthropic: what the block a ``content_block_stop`` ends still holds,
        and at ``message_stop`` what any block holds.  Responses: what the
        positions a ``.done`` or terminal event ends still hold
        (:meth:`_close_outputs`).
        """
        kind = event.get("type")
        if kind == "content_block_stop":
            return self._close_blocks(event)
        if kind == "message_stop":
            return self._close_blocks(None)
        if isinstance(kind, str) and kind.startswith("response.") and (
                kind in _RESPONSES_TERMINAL or kind.endswith(".done")):
            return self._close_outputs(event)
        return []

    def _close_blocks(self, stop: dict[str, Any] | None) -> list[dict[str, Any]]:
        """Anthropic: what the block ``stop`` ends still holds (every block for ``None``)."""
        events = []
        stopped = _ident(stop.get("index")) if stop is not None else None
        for key in dict.fromkeys((*self._carry, *self._tool_carry)):
            if key[0] != "block" or (stop is not None and key[1] != stopped):
                continue
            if key in self._carry:
                events.append({"type": "content_block_delta", "index": key[1],
                               "delta": {"type": "text_delta", "text": self._carry.pop(key)}})
            if key in self._tool_carry:
                events.append({"type": "content_block_delta", "index": key[1],
                               "delta": {"type": "input_json_delta", "partial_json": self._tool_carry.pop(key)}})
        return events

    def _carries(self, done: dict[str, Any], key: tuple) -> bool:
        """Whether the closing event ``done`` repeats the tail held for the call at ``key``.

        A ``.done`` can hold a call's input in its own ``arguments``,
        ``input`` or ``code`` (naming the item by ``item_id``) or in its
        ``item``'s (by ``id``); a terminal event only in the item its
        ``response.output`` holds at the call's output index.  That input
        carries the tail only if its item id is the one ``output_item.added``
        gave and every item id the call's deltas named.  An item snapshot
        also needs the added item's ``call_id`` (both may be absent); a
        ``.done`` event has no ``call_id`` field, so one that omits it is
        not contradicting anything, while one that has it must match.
        An unknown or mismatched identity never suppresses a tail.  An empty
        or cut-off input (a failed response), or another call's, carries nothing.
        """
        if done.get("type") in _RESPONSES_TERMINAL:
            response = done.get("response")
            output = response.get("output") if isinstance(response, dict) else None
            index = key[1]
            if not (isinstance(output, list) and isinstance(index, int) and 0 <= index < len(output)):
                return False
            nodes = [(output[index], "id")]
        else:
            nodes = [(done, "item_id"), (done.get("item"), "id")]
        item_id = self._tool_item_ids.get(key)
        call_id = self._tool_call_ids.get(key)
        if not isinstance(item_id, str) or not item_id:
            return False
        if self._tool_named.get(key, set()) - {item_id}:
            return False  # a delta named another item: this carrier is not the call the deltas belong to
        tail = self._tool_carry[key]
        start = self._tool_sent.get(key, 0) - len(tail)  # where the tail starts in the call's input
        return start >= 0 and any(
            isinstance(node, dict)
            and isinstance(node.get(id_field), str) and node[id_field] == item_id
            and (node.get("call_id") in (None, call_id) if id_field == "item_id"  # a .done event has no call_id
                 else node.get("call_id") == call_id)
            and any(isinstance(node.get(field), str) and node[field].startswith(tail, start)
                    for field in _CALL_INPUT)
            for node, id_field in nodes
        )

    def _drop_carried(self, done: dict[str, Any]) -> None:
        """Responses: forget the argument tails the closing event ``done`` repeats.

        The client gets those bytes in ``done`` (:meth:`_carries`); a delta
        would send them twice.  Text tails are never left to a closing event:
        they go out as deltas before it (:meth:`_close_outputs`).
        """
        for key in [k for k in self._tool_carry if _closes(done, k) and self._carries(done, k)]:
            del self._tool_carry[key]
            self._tool_shape.pop(key, None)

    def _close_outputs(self, done: dict[str, Any] | None = None) -> list[dict[str, Any]]:
        """Responses: one delta per position ``done`` ends that still holds a tail.

        ``None`` ends every position: the end of a dead stream.  A text tail
        always gets its delta; an argument tail only if ``done`` does not
        repeat it (:meth:`_carries`).  Each delta is addressed
        like that position's own deltas, so it keeps its real
        ``output_index``, part index and ``item_id``; an argument tail keeps
        its call's delta family (``response.custom_tool_call_input.delta``
        ...).  Each takes the next number of the added deltas' counter; see
        :meth:`finish`.
        """
        def due(key: tuple) -> bool:
            return key[0] == "output" and (done is None or _closes(done, key))

        calls = [k for k in self._tool_carry if due(k) and (done is None or not self._carries(done, k))]
        held = [(self._tool_shape.pop(key, {}), self._tool_carry.pop(key)) for key in calls]
        held += [(self._shape.pop(key, {}), self._carry.pop(key)) for key in [k for k in self._carry if due(k)]]
        events = []
        for shape, tail in held:
            event = {**shape, "delta": tail}
            if self._seq_last is not None:
                after = self._seq_last if self._seq_added is None else max(self._seq_last, self._seq_added)
                self._seq_added = event["sequence_number"] = after + 1
            events.append(event)
        return events

    def _close_choice(self, index: Any, choice: dict[str, Any]) -> None:
        """Chat: put what choice ``index`` still holds into the chunk that finishes it."""
        text = self._carry.pop(("chat", index), "")
        calls = {key[2]: self._tool_carry.pop(key) for key in list(self._tool_carry) if key[:2] == ("chat", index)}
        if text and isinstance(choice.get("text"), str):  # legacy Completions
            choice["text"] += text
            text = ""
        if not text and not calls:
            return
        delta = dict(choice["delta"]) if isinstance(choice.get("delta"), dict) else {}
        if text:
            delta["content"] = (delta.get("content") or "") + text
        for call, tail in calls.items():
            if call == "function_call":
                delta["function_call"] = _with_arguments(delta.get("function_call"), tail)
                continue
            entries = [dict(c) if isinstance(c, dict) else c for c in delta.get("tool_calls") or []]
            entry = next((c for c in entries if isinstance(c, dict) and c.get("index") == call), None)
            if entry is None:
                entry = {"index": call}
                entries.append(entry)
            entry["function"] = _with_arguments(entry.get("function"), tail)
            delta["tool_calls"] = entries
        choice["delta"] = delta


def _with_arguments(function: Any, tail: str) -> dict[str, Any]:
    """An OpenAI ``{"name", "arguments"}`` object with ``tail`` appended to its arguments."""
    function = dict(function) if isinstance(function, dict) else {}
    arguments = function.get("arguments")
    function["arguments"] = (arguments if isinstance(arguments, str) else "") + tail
    return function
