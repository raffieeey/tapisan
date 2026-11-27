"""OpenAI- and Anthropic-compatible local proxy with PII redaction.

Point an agent at this instead of the provider and every outbound payload is
scanned, rewritten and accounted for.  Responses are rehydrated locally, so the
agent (and you) still see real names and numbers.

Design constraints:

* Streaming must stay streaming.  We forward SSE line by line and only buffer a
  short tail when a surrogate might be split across chunks.
* We never log prompts, responses or credentials.
* Unknown routes are forwarded untouched rather than guessed at.
"""

from __future__ import annotations

import hashlib
import ipaddress
import json
import threading
import time
from dataclasses import dataclass, field
from http.client import HTTPConnection, HTTPSConnection
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import unquote, unquote_plus, urlsplit

from .. import __version__
from ..pipeline import Pipeline, UnsafeDocument, load_json_exact
from ..policy import Policy
from ..restore import ResponseRestorer, StreamRestorer
from ..stats.store import StatsStore, default_store

_HOP_BY_HOP = {
    "connection",
    "keep-alive",
    "proxy-authenticate",
    "proxy-authorization",
    "te",
    "trailers",
    "transfer-encoding",
    "upgrade",
    "host",
    "content-length",
    "accept-encoding",
}
_FORWARD_HEADERS = {
    "authorization",
    "x-api-key",
    "anthropic-version",
    "anthropic-beta",
    "anthropic-dangerous-direct-browser-access",
    "openai-organization",
    "openai-project",
    "openai-beta",
    "user-agent",
    "content-type",
    "accept",
    "x-tapisan-host",
    "x-tapisan-session",
    "x-opencode-session",
}
_DASHBOARD = Path(__file__).resolve().parent.parent / "dashboard" / "index.html"


@dataclass
class ProxyConfig:
    host: str = "127.0.0.1"
    port: int = 8787
    countries: tuple[str, ...] = ("MY",)
    threshold: float = 0.5
    openai_base: str = "https://api.openai.com"
    anthropic_base: str = "https://api.anthropic.com"
    enabled: bool = True
    pdpa_sensitive: bool = True
    db_path: str | None = None
    # Tools whose arguments may be restored; None = TAPISAN_RESTORE_TOOLS or the default list.
    restore_tools: str | None = None
    upstream_timeout: float = 600.0
    # Gateways such as OpenCode Go authenticate with x-api-key, while clients
    # such as Claude Code only send an Authorization bearer. Copy the bearer to
    # x-api-key on the way out so neither side has to change.
    auth_as_x_api_key: bool = False
    extra: dict[str, Any] = field(default_factory=dict)


def _host_from(headers: dict[str, str]) -> str:
    explicit = headers.get("x-tapisan-host", "").strip()
    if explicit:
        return explicit
    agent = headers.get("user-agent", "").lower()
    if "claude" in agent:
        return "claude-code"
    if "codex" in agent:
        return "codex"
    if "hermes" in agent:
        return "hermes"
    return "unknown"


def _loopback(name: str) -> bool:
    if name.lower() == "localhost":
        return True
    try:
        return ipaddress.ip_address(name).is_loopback
    except ValueError:
        return False


def _hostname(authority: str) -> str:
    """``host[:port]`` or ``[v6]:port`` -> host, without brackets."""
    authority = authority.strip()
    if authority.startswith("["):
        return authority[1:].partition("]")[0]
    return authority.rpartition(":")[0] if authority.count(":") == 1 else authority


def _client_session(headers: dict[str, str]) -> str:
    """The vault session for this client.

    Bound to the credential the client sends, so a second local client, or a
    web page reaching the port, cannot restore another client's placeholders
    by naming the same session.  The credential itself is not stored.
    """
    label = headers.get("x-tapisan-session", "").strip() or "default"
    credential = "\x1f".join((headers.get("authorization", ""), headers.get("x-api-key", "")))
    if credential == "\x1f":
        return label
    digest = hashlib.sha256(b"tapisan-session\x1f" + credential.encode("utf-8", "surrogatepass")).hexdigest()
    return f"{label}@{digest[:32]}"


