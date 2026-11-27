"""Statistics store.

The dashboard is only useful if its numbers are defensible.  Two definitions
matter:

``sensitive_chars``
    Characters that *would* have left the machine: every character covered by a
    detection in the original payload.
``residual_chars``
    Characters still detected after redaction. This is the leak measure.  A good
    installation keeps this at zero; when it is not, the dashboard says so
    instead of hiding it behind a percentage.

No raw personal data is ever written to this database.  Entity types, counts and
character totals only.
"""

from __future__ import annotations

import json
import os
import sqlite3
import threading
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

DEFAULT_DB = Path(os.environ.get("TAPISAN_DB", "~/.tapisan/tapisan.db")).expanduser()

_SCHEMA = """
CREATE TABLE IF NOT EXISTS events (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    ts           TEXT    NOT NULL,
    host         TEXT    NOT NULL DEFAULT '',
    provider     TEXT    NOT NULL DEFAULT '',
    model        TEXT    NOT NULL DEFAULT '',
    session      TEXT    NOT NULL DEFAULT '',
    status       INTEGER NOT NULL DEFAULT 200,
    stream       INTEGER NOT NULL DEFAULT 0,
    spans        INTEGER NOT NULL DEFAULT 0,
    entities     TEXT    NOT NULL DEFAULT '{}',
    countries    TEXT    NOT NULL DEFAULT '{}',
    chars_in     INTEGER NOT NULL DEFAULT 0,
    chars_out    INTEGER NOT NULL DEFAULT 0,
    chars_masked INTEGER NOT NULL DEFAULT 0,
    residual_spans INTEGER NOT NULL DEFAULT 0,
    residual_chars INTEGER NOT NULL DEFAULT 0,
    tokens_masked_est REAL NOT NULL DEFAULT 0,
    latency_ms   REAL    NOT NULL DEFAULT 0
);
CREATE INDEX IF NOT EXISTS idx_events_ts ON events(ts);
CREATE INDEX IF NOT EXISTS idx_events_host ON events(host);
"""


