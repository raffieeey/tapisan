"""Content-addressed cache of detection results.

Every Hermes turn re-sends the whole conversation, and detection is almost all
of the cost of a redaction.  This cache lets :class:`tapisan.pipeline.Pipeline`
skip the detector for a string it has already scanned, under four guards:

* The key is BLAKE2b-256 over the exact detector input (including any context
  prefix the pipeline prepends), the rule-set fingerprint, the detection
  configuration and today's date (NRIC and SSM validation compare against
  ``date.today()``).  Positions, message IDs and lengths play no part.
* The rule-set fingerprint is computed from the live analyzer object graph:
  every recognizer's attributes, compiled patterns, literal dictionaries and the
  bytecode of the functions they call.  Changing any of these changes the key.
* On a hit, every stored span's slice must match a keyed digest recorded for it,
  and the entry must match the integrity tag written when it was stored.  The
  matched value itself is never stored: it is rebuilt from the request text.  Any
  failure discards the entry and the text is scanned again.
* The cache lives in memory only, is bounded by a byte budget with LRU eviction,
  and stores the key digest and the detected spans, never the scanned text.

When a fingerprint cannot be computed, the caller scans without the cache.
"""

from __future__ import annotations

import hashlib
import hmac
import re
import secrets
import sys
import threading
import types
from collections import OrderedDict
from collections.abc import Sequence
from typing import Any

from .types import Span

DEFAULT_MAX_BYTES = 64 * 1024 * 1024

# Fixed per-entry and per-span overheads used for the byte budget.  They are
# estimates of CPython object sizes, chosen on the high side.
_ENTRY_OVERHEAD = 256
_SPAN_OVERHEAD = 512

_STDLIB = frozenset(sys.stdlib_module_names) | {"builtins"}
_FINGERPRINT_NODE_LIMIT = 500_000
_SKIP_CLASS_ATTRS = frozenset(
    {"__dict__", "__weakref__", "__doc__", "__module__", "__abstractmethods__", "_abc_impl",
     "__annotations__", "__annotate__", "__annotate_func__", "__annotations_cache__",
     "__static_attributes__", "__firstlineno__", "__orig_bases__", "__parameters__"}
)


class FingerprintError(RuntimeError):
    """The rule set contains something the fingerprint cannot describe."""


# --------------------------------------------------------------------------- #
# Rule-set fingerprint
# --------------------------------------------------------------------------- #
def _stdlib(module: str | None) -> bool:
    return bool(module) and module.partition(".")[0] in _STDLIB