def _decoded_url_parts(path: str, query: str) -> list[str]:
    """Path and query as the upstream would read them: percent-decoded until stable."""
    parts = []
    for text, decode in ((path, unquote), (query, unquote_plus)):
        for _ in range(4):
            decoded = decode(text)
            if decoded == text:
                break
            text = decoded
        parts.append(text)
    return parts


class TapisanProxyHandler(BaseHTTPRequestHandler):
    server_version = f"Tapisan/{__version__}"
    protocol_version = "HTTP/1.1"

    # Injected by :func:`serve`.
    pipeline: Pipeline
    stats: StatsStore
    config: ProxyConfig
    # tool name -> real values withheld from its arguments since start
    restore_denied: dict[str, int]
    restore_denied_lock: threading.Lock

    # ------------------------------------------------------------------ #
    def log_message(self, format: str, *args: Any) -> None:
        return

    def _json(self, status: int, payload: Any) -> None:
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def _body(self) -> bytes:
        length = int(self.headers.get("Content-Length") or 0)
        if length <= 0:
            return b""
        return self.rfile.read(length)

    def _local_caller(self) -> bool:
        """Answer only requests addressed to this machine by a local client.

        A Host that is not loopback (or the configured bind address) is a DNS
        rebinding page; an Origin that is not loopback is another web site.
        Either is refused before anything is read or forwarded.
        """
        # A wildcard bind address names no host, so it allows nothing extra.
        allowed = {self.config.host.lower()} - {"", "0.0.0.0", "::"}
        host = _hostname(self.headers.get("Host", ""))
        why = ""
        if not (_loopback(host) or host.lower() in allowed):
            why = "the Host header is not a loopback address"
        origin = self.headers.get("Origin")
        if origin is not None and not why:
            parts = urlsplit(origin)
            if not (parts.scheme in ("http", "https") and parts.hostname
                    and (_loopback(parts.hostname) or parts.hostname.lower() in allowed)):
                why = "cross-origin requests are not accepted"
        if why:
            # The body was not read; do not reuse the connection.
            self.close_connection = True
            self._refuse(403, why)
            return False
        return True

    # ------------------------------------------------------------------ #
    def do_OPTIONS(self) -> None:
        # No CORS: the dashboard is same-origin and agents are not browsers.
        if not self._local_caller():
            return
        self.send_response(204)
        self.send_header("Allow", "GET, POST, OPTIONS")
        self.send_header("Content-Length", "0")
        self.end_headers()

    def do_GET(self) -> None:
        if not self._local_caller():
            return
        path = urlsplit(self.path).path
        if path in ("/", "/dashboard", "/index.html"):
            self._serve_dashboard()
            return
        if path == "/healthz":
            self._json(200, {"ok": True, "version": __version__, "enabled": self.pipeline.enabled})
            return
        if path == "/api/stats":
            self._json(200, self.stats.summary(self._hours()))
            return
        if path == "/api/events":
            self._json(200, {"events": self.stats.events(self._limit())})
            return
        if path == "/api/config":
            self._json(
                200,
                {
                    "version": __version__,
                    "enabled": self.pipeline.enabled,
                    "countries": list(self.pipeline.policy.countries),
                    "threshold": self.pipeline.policy.score_threshold,
                    "operators": self.pipeline.policy.to_dict()["sensitivity_operators"],
                    "vault": self.pipeline.vault.stats(),
                    "restore_tools": sorted(self.pipeline.policy.restore_tools),
                    "restore_denied": dict(self.restore_denied),
                    "host": self.config.host,
                    "port": self.config.port,
                },
            )
            return
        if path.startswith(("/openai/", "/anthropic/")):
            self._forward()
            return
        self._json(404, {"error": "not found"})

    def do_POST(self) -> None:
        if not self._local_caller():
            return
        path = urlsplit(self.path).path
        if path == "/api/scan":
            self._api_scan()
            return
        if path == "/api/redact":
            self._api_redact()
            return
        if path == "/api/reset":
            self.stats.reset()
            self._json(200, {"ok": True})
            return
        if path.startswith(("/v1/", "/openai/", "/anthropic/")):
            self._forward()
            return
        self._json(404, {"error": "not found"})

    # ------------------------------------------------------------------ #
    def _serve_dashboard(self) -> None:
        try:
            body = _DASHBOARD.read_bytes()
        except FileNotFoundError:
            self._json(500, {"error": "dashboard asset missing"})
            return
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def _api_scan(self) -> None:
        try:
            payload = json.loads(self._body() or b"{}")
        except json.JSONDecodeError:
            self._json(400, {"error": "invalid JSON"})
            return
        text = str(payload.get("text", ""))
        spans = self.pipeline.analyze(text)
        self._json(200, {"spans": [s.to_dict() for s in spans], "count": len(spans)})

    def _api_redact(self) -> None:
        try:
            payload = json.loads(self._body() or b"{}")
        except json.JSONDecodeError:
            self._json(400, {"error": "invalid JSON"})
            return
        result = self.pipeline.redact(str(payload.get("text", "")))
        self._json(200, result.to_dict())

    # ------------------------------------------------------------------ #
    def _route(self, path: str) -> tuple[str, str]:
        """Return ``(provider, upstream_path)``."""
        if path.startswith("/openai/"):
            return "openai", path[len("/openai") :]
        if path.startswith("/anthropic/"):
            return "anthropic", path[len("/anthropic") :]
        if path.startswith("/v1/messages"):
            return "anthropic", path
        return "openai", path

    def _forward(self) -> None:
        started = time.perf_counter()
        raw = self._body()
        path = urlsplit(self.path).path
        provider, upstream_path = self._route(path)
        query = urlsplit(self.path).query
        if query:
            upstream_path += "?" + query

        headers = {k.lower(): v for k, v in self.headers.items()}
        host_label = _host_from(headers)
        session = _client_session(headers)
        model = ""
        stream = False
        stats = None
        if self.pipeline.enabled:
            # The URL is sent as is, so any detected entity in the path or the
            # query, after percent-decoding, refuses the request, whatever its
            # sensitivity.  Provider API paths carry no personal data.
            for part in _decoded_url_parts(path, query):
                if part and self.pipeline.analyze(part):
                    self._refuse(400, "the request URL contains personal data; send it in the body so it can be redacted")
                    self._record(host_label, provider, model, 400, False, None, started)
                    return

        payload: Any = None
        if raw:
            # Fail closed, whatever the Content-Type says.  Only JSON is
            # inspected, so a body that is not JSON, or JSON whose parsed form
            # drops part of the text (a duplicate key), was never checked and
            # is refused rather than forwarded as is.
            try:
                payload = load_json_exact(raw)
            except ValueError as exc:
                if self.pipeline.enabled:
                    problem = "has a duplicate key" if "duplicate key" in str(exc) else "is not valid JSON"
                    self._refuse(400, f"the request body {problem}, so it could not be checked")
                    self._record(host_label, provider, model, 400, False, None, started)
                    return
            if isinstance(payload, dict):
                model = str(payload.get("model") or "")
                stream = bool(payload.get("stream"))
            if self.pipeline.enabled:
                try:
                    redacted, stats = self.pipeline.redact_obj(payload, session_id=session)
                    # Only rewrite the body when something changed. Re-serialising
                    # an unchanged payload loses indentation, key order and number
                    # formatting, which corrupts JSON pasted as context.
                    if stats.spans:
                        raw = json.dumps(redacted, ensure_ascii=False).encode("utf-8")
                except UnsafeDocument as exc:
                    # The body is JSON, but it hides personal data behind a
                    # duplicate-key document the walker cannot rewrite.
                    self._refuse(400, str(exc))
                    self._record(host_label, provider, model, 400, False, None, started)
                    return
                except Exception as exc:  # noqa: BLE001  # fail closed: never forward when local redaction fails.
                    self._refuse(500, f"local redaction failed ({type(exc).__name__})")
                    self._record(host_label, provider, model, 500, False, None, started)
                    return

        base = self.config.anthropic_base if provider == "anthropic" else self.config.openai_base
        target = urlsplit(base)
        conn_cls = HTTPSConnection if target.scheme == "https" else HTTPConnection
        conn = conn_cls(target.hostname or "localhost", target.port or (443 if target.scheme == "https" else 80),
                        timeout=self.config.upstream_timeout)
        base_path = target.path.rstrip("/")
        out_headers = {
            k: v for k, v in headers.items()
            if k in _FORWARD_HEADERS and k not in ("x-tapisan-host", "x-tapisan-session")
        }
        if self.config.auth_as_x_api_key and provider == "anthropic":
            # Only the Anthropic wire path: OpenAI-style gateways want the bearer.
            bearer = out_headers.get("authorization", "")
            if bearer.lower().startswith("bearer ") and "x-api-key" not in out_headers:
                # Gateways that authenticate with x-api-key reject a bearer they
                # cannot verify, so the header is moved, not copied.
                out_headers["x-api-key"] = bearer[7:].strip()
                out_headers.pop("authorization", None)
        out_headers["accept-encoding"] = "identity"
        out_headers["content-length"] = str(len(raw))
        if not raw:
            out_headers.pop("content-length", None)

        try:
            conn.request(self.command, base_path + upstream_path, body=raw or None, headers=out_headers)
            response = conn.getresponse()
        except Exception as exc:  # noqa: BLE001  # map upstream errors to 502; # pragma: no cover - network dependent
            self._json(502, {"error": f"upstream unavailable: {type(exc).__name__}"})
            self._record(host_label, provider, model, 502, stream, stats, started)
            return

        content_type = response.getheader("Content-Type", "")
        # The Codex subscription backend can omit Content-Type on a successful
        # streaming response. The explicit request still establishes the wire
        # format; do not pass its aliases through without restoration.
        is_sse = "text/event-stream" in content_type or (
            not content_type and stream and 200 <= response.status < 300
        )
        self.send_response(response.status)
        for key, value in response.getheaders():
            if key.lower() not in _HOP_BY_HOP and key.lower() != "content-length":
                self.send_header(key, value)
        self.send_header("X-Tapisan-Protected", str(stats.spans if stats else 0))
        if is_sse:
            if not content_type:
                self.send_header("Content-Type", "text/event-stream")
            self.send_header("Cache-Control", "no-cache")
            self.send_header("X-Accel-Buffering", "no")
            self.send_header("Connection", "close")
            self.end_headers()
            self._pump_sse(response, stream, session)
        else:
            body = response.read()
            if body and self.pipeline.enabled and content_type.startswith("application/json"):
                try:
                    restorer = ResponseRestorer(self.pipeline, session)
                    body = json.dumps(restorer.restore(json.loads(body)), ensure_ascii=False).encode("utf-8")
                    self._note_denied(restorer)
                except json.JSONDecodeError:
                    pass
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
        self._record(host_label, provider, model, response.status, is_sse, stats, started)
        conn.close()

    def _pump_sse(self, response, stream: bool, session: str) -> None:
        restorer = StreamRestorer(self.pipeline, session_id=session)
        # An event's `event:` line is held until its `data:` line, so that text
        # the event releases can be sent first, as a complete event of its own.
        held = b""
        named = False  # the upstream names its events; name the ones added here too
        while True:
            line = response.readline()
            if not line:
                break
            if not line.startswith(b"data:"):
                if line.strip():
                    named = named or line.startswith(b"event:")
                    held += line
                    continue
                self.wfile.write(held + line)
                self.wfile.flush()
                held = b""
                continue
            payload = line[5:].strip()
            added: list[Any] = []
            if payload in (b"[DONE]", b""):
                added = restorer.finish()
            else:
                try:
                    obj = json.loads(payload)
                except json.JSONDecodeError:
                    pass
                else:
                    if self.pipeline.enabled:
                        *added, obj = restorer.restore_events(obj)
                    line = b"data: " + json.dumps(obj, ensure_ascii=False).encode("utf-8") + b"\n"
            self._write_events(added, named)
            self.wfile.write(held + line)
            self.wfile.flush()
            held = b""
        self._write_events(restorer.finish(), named)
        self.wfile.write(held)
        self.wfile.flush()
        self._note_denied(restorer)

    def _write_events(self, events: list[Any], named: bool) -> None:
        """Send events the restorer added, framed like the upstream's own."""
        for event in events:
            kind = event.get("type") if isinstance(event, dict) else None
            name = f"event: {kind}\n".encode() if named and isinstance(kind, str) else b""
            self.wfile.write(name + b"data: " + json.dumps(event, ensure_ascii=False).encode("utf-8") + b"\n\n")

    def _note_denied(self, restorer: ResponseRestorer) -> None:
        if not restorer.denied:
            return
        with self.restore_denied_lock:
            for tool, count in restorer.denied.items():
                self.restore_denied[tool] = self.restore_denied.get(tool, 0) + count

    def _refuse(self, status: int, why: str) -> None:
        """Answer the agent ourselves; nothing is forwarded."""
        body = json.dumps(
            {
                "type": "error",
                "error": {
                    "type": "tapisan_blocked",
                    "message": f"TAPISAN blocked this request: {why}. Nothing was sent to the provider.",
                },
            }
        ).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        # The same request would fail the same way.  The official OpenAI and
        # Anthropic SDKs honour this header; other clients may retry and be
        # refused again.
        self.send_header("x-should-retry", "false")
        self.end_headers()
        self.wfile.write(body)

    # ------------------------------------------------------------------ #
    def _record(self, host: str, provider: str, model: str, status: int, stream: bool,
                stats, started: float) -> None:
        elapsed = round((time.perf_counter() - started) * 1000.0, 1)
        if stats is None:
            self.stats.record(
                host=host, provider=provider, model=model, status=status, stream=stream,
                latency_ms=elapsed,
            )
            return
        self.stats.record(
            host=host,
            provider=provider,
            model=model,
            status=status,
            stream=stream,
            spans=stats.spans,
            by_entity=stats.by_entity,
            by_country=stats.by_country,
            chars_in=stats.chars_in,
            chars_out=stats.chars_out,
            chars_masked=stats.chars_masked,
            residual_spans=stats.residual_spans,
            residual_chars=stats.residual_chars,
            latency_ms=elapsed,
        )

    def _hours(self) -> int:
        try:
            from urllib.parse import parse_qs

            return max(1, min(24 * 90, int(parse_qs(urlsplit(self.path).query).get("hours", ["24"])[0])))
        except ValueError:  # malformed dashboard query falls back to the safe default.
            return 24

    def _limit(self) -> int:
        try:
            from urllib.parse import parse_qs

            return max(1, min(1000, int(parse_qs(urlsplit(self.path).query).get("limit", ["100"])[0])))
        except ValueError:  # malformed dashboard query falls back to the safe default.
            return 100