class StatsStore:
    def __init__(self, path: str | Path | None = None) -> None:
        self.path = Path(path).expanduser() if path else DEFAULT_DB
        self.path.parent.mkdir(parents=True, exist_ok=True)
        try:
            os.chmod(self.path.parent, 0o700)
        except OSError:
            pass
        self._lock = threading.Lock()
        self._conn = sqlite3.connect(str(self.path), check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        self._conn.execute("PRAGMA journal_mode=WAL")
        self._conn.executescript(_SCHEMA)
        self._conn.commit()
        try:
            os.chmod(self.path, 0o600)
        except OSError:
            pass

    # ------------------------------------------------------------------ #
    def record(
        self,
        *,
        host: str = "",
        provider: str = "",
        model: str = "",
        session: str = "",
        status: int = 200,
        stream: bool = False,
        spans: int = 0,
        by_entity: dict[str, int] | None = None,
        by_country: dict[str, int] | None = None,
        chars_in: int = 0,
        chars_out: int = 0,
        chars_masked: int = 0,
        residual_spans: int = 0,
        residual_chars: int = 0,
        latency_ms: float = 0.0,
        ts: str | None = None,
    ) -> int:
        now = ts or datetime.now(UTC).isoformat(timespec="seconds")
        with self._lock:
            cursor = self._conn.execute(
                "INSERT INTO events (ts, host, provider, model, session, status, stream, spans,"
                " entities, countries, chars_in, chars_out, chars_masked, residual_spans,"
                " residual_chars, tokens_masked_est, latency_ms)"
                " VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (
                    now,
                    host,
                    provider,
                    model,
                    session,
                    status,
                    int(stream),
                    spans,
                    json.dumps(by_entity or {}, sort_keys=True),
                    json.dumps(by_country or {}, sort_keys=True),
                    chars_in,
                    chars_out,
                    chars_masked,
                    residual_spans,
                    residual_chars,
                    round(chars_masked / 4.0, 1),
                    latency_ms,
                ),
            )
            self._conn.commit()
            return int(cursor.lastrowid)

    # ------------------------------------------------------------------ #
    def summary(self, hours: int = 24) -> dict[str, Any]:
        since = (datetime.now(UTC) - timedelta(hours=hours)).isoformat(timespec="seconds")
        with self._lock:
            rows = self._conn.execute("SELECT * FROM events WHERE ts >= ? ORDER BY ts", (since,)).fetchall()
        totals = {
            "requests": len(rows),
            "spans": sum(r["spans"] for r in rows),
            "sensitive_chars": sum(r["chars_masked"] + r["residual_chars"] for r in rows),
            "residual_chars": sum(r["residual_chars"] for r in rows),
            "residual_spans": sum(r["residual_spans"] for r in rows),
            "chars_in": sum(r["chars_in"] for r in rows),
            "net_chars_delta": sum(r["chars_in"] - r["chars_out"] for r in rows),
            "tokens_masked_est": round(sum(r["tokens_masked_est"] for r in rows), 1),
            "latency_ms_avg": round(
                sum(r["latency_ms"] for r in rows) / len(rows), 1
            ) if rows else 0.0,
        }
        sensitive = totals["sensitive_chars"]
        totals["protected_chars"] = sensitive - totals["residual_chars"]
        # No findings means "not measured", not "100% protected".
        pct = round(100.0 * totals["protected_chars"] / sensitive, 2) if sensitive else None
        totals["protection_pct"] = pct
        totals["leak_pct"] = round(100.0 - pct, 2) if pct is not None else None

        entities: dict[str, int] = {}
        countries: dict[str, int] = {}
        hosts: dict[str, dict[str, float]] = {}
        providers: dict[str, dict[str, float]] = {}
        buckets: dict[str, dict[str, float]] = {}

        for row in rows:
            for key, value in json.loads(row["entities"]).items():
                entities[key] = entities.get(key, 0) + int(value)
            for key, value in json.loads(row["countries"]).items():
                countries[key] = countries.get(key, 0) + int(value)
            host = hosts.setdefault(row["host"] or "unknown", {"requests": 0, "spans": 0, "chars": 0})
            host["requests"] += 1
            host["spans"] += row["spans"]
            host["chars"] += row["chars_masked"]
            provider = providers.setdefault(
                row["provider"] or "unknown", {"requests": 0, "spans": 0, "chars": 0}
            )
            provider["requests"] += 1
            provider["spans"] += row["spans"]
            provider["chars"] += row["chars_masked"]
            bucket = row["ts"][:13] + ":00:00+00:00"
            series = buckets.setdefault(bucket, {"requests": 0, "spans": 0, "sensitive_chars": 0})
            series["requests"] += 1
            series["spans"] += row["spans"]
            series["sensitive_chars"] += row["chars_masked"] + row["residual_chars"]

        return {
            "window_hours": hours,
            "generated_at": datetime.now(UTC).isoformat(timespec="seconds"),
            "totals": totals,
            "by_entity": sorted(
                ({"entity_type": k, "count": v} for k, v in entities.items()),
                key=lambda x: -x["count"],
            ),
            "by_country": sorted(
                ({"country": k, "count": v} for k, v in countries.items()),
                key=lambda x: -x["count"],
            ),
            "by_host": sorted(
                ({"host": k, **v} for k, v in hosts.items()), key=lambda x: -x["requests"]
            ),
            "by_provider": sorted(
                ({"provider": k, **v} for k, v in providers.items()), key=lambda x: -x["requests"]
            ),
            "series": [{"ts": k, **v} for k, v in sorted(buckets.items())],
            "recent": [self._row(r) for r in rows[-40:]][::-1],
        }

    def _row(self, row: sqlite3.Row) -> dict[str, Any]:
        return {
            "id": row["id"],
            "ts": row["ts"],
            "host": row["host"],
            "provider": row["provider"],
            "model": row["model"],
            "status": row["status"],
            "stream": bool(row["stream"]),
            "spans": row["spans"],
            "entities": json.loads(row["entities"]),
            "chars_masked": row["chars_masked"],
            "residual_chars": row["residual_chars"],
            "latency_ms": round(row["latency_ms"], 1),
        }

    def events(self, limit: int = 100) -> list[dict[str, Any]]:
        with self._lock:
            rows = self._conn.execute(
                "SELECT * FROM events ORDER BY id DESC LIMIT ?", (max(1, min(limit, 1000)),)
            ).fetchall()
        return [self._row(r) for r in rows]

    def reset(self) -> None:
        with self._lock:
            self._conn.execute("DELETE FROM events")
            self._conn.commit()

    def close(self) -> None:
        with self._lock:
            self._conn.close()


_DEFAULT: StatsStore | None = None
_LOCK = threading.Lock()


def default_store() -> StatsStore:
    global _DEFAULT
    with _LOCK:
        if _DEFAULT is None:
            _DEFAULT = StatsStore()
        return _DEFAULT