class _Fingerprinter:
    """Serialise an object graph deterministically into a BLAKE2b hash.

    Objects are visited in a fixed order.  A non-primitive object seen a second
    time is written as a reference to its first visit, which handles cycles and
    shared objects.  Standard-library functions, classes and modules are named,
    not walked: their behaviour is fixed for the life of the process.  Anything
    else that cannot be described raises :class:`FingerprintError`.
    """

    def __init__(self) -> None:
        self._hash = hashlib.blake2b(digest_size=32, person=b"tapisan-rules")
        self._seen: dict[int, int] = {}
        # Every memoised object stays referenced until the walk ends.  Without
        # this, a temporary freed mid-walk could hand its id to a different
        # object, which would then be written as a reference and never hashed.
        self._alive: list[Any] = []
        self._nodes = 0

    def digest(self) -> bytes:
        return self._hash.digest()

    def _emit(self, tag: str, payload: bytes | str = b"") -> None:
        data = payload.encode("utf-8", "surrogatepass") if isinstance(payload, str) else payload
        self._hash.update(tag.encode("ascii") + len(data).to_bytes(8, "big") + data)

    def _primitive_key(self, value: Any) -> tuple[str, str]:
        if value is None or isinstance(value, (bool, int, float, complex, str, bytes)):
            return (type(value).__name__, repr(value))
        if isinstance(value, tuple):
            return ("tuple", repr(tuple(self._primitive_key(item) for item in value)))
        if isinstance(value, frozenset):
            return ("frozenset", repr(sorted(self._primitive_key(item) for item in value)))
        raise FingerprintError(f"unordered container holds {type(value).__name__}")

    def visit(self, value: Any) -> None:
        self._nodes += 1
        if self._nodes > _FINGERPRINT_NODE_LIMIT:
            raise FingerprintError("rule set too large to fingerprint")
        if value is None or isinstance(value, (bool, int, float, complex, str, bytes)):
            self._emit("p", f"{type(value).__name__}:{value!r}")
            return
        ident = id(value)
        if ident in self._seen:
            self._emit("ref", str(self._seen[ident]))
            return
        self._seen[ident] = len(self._seen)
        self._alive.append(value)
        self._visit_object(value)

    def _visit_object(self, value: Any) -> None:
        if isinstance(value, (list, tuple)):
            self._emit("seq", f"{type(value).__name__}:{len(value)}")
            for item in value:
                self.visit(item)
        elif isinstance(value, (set, frozenset)):
            items = sorted(value, key=self._primitive_key)
            self._emit("set", str(len(items)))
            for item in items:
                self.visit(item)
        elif isinstance(value, (dict, types.MappingProxyType)):
            keys = sorted(value, key=self._primitive_key)
            self._emit("dict", str(len(keys)))
            for key in keys:
                self.visit(key)
                self.visit(value[key])
        elif isinstance(value, re.Pattern):
            self._emit("re", f"{value.flags}:{value.pattern!r}")
        elif isinstance(value, types.CodeType):
            self._visit_code(value)
        elif isinstance(value, types.FunctionType):
            self._visit_function(value)
        elif isinstance(value, types.MethodType):
            self._emit("method")
            self.visit(value.__func__)
            self.visit(value.__self__)
        elif isinstance(value, (staticmethod, classmethod)):
            self._emit(type(value).__name__)
            self.visit(value.__func__)
        elif isinstance(value, property):
            self._emit("property")
            for part in (value.fget, value.fset, value.fdel):
                self.visit(part)
        elif isinstance(value, types.ModuleType):
            # Attributes a function actually uses are walked from that function.
            self._emit("module", value.__name__)
        elif isinstance(value, type):
            self._visit_class(value)
        elif isinstance(value, (types.BuiltinFunctionType, types.WrapperDescriptorType,
                                types.MethodDescriptorType, types.MemberDescriptorType,
                                types.GetSetDescriptorType, types.ClassMethodDescriptorType,
                                types.MethodWrapperType)):
            owner = getattr(value, "__objclass__", None) or getattr(value, "__self__", None)
            owner_name = getattr(owner, "__qualname__", type(owner).__name__) if owner is not None else ""
            self._emit("builtin", f"{getattr(value, '__module__', '')}:{owner_name}:{value.__qualname__}")
        elif hasattr(value, "__dict__") or hasattr(type(value), "__slots__"):
            self._visit_instance(value)
        else:
            raise FingerprintError(f"cannot fingerprint {type(value).__qualname__}")

    def _visit_code(self, code: types.CodeType) -> None:
        self._emit("code", f"{code.co_qualname}:{code.co_flags}:{code.co_argcount}:"
                           f"{code.co_posonlyargcount}:{code.co_kwonlyargcount}")
        self._emit("bytecode", code.co_code)
        for names in (code.co_names, code.co_varnames, code.co_freevars, code.co_cellvars):
            self._emit("names", "\x1f".join(names))
        self._emit("consts", str(len(code.co_consts)))
        for const in code.co_consts:
            self.visit(const)

    def _visit_function(self, fn: types.FunctionType) -> None:
        self._emit("fn", f"{fn.__module__}:{fn.__qualname__}")
        if _stdlib(fn.__module__):
            return
        self.visit(fn.__code__)
        self.visit(fn.__defaults__)
        self.visit(fn.__kwdefaults__)
        cells = tuple(cell.cell_contents if _cell_full(cell) else _EMPTY_CELL for cell in fn.__closure__ or ())
        self.visit(cells)
        # Globals the function reads, including those of nested code objects
        # such as comprehensions and lambdas.  A module-valued global is walked
        # only for the attribute names this code mentions.
        names = sorted(_code_names(fn.__code__))
        scope = fn.__globals__
        for name in names:
            if name not in scope:
                continue
            target = scope[name]
            self._emit("global", name)
            self.visit(target)
            if isinstance(target, types.ModuleType) and not _stdlib(target.__name__):
                for attr in names:
                    if attr in vars(target):
                        self._emit("attr", f"{target.__name__}.{attr}")
                        self.visit(vars(target)[attr])

    def _visit_class(self, cls: type) -> None:
        self._emit("class", f"{cls.__module__}:{cls.__qualname__}")
        if _stdlib(cls.__module__):
            return
        self.visit(cls.__bases__)
        attrs = sorted(name for name in vars(cls) if name not in _SKIP_CLASS_ATTRS)
        for name in attrs:
            self._emit("cattr", name)
            self.visit(vars(cls)[name])

    def _visit_instance(self, obj: Any) -> None:
        self._emit("obj")
        self.visit(type(obj))
        state: dict[str, Any] = dict(getattr(obj, "__dict__", {}))
        for klass in type(obj).__mro__:
            for slot in getattr(klass, "__slots__", ()):
                if slot not in state and hasattr(obj, slot):
                    state[slot] = getattr(obj, slot)
        for name in sorted(state):
            self._emit("iattr", name)
            self.visit(state[name])