def build_server(config: ProxyConfig) -> ThreadingHTTPServer:
    policy = Policy(
        countries=config.countries,
        score_threshold=config.threshold,
        pdpa_sensitive=config.pdpa_sensitive,
        restore_tools=config.restore_tools,
    )
    pipeline = Pipeline(policy=policy, enabled=config.enabled)
    stats = StatsStore(config.db_path) if config.db_path else default_store()

    handler = type(
        "BoundTapisanHandler",
        (TapisanProxyHandler,),
        {
            "pipeline": pipeline,
            "stats": stats,
            "config": config,
            "restore_denied": {},
            "restore_denied_lock": threading.Lock(),
        },
    )
    server = ThreadingHTTPServer((config.host, config.port), handler)
    server.daemon_threads = True
    server.tapisan_pipeline = pipeline  # type: ignore[attr-defined]
    server.tapisan_stats = stats  # type: ignore[attr-defined]
    server.tapisan_config = config  # type: ignore[attr-defined]
    return server


def serve(config: ProxyConfig | None = None) -> None:
    config = config or ProxyConfig()
    server = build_server(config)
    print(f"TAPISAN listening on http://{config.host}:{config.port}  dashboard: /")
    print(f"  OpenAI base : http://{config.host}:{config.port}/openai/v1")
    print(f"  Anthropic   : http://{config.host}:{config.port}/anthropic")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.shutdown()
