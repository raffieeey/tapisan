"""Pipeline: analyze -> redact -> verify -> restore.

This is the object every integration uses.  It is deliberately synchronous and
cheap enough to sit in front of every model call.

Session handling is explicit: ``redact``/``redact_obj``/``restore`` take a
``session_id`` argument instead of mutating shared state, so two concurrent
requests cannot borrow each other's mappings.
"""

from __future__ import annotations

import functools
import json
import re
import types
from collections.abc import Sequence
from dataclasses import replace
from typing import Any

from . import validators
from .analyzer import AnalyzerEngine
from .anonymizer import AnonymizerEngine, Vault, default_vault
from .policy import Policy
from .scan_cache import DEFAULT_MAX_BYTES, FingerprintError, ScanCache, _Fingerprinter
from .types import Redaction, RedactionStats, Span, merge_spans

# Keys whose values are protocol structure, not user content.  Redacting them
# would break requests (`"role": "assistant"` -> `"role": "[[PERSON_x]]"`).
# `name` and `id` are deliberately NOT here: a tool input may legitimately carry
# a person's name or an NRIC under either key.  They are skipped only inside a
# tool-schema definition, where they are metadata.
_PROTOCOL_KEYS = {
    "role",
    "type",
    "model",
    "object",
    "finish_reason",
    "tool_call_id",
    # Anthropic and Responses API names for the same pairing id.
    "tool_use_id",
    "call_id",
    # Responses API: the stored response a request continues from.
    "previous_response_id",
    "function",
    "encoding_format",
    "service_tier",
    "system_fingerprint",
    "index",
    "logprobs",
    "stop_reason",
    "stop_sequence",
    "cache_control",
}
# Top-level request keys that hold tool and output schema definitions.  Only
# there are schema keywords metadata; the same names inside a message or a
# tool's input are data.
_SCHEMA_ROOTS = {"tools", "functions", "tool_choice", "response_format"}
# Schema keys whose values are structural. "description" is deliberately not
# here: tool descriptions are free text and can carry example identifiers.
_SCHEMA_SKIP = {"name", "title", "$schema", "strict", "required", "enum", "format"}
# Blocks whose ``input`` is the arguments a tool was called with.
_TOOL_USE_TYPES = {"tool_use", "server_tool_use", "mcp_tool_use"}
# Records of a tool call.  Their ``id`` was minted by the provider to pair the
# call with its result, and providers check its shape: Anthropic rejects a tool
# id outside [a-zA-Z0-9_-], so a placeholder there fails the whole request.
# An ``id`` anywhere else is still scanned.
_TOOL_CALL_TYPES = _TOOL_USE_TYPES | {"function", "function_call", "custom_tool_call"}
# Responses API items replayed in a request whose ``id`` the provider minted
# and looks up: reasoning and output message items (``rs_…``, ``msg_…``), and a
# reference to an earlier item.
_PROVIDER_ID_TYPES = _TOOL_CALL_TYPES | {"reasoning", "message", "item_reference"}
# Containers whose entries are tool-call records even without a type: OpenAI
# ``tool_calls`` items, and Gemini parts.
_TOOL_CALL_KEYS = {"tool_calls", "functionCall", "functionResponse"}
# Opaque values a provider minted inside a typed block and verifies when the
# block is sent back: Anthropic's thinking signature and redacted thinking, and
# Responses API encrypted reasoning.  Rewriting one fails the request.
_PROVIDER_TOKENS = {
    "thinking": {"signature"},
    "redacted_thinking": {"data"},
    "reasoning": {"encrypted_content"},
}

_MAX_SCAN_CHARS = 200_000
_SCAN_OVERLAP = 4_000
# A base64 media payload is not scanned.  The match stops at the first
# character outside the base64 alphabet, so text after the payload is scanned.
_DATA_URL = re.compile(
    r"data:(?:(?:image|audio|video)/[A-Za-z0-9.+-]+|application/pdf);base64,[A-Za-z0-9+/]*={0,2}"
)
# Strings shorter than this are scanned directly: hashing them costs about as
# much as scanning them.  A lone ``redact`` call also pays for a rule-set
# fingerprint (around 10 ms), so it uses the cache only for long inputs.
_CACHE_MIN_CHARS = 256
_DIRECT_CACHE_MIN_CHARS = 32_768
_UNSET: Any = object()