_EMPTY_CELL = "<empty cell>"


def _cell_full(cell: types.CellType) -> bool:
    try:
        cell.cell_contents  # raises for a cell that is not bound yet
    except ValueError:
        return False
    return True


def _code_names(code: types.CodeType) -> set[str]:
    names = set(code.co_names)
    for const in code.co_consts:
        if isinstance(const, types.CodeType):
            names |= _code_names(const)
    return names


def ruleset_fingerprint(*roots: Any) -> bytes:
    """Fingerprint the detection graph reachable from ``roots``.

    Pass the analyzer and any function that post-processes its output.  The
    result changes when a recognizer is added, removed or reconfigured, when a
    pattern or literal list changes, or when the code of anything they call
    changes, including a monkeypatched module function.
    """
    walker = _Fingerprinter()
    for root in roots:
        walker.visit(root)
    return walker.digest()


# --------------------------------------------------------------------------- #
# Cache
# --------------------------------------------------------------------------- #
def scan_key(*parts: str | bytes, key: bytes = b"") -> bytes:
    """BLAKE2b-256 over length-framed parts, so no two part lists collide by concatenation.

    ``key`` makes the digest a keyed one. It matters: a message that is a single
    value (a JSON field holding one NRIC) would otherwise be an unkeyed hash of
    that value, which is a lookup table for a low-entropy identifier.
    """
    h = hashlib.blake2b(digest_size=32, person=b"tapisan-scan", key=key)
    for part in parts:
        data = part.encode("utf-8", "surrogatepass") if isinstance(part, str) else part
        h.update(len(data).to_bytes(8, "big"))
        h.update(data)
    return h.digest()


def _span_record(span: Span) -> str:
    return repr((
        span.start, span.end, span.entity_type, span.text, span.score, span.recognizer,
        span.country, span.category, span.sensitivity, sorted(span.meta.items(), key=repr),
    ))


def _entry_size(spans: Sequence[Span]) -> int:
    return _ENTRY_OVERHEAD + sum(
        _SPAN_OVERHEAD + 4 * len(span.text) + 4 * len(repr(span.meta)) for span in spans
    )


class ScanCache:
    """Thread-safe, in-memory LRU of detection results, bounded by bytes.

    ``get`` returns spans only after checking them against the text being sent;
    the caller scans on ``None``.  Counters: ``hits``, ``misses``, ``evictions``,
    ``rejected`` (hits that failed verification and were rescanned) and
    ``bypassed`` (calls that scanned uncached because the rule set could not be
    fingerprinted).
    """

    def __init__(self, max_bytes: int = DEFAULT_MAX_BYTES) -> None:
        if max_bytes < 0:
            raise ValueError("max_bytes must not be negative")
        self.max_bytes = max_bytes
        self._entries: OrderedDict[bytes, tuple[tuple[Span, ...], bytes, int]] = OrderedDict()
        # Per-span slice digest, keyed per process, so a hit can be verified
        # without storing the value it matched.
        self._slice_tags: dict[tuple[bytes, int, int], bytes] = {}
        self._lock = threading.Lock()
        # Per-process key for the integrity tag.  It catches an entry whose spans
        # were changed or dropped after storage; it is not a defence against
        # code running in this process, which could read the key.
        self._tag_key = secrets.token_bytes(32)
        # Key for the content digest itself, and the day the entries belong to.
        self._digest_key = secrets.token_bytes(32)
        self._day: str | None = None
        self.bytes = 0
        self.hits = 0
        self.misses = 0
        self.evictions = 0
        self.rejected = 0
        self.bypassed = 0

    def slice_key(self, *parts: str | bytes) -> bytes:
        """Key a content digest with this cache's per-process key."""
        return scan_key(*parts, key=self._digest_key)

    def _slice_tag(self, key: bytes, start: int, end: int) -> bytes:
        return hmac.digest(self._tag_key, key + b"|" + str(start).encode() + b"|" + str(end).encode(), "blake2b")

    def set_day(self, day: str) -> None:
        """Drop everything when the day changes: yesterday's keys can never hit again."""
        if self._day != day:
            self.clear()
            self._day = day

    def _tag(self, key: bytes, spans: Sequence[Span]) -> bytes:
        body = "\x1e".join(_span_record(span) for span in spans).encode("utf-8", "surrogatepass")
        return hmac.digest(self._tag_key, key + body, "blake2b")

    def get(self, key: bytes, text: str) -> list[Span] | None:
        """Return verified copies of the spans stored for ``key``, or ``None``."""
        with self._lock:
            entry = self._entries.get(key)
            if entry is None:
                self.misses += 1
                return None
            spans, tag, _size = entry
            valid = hmac.compare_digest(tag, self._tag(key, spans)) and all(
                isinstance(span.start, int) and isinstance(span.end, int)
                and 0 <= span.start < span.end <= len(text)
                and hmac.compare_digest(
                    self._slice_tag(key, span.start, span.end),
                    self._slice_tags.get((key, span.start, span.end), b""),
                )
                for span in spans
            )
            if not valid:
                self._drop(key)
                self.rejected += 1
                self.misses += 1
                return None
            self._entries.move_to_end(key)
            self.hits += 1
        # The stored span has no text; rebuild it from the input being sent.
        return [_copy(span, text[span.start:span.end]) for span in spans]

    def put(self, key: bytes, spans: Sequence[Span]) -> None:
        # Store the span without the detected value. The value is rebuilt from the
        # input on a hit, so the cache never holds personal data.
        stored = tuple(_copy(span, "") for span in spans)
        size = _entry_size(stored)
        with self._lock:
            self._drop(key)
            if size > self.max_bytes:
                return
            self._entries[key] = (stored, self._tag(key, stored), size)
            for span in stored:
                self._slice_tags[(key, span.start, span.end)] = self._slice_tag(key, span.start, span.end)
            self.bytes += size
            while self.bytes > self.max_bytes:
                old_key, (old_spans, _, old) = self._entries.popitem(last=False)
                self.bytes -= old
                self.evictions += 1
                # Release the per-span tags too, or they grow without bound:
                # this was a real unbounded-memory bug.
                for span in old_spans:
                    self._slice_tags.pop((old_key, span.start, span.end), None)

    def _drop(self, key: bytes) -> None:
        entry = self._entries.pop(key, None)
        if entry is not None:
            self.bytes -= entry[2]
            for span in entry[0]:
                self._slice_tags.pop((key, span.start, span.end), None)

    def note_bypass(self) -> None:
        with self._lock:
            self.bypassed += 1

    def clear(self) -> None:
        with self._lock:
            self._entries.clear()
            self._slice_tags.clear()
            self.bytes = 0

    def __len__(self) -> int:
        return len(self._entries)

    def stats(self) -> dict[str, int]:
        with self._lock:
            return {
                "entries": len(self._entries),
                "bytes": self.bytes,
                "max_bytes": self.max_bytes,
                "hits": self.hits,
                "misses": self.misses,
                "evictions": self.evictions,
                "rejected": self.rejected,
                "bypassed": self.bypassed,
                "slice_tags": len(self._slice_tags),
            }


_SAFE_META = ("field_role", "ocr_substitutions", "reason")


def _safe_meta(meta: dict) -> dict:
    """Only the metadata that carries no matched value.

    Recognisers record the matched text under ``raw``; anything not on this list
    is dropped, because the cache must hold no personal data.
    """
    return {name: meta[name] for name in _SAFE_META if name in meta}


def _copy(span: Span, text: str) -> Span:
    # Span is frozen but its meta dict is not; never share one with a caller.
    return Span(
        start=span.start, end=span.end, entity_type=span.entity_type, text=text,
        score=span.score, recognizer=span.recognizer, country=span.country,
        category=span.category, sensitivity=span.sensitivity, meta=_safe_meta(span.meta),
    )