def _reject_duplicates(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    out = dict(pairs)
    if len(out) != len(pairs):
        # A parsed view keeps one value per key, but the original text, which
        # is what gets forwarded, still carries the others.
        raise ValueError("JSON object has a duplicate key")
    return out


def load_json_exact(raw: str | bytes) -> Any:
    """``json.loads``, refusing documents whose parsed form drops part of the text."""
    return json.loads(raw, object_pairs_hook=_reject_duplicates)


class UnsafeDocument(ValueError):
    """A document carries personal data that cannot be rewritten safely."""


_DUPLICATE_KEY_UNSAFE = (
    "personal data inside a duplicate-key document could not be redacted"
    " safely; remove the duplicate key or the personal data"
)


class _Pairs:
    """A JSON object decoded with every pair kept, duplicate keys included.

    ``dict`` keeps one value per key, so a document with a duplicate key cannot
    be walked and rewritten through it without dropping text. This keeps the
    pairs in order, and ``_dump_pairs`` writes them back the same way.
    """

    __slots__ = ("items",)

    def __init__(self, items: list[tuple[str, Any]]) -> None:
        self.items = items


def _load_pairs(text: str) -> Any:
    return json.loads(text, object_pairs_hook=_Pairs)


def _dump_pairs(value: Any) -> str:
    """``json.dumps(..., ensure_ascii=False)`` for a value that holds ``_Pairs``."""
    if isinstance(value, _Pairs):
        return "{" + ", ".join(
            f"{json.dumps(k, ensure_ascii=False)}: {_dump_pairs(v)}" for k, v in value.items
        ) + "}"
    if isinstance(value, list):
        return "[" + ", ".join(_dump_pairs(item) for item in value) + "]"
    return json.dumps(value, ensure_ascii=False)


_PLACEHOLDER = re.compile(r"\[\[[A-Z0-9_]+\]\]")


def _outside_placeholders(text: str, spans: Sequence[Span]) -> list[Span]:
    """The spans that do not touch a placeholder TAPISAN wrote itself."""
    tokens = [m.span() for m in _PLACEHOLDER.finditer(text)]
    return [s for s in spans if not any(s.start < end and start < s.end for start, end in tokens)]


def decoded_pairs_view(text: str) -> str | None:
    """Canonical form of *text* as any JSON parser sees it, duplicate pairs kept.

    Parsing resolves escapes, so an identifier written with unicode escape
    sequences is absent from the raw bytes yet plainly present here.  ``None``
    means no parser would decode *text* as JSON.
    """
    try:
        return json.dumps(json.loads(text, object_pairs_hook=list), ensure_ascii=False)
    except ValueError:
        return None


def _is_tool_data(parent: dict[str, Any], key: Any, value: Any) -> bool:
    """Is ``parent[key]`` the arguments of a tool call, given as structure?

    Arguments are data even when their keys are called ``type`` or ``parameters``.
    """
    if key == "input":
        return parent.get("type") in _TOOL_USE_TYPES
    return key == "arguments" and isinstance(value, (dict, list))


def _is_provider_id(parent: dict[str, Any], parent_key: Any, key: Any) -> bool:
    """Is ``parent[key]`` an id or token the provider minted and checks?"""
    kind = parent.get("type")  # a JSON-schema union makes this a list
    if not isinstance(kind, str):
        kind = None
    if key == "id":
        return kind in _PROVIDER_ID_TYPES or parent_key in _TOOL_CALL_KEYS
    return key in _PROVIDER_TOKENS.get(kind, ())


def _scalar_key(key: Any) -> str:
    """The field name ``json.dumps`` would write for a non-string key."""
    if key is None or isinstance(key, (bool, int, float)):
        return json.dumps(key)
    raise TypeError(f"cannot inspect a {type(key).__name__} field name; send plain JSON")


_HEAP_TYPE = 1 << 9  # Py_TPFLAGS_HEAPTYPE: every class written in Python has it
_BUILTIN_CALLABLES = (types.BuiltinFunctionType, types.MethodWrapperType)


class _StateFingerprinter(_Fingerprinter):
    """The cache fingerprint, plus state that a name alone does not describe.

    ``functools.partial`` keeps its function and arguments outside ``__dict__``,
    and a bound builtin such as ``allowed.__contains__`` keeps its set in
    ``__self__``.  Both are walked.  Any other instance of a type written in C is
    refused, so the pipeline scans without the cache rather than trust a
    fingerprint that cannot see the object's state.
    """

    def _visit_object(self, value: Any) -> None:
        if isinstance(value, functools.partial):
            self._emit("partial")
            for part in (value.func, value.args, value.keywords, dict(vars(value))):
                self.visit(part)
            return
        super()._visit_object(value)
        if isinstance(value, _BUILTIN_CALLABLES):
            owner = getattr(value, "__self__", None)
            if owner is not None and not isinstance(owner, (types.ModuleType, type)):
                self._emit("bound")
                self.visit(owner)

    def _visit_instance(self, obj: Any) -> None:
        if not type(obj).__flags__ & _HEAP_TYPE:
            raise FingerprintError(f"cannot see the state of a {type(obj).__qualname__}")
        super()._visit_instance(obj)


def _rules_fingerprint(*roots: Any) -> bytes:
    walker = _StateFingerprinter()
    for root in roots:
        walker.visit(root)
    return walker.digest()


class Pipeline:
    def __init__(
        self,
        *,
        policy: Policy | None = None,
        analyzer: AnalyzerEngine | None = None,
        anonymizer: AnonymizerEngine | None = None,
        vault: Vault | None = None,
        session_id: str = "default",
        enabled: bool = True,
        scan_cache_bytes: int = DEFAULT_MAX_BYTES,
    ) -> None:
        self.policy = policy or Policy()
        self.analyzer = analyzer or AnalyzerEngine(
            self.policy.countries,
            score_threshold=self.policy.score_threshold,
            include_literals=self.policy.pdpa_sensitive,
        )
        self.anonymizer = anonymizer or AnonymizerEngine()
        self.vault = vault or default_vault()
        self.session_id = session_id
        self.enabled = enabled
        # Detection results for strings already scanned, keyed by content.  See
        # scan_cache.py for the guards.  ``scan_cache_bytes=0`` turns it off.
        self.scan_cache: ScanCache | None = ScanCache(scan_cache_bytes) if scan_cache_bytes else None

    # ------------------------------------------------------------------ #
    def analyze(self, text: str, *, entities: set[str] | None = None) -> list[Span]:
        """Analyze text of any size without truncation.

        Long inputs are scanned in overlapping windows; offsets are shifted back
        into the full string and overlapping duplicates are resolved by the
        normal merge rules.
        """
        budget = self.policy.max_scan_chars or _MAX_SCAN_CHARS
        if len(text) <= budget:
            return self.analyzer.analyze(
                text, entities=entities, score_threshold=self.policy.score_threshold
            )
        step = max(1, budget - _SCAN_OVERLAP)
        spans: list[Span] = []
        for start in range(0, len(text), step):
            chunk = text[start : start + budget]
            for span in self.analyzer.analyze(
                chunk, entities=entities, score_threshold=self.policy.score_threshold
            ):
                spans.append(
                    replace(
                        span,
                        start=span.start + start,
                        end=span.end + start,
                        text=text[start + span.start : start + span.end],
                    )
                )
            if start + budget >= len(text):
                break
        return merge_spans(spans)

    def _scan_scope(self) -> tuple[bytes, str] | None:
        """Rule-set fingerprint and detection config for one redaction call.

        Computed afresh for every call rather than once at construction: the
        analyzer is a public, mutable object, and a recognizer added or patched
        after construction must not be answered from the cache.  ``None`` means
        scan without the cache.
        """
        if self.scan_cache is None:
            return None
        try:
            rules = _rules_fingerprint(
                self.analyzer, type(self).analyze, self.__dict__.get("analyze"),
            )
        except FingerprintError:
            self.scan_cache.note_bypass()
            return None
        config = repr((
            tuple(self.analyzer.countries), self.analyzer.score_threshold,
            tuple(self.policy.countries), self.policy.score_threshold, self.policy.pdpa_sensitive,
            self.policy.max_scan_chars, _MAX_SCAN_CHARS, _SCAN_OVERLAP,
        ))
        return rules, config

    def _detect(self, text: str, scope: tuple[bytes, str] | None) -> list[Span]:
        """``self.analyze(text)``, answered from the cache when that is provably the same."""
        cache = self.scan_cache
        if scope is None or cache is None or len(text) < _CACHE_MIN_CHARS:
            return self.analyze(text)
        # NRIC and SSM validation compare dates with today, so the key does too.
        today = validators.date.today()
        cache.set_day(today.isoformat())
        # Keyed digest: an unkeyed hash of a single-value message would be a
        # lookup table for a low-entropy identifier such as an NRIC.
        key = cache.slice_key(scope[0], scope[1], today.isoformat(), text)
        spans = cache.get(key, text)
        if spans is not None:
            return spans
        spans = self.analyze(text)
        if validators.date.today() == today:
            cache.put(key, spans)
        return spans

    def redact(
        self, text: str, *, verify: bool | None = None, session_id: str | None = None,
        _context_prefix: str = "", _scope: Any = _UNSET,
    ) -> Redaction:
        if not self.enabled or not text:
            return Redaction(text=text, original=text, stats=RedactionStats(chars_in=len(text), chars_out=len(text)))
        session = session_id or self.session_id
        if _scope is _UNSET:
            long_input = len(_context_prefix) + len(text) >= _DIRECT_CACHE_MIN_CHARS
            _scope = self._scan_scope() if long_input else None
        if _context_prefix:
            offset = len(_context_prefix)
            spans = [
                replace(
                    span, start=max(0, span.start - offset), end=span.end - offset,
                    text=text[max(0, span.start - offset):span.end - offset],
                )
                for span in self._detect(_context_prefix + text, _scope) if span.end > offset
            ]
            # The prefix gives a field's first line its label, but it also
            # moves that line off the start of a line, where chat speakers
            # and signatures are anchored. Every prefixed value is scanned
            # on its own as well, so a one-line value keeps its own anchor.
            spans = merge_spans([*spans, *self._detect(text, _scope)])
        else:
            spans = self._detect(text, _scope)
        result = self.anonymizer.anonymize(
            text, spans, policy=self.policy, vault=self.vault, session_id=session
        )
        check = self.policy.verify_output if verify is None else verify
        if check and result.items:
            residual = [s for s in self._detect(result.text, _scope) if "[[" not in s.text]
            # Independent re-scan can only add evidence of a leak; the operator
            # accounting already knows about partial masks and `keep`.
            result.stats.residual_spans = max(result.stats.residual_spans, len(residual))
            result.stats.residual_chars = max(
                result.stats.residual_chars, sum(s.length for s in residual)
            )
        return result

    def _unredacted(self, text: str) -> list[Span]:
        """Spans in ``text`` that redaction under this policy would still rewrite.

        Placeholders TAPISAN wrote are skipped, and so are entities the policy
        lets through or keeps.
        """
        return [
            span for span in _outside_placeholders(text, self.analyze(text))
            if self.policy.allows(span.entity_type)
            and self.policy.operator_for(span.entity_type, span.sensitivity).type != "keep"
        ]

    def restore(self, text: str, session_id: str | None = None) -> str:
        return self.vault.restore(text, session_id or self.session_id)

    def restore_obj(self, obj: Any, session_id: str | None = None) -> Any:
        session = session_id or self.session_id
        return _walk(obj, lambda s: self.restore(s, session))

    # ------------------------------------------------------------------ #
    def redact_obj(self, obj: Any, session_id: str | None = None) -> tuple[Any, RedactionStats]:
        """Recursively redact every content-bearing string in a JSON-like object."""
        stats = RedactionStats()
        if not self.enabled:
            return obj, stats
        session = session_id or self.session_id
        # One fingerprint for the whole payload, computed only if a string long
        # enough to be cached turns up.
        scopes: list[tuple[bytes, str] | None] = []

        def scope_for(text: str) -> tuple[bytes, str] | None:
            if len(text) < _CACHE_MIN_CHARS:
                return None
            if not scopes:
                scopes.append(self._scan_scope())
            return scopes[0]

        def scan(value: str, key: str | None, embedded: bool) -> str:
            prefix = f"{key}: " if embedded and key is not None else ""
            result = self.redact(
                value, session_id=session, _context_prefix=prefix, _scope=scope_for(prefix + value),
            )
            stats.spans += result.stats.spans
            stats.chars_in += result.stats.chars_in
            stats.chars_out += result.stats.chars_out
            stats.chars_masked += result.stats.chars_masked
            stats.residual_spans += result.stats.residual_spans
            stats.residual_chars += result.stats.residual_chars
            for entity, count in result.stats.by_entity.items():
                stats.by_entity[entity] = stats.by_entity.get(entity, 0) + count
            for country, count in result.stats.by_country.items():
                stats.by_country[country] = stats.by_country.get(country, 0) + count
            return result.text

        def walk_pairs(value: str, key: Any, embedded: bool) -> str:
            """An embedded document with a duplicate key, walked like any other.

            Each value is scanned with its key as context, as in a normal
            embedded document, and the pairs are written back with the
            duplicates kept. A document with nothing to rewrite is forwarded
            as written. Either way, what leaves must be clean once a JSON
            parser reads it; if it is not, the document is refused.
            """
            try:
                pairs = _load_pairs(value)
            except ValueError:
                return scan(value, key, embedded)  # not JSON after all
            if not isinstance(pairs, (_Pairs, list)):
                return scan(value, key, embedded)
            try:
                safe = _dump_pairs(visit(pairs, None, embedded=True))
            except RecursionError:
                raise UnsafeDocument(_DUPLICATE_KEY_UNSAFE) from None
            if safe == _dump_pairs(pairs):
                safe = value
            decoded = decoded_pairs_view(safe)
            if decoded is None or self._unredacted(decoded):
                raise UnsafeDocument(_DUPLICATE_KEY_UNSAFE)
            return safe

        def visit(
            value: Any, key: Any, schema: bool = False, embedded: bool = False,
            *, decode_json: bool = True, top: bool = False,
        ) -> Any:
            if isinstance(value, str):
                if not embedded and ((schema and key in _SCHEMA_SKIP) or key in _PROTOCOL_KEYS):
                    return value
                media = _DATA_URL.match(value)
                if media:
                    end = media.end()
                    return value if end == len(value) else value[:end] + scan(value[end:], key, embedded)
                # Tool results can contain JSON encoded inside a text block.
                # Scan decoded leaves: escaped newlines are not prose word
                # boundaries, and replacing a span across JSON punctuation
                # would corrupt the tool result. Embedded keys are user data,
                # not provider metadata, even when named "model" or "tools".
                if decode_json and value.lstrip().startswith(("{", "[")):
                    try:
                        nested = load_json_exact(value)
                    except ValueError:
                        return walk_pairs(value, key, embedded)
                    else:
                        if isinstance(nested, (dict, list)):
                            return json.dumps(visit(nested, None, embedded=True), ensure_ascii=False)
                return scan(value, key, embedded)
            if isinstance(value, _Pairs):
                return _Pairs([
                    (visit(k, None, embedded=True, decode_json=False), visit(v, k, embedded=True))
                    for k, v in value.items
                ])
            if isinstance(value, (list, tuple)):
                return [visit(item, key, schema, embedded) for item in value]
            if isinstance(value, dict):
                if embedded:
                    return {
                        visit(k, None, embedded=True, decode_json=False): visit(v, k, embedded=True)
                        for k, v in value.items()
                    }
                out: dict[Any, Any] = {}
                for k, v in value.items():
                    name = k if isinstance(k, str) else _scalar_key(k)
                    if name not in _PROTOCOL_KEYS:
                        safe = self.redact(name, session_id=session, _scope=scope_for(name))
                        if safe.text != name:
                            # A field name is structure, not content. Refuse
                            # rather than silently rewrite the request shape.
                            raise ValueError("personal data used as a JSON field name")
                    if _is_tool_data(value, k, v):
                        out[k] = visit(v, k, embedded=True)
                    elif isinstance(v, str) and _is_provider_id(value, key, k):
                        out[k] = v
                    else:
                        out[k] = visit(v, k, schema or (top and k in _SCHEMA_ROOTS))
                return out
            if isinstance(value, (int, float)) and not isinstance(value, bool):
                # Serialized tool data may encode an identifier as a JSON
                # number. Keep ordinary numbers typed, but never expose a
                # detected identifier merely because its quotes were absent.
                text = str(value)
                protected = visit(text, key, embedded=True)
                return value if protected == text else protected
            if value is None or isinstance(value, bool):
                return value
            # Bytes, SDK objects and the like were never inspected.  Passing
            # them on would mark unchecked content as protected.
            raise TypeError(f"cannot inspect a {type(value).__name__} value; send plain JSON")

        return visit(obj, None, top=True), stats

    def redact_json(self, raw: str, session_id: str | None = None) -> tuple[str, RedactionStats]:
        """Redact a JSON document, preserving formatting where possible.

        Every pair is kept, duplicates included. The document is data, not
        protocol, so each value is scanned with its key as context, as an
        embedded document would be, and a string that itself holds JSON is
        walked the same way. A document whose output a JSON parser would
        still read personal data from is refused.
        """
        try:
            pairs = _load_pairs(raw)
        except ValueError:
            pairs = None
        if not isinstance(pairs, (_Pairs, list)):
            result = self.redact(raw, session_id=session_id)
            decoded = decoded_pairs_view(result.text)
            if decoded is not None and self._unredacted(decoded):
                raise UnsafeDocument(_DUPLICATE_KEY_UNSAFE) from None
            return result.text, result.stats
        stats = RedactionStats()

        def leaf(value: Any, key: Any) -> Any:
            if isinstance(value, str):
                # A tool result can hold JSON encoded inside a text block.
                if value.lstrip().startswith(("{", "[")):
                    try:
                        nested = load_json_exact(value)
                    except ValueError:
                        nested = None
                    if isinstance(nested, (dict, list)):
                        return json.dumps(leaf(nested, None), ensure_ascii=False)
                    try:
                        pairs = _load_pairs(value)
                    except ValueError:
                        pairs = None
                    if isinstance(pairs, (_Pairs, list)):
                        return _dump_pairs(leaf(pairs, key))
                prefix = f"{key}: " if key is not None else ""
                result = self.redact(value, session_id=session_id, _context_prefix=prefix)
                stats.spans += result.stats.spans
                stats.chars_in += result.stats.chars_in
                stats.chars_out += result.stats.chars_out
                stats.chars_masked += result.stats.chars_masked
                stats.residual_spans += result.stats.residual_spans
                stats.residual_chars += result.stats.residual_chars
                for entity, count in result.stats.by_entity.items():
                    stats.by_entity[entity] = stats.by_entity.get(entity, 0) + count
                for country, count in result.stats.by_country.items():
                    stats.by_country[country] = stats.by_country.get(country, 0) + count
                return result.text
            if isinstance(value, _Pairs):
                return _Pairs([(leaf(k, None), leaf(v, k)) for k, v in value.items])
            if isinstance(value, list):
                return [leaf(item, key) for item in value]
            if isinstance(value, dict):
                return {leaf(k, None): leaf(v, k) for k, v in value.items()}
            if isinstance(value, (int, float)) and not isinstance(value, bool):
                text = str(value)
                protected = leaf(text, key)
                return value if protected == text else protected
            return value

        safe = _dump_pairs(leaf(pairs, None))
        decoded = decoded_pairs_view(safe)
        if decoded is None or self._unredacted(decoded):
            raise UnsafeDocument(_DUPLICATE_KEY_UNSAFE) from None
        return safe, stats


def _walk(value: Any, fn, *, schema: bool = False, key: str | None = None) -> Any:
    if key in _SCHEMA_ROOTS:
        schema = True
    if isinstance(value, str):
        if schema and key in _SCHEMA_SKIP:
            return value
        if key in _PROTOCOL_KEYS:
            return value
        return fn(value)
    if isinstance(value, list):
        return [_walk(item, fn, schema=schema, key=key) for item in value]
    if isinstance(value, dict):
        return {k: _walk(v, fn, schema=schema, key=k) for k, v in value.items()}
    return value


WITHHELD = "[withheld by TAPISAN: this content could not be checked]"


def withhold(obj: Any) -> Any:
    """Return a content-free copy of a payload.

    Same shape, same protocol fields, but every string that redaction would have
    inspected is replaced by a fixed notice.  It runs no detector, so it still
    works when the detector is what failed.  Anything that is not plain JSON is
    dropped rather than passed through.
    """

    def blank(value: Any, key: str | None, schema: bool, data: bool = False, top: bool = False) -> Any:
        if isinstance(value, str):
            if not data and ((schema and key in _SCHEMA_SKIP) or key in _PROTOCOL_KEYS):
                return value
            return WITHHELD
        if isinstance(value, (list, tuple)):
            return [blank(item, key, schema, data) for item in value]
        if isinstance(value, dict):
            return {
                str(k): blank(
                    v, str(k), schema or (top and k in _SCHEMA_ROOTS), data or _is_tool_data(value, k, v),
                )
                for k, v in value.items()
            }
        if value is None or isinstance(value, bool):
            return value
        if isinstance(value, (int, float)):
            # A tool's numeric argument can be an identifier.
            return WITHHELD if data else value
        return None

    return blank(obj, None, False, top=True)


def redact_text(text: str, countries: Sequence[str] | str = ("MY",), **kwargs: Any) -> Redaction:
    """Convenience one-shot API."""
    return Pipeline(policy=Policy(countries=countries), **kwargs).redact(text)
