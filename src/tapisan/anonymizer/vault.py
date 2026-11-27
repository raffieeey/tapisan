"""The vault: consistent local surrogates for sensitive values.

Why not just replace with ``<PERSON>``?  Because the model then cannot tell two
people apart, and multi-turn reasoning degrades.  TAPISAN issues a stable,
per-session pseudonym (``[[PERSON_7F3A]]``) so the model sees a consistent
entity, while the mapping back to the real value never leaves the process.

The default vault is in-memory: nothing is written to disk.  ``SqliteVault`` is
an opt-in encrypted store for long-running proxies that must survive a restart;
it stores a keyed digest and a ciphertext per value, never the value.
"""

from __future__ import annotations

import hashlib
import hmac
import os
import re
import secrets
import sqlite3
import threading
from pathlib import Path
from typing import Any

TOKEN_RE = re.compile(r"\[\[\s*([A-Z][A-Z0-9_]{0,40})[_:]([0-9A-Fa-f]{4,16})\s*\]\]")

_ENTITY_ALIASES = {
    "PERSON": "PERSON",
    "EMAIL_ADDRESS": "EMAIL",
    "PHONE_NUMBER": "PHONE",
    "CREDIT_CARD": "CARD",
    "IBAN_CODE": "IBAN",
    "IP_ADDRESS": "IP",
}


def _slug(entity_type: str) -> str:
    base = _ENTITY_ALIASES.get(entity_type, entity_type)
    return re.sub(r"[^A-Z0-9]+", "_", base.upper()).strip("_")[:24] or "ENTITY"


def _normalise(value: str) -> str:
    """Whitespace-normalised, case-preserving identity.

    Casefolding collapsed distinct credentials (``AbC`` and ``abc``) into one
    token.  Consistency for names does not justify that: a secret is a secret.
    """
    return " ".join(value.strip().split())


class Vault:
    """Thread-safe, session-scoped surrogate store."""

    def __init__(self, *, salt: bytes | None = None) -> None:
        self.salt = salt or secrets.token_bytes(32)
        self._lock = threading.RLock()
        self._by_value: dict[tuple[str, str, str], str] = {}
        self._by_token: dict[tuple[str, str], str] = {}
        self._hits = 0
        self._misses = 0

    # ------------------------------------------------------------------ #
    def tokenise(self, entity_type: str, value: str, session_id: str = "default") -> str:
        slug = _slug(entity_type)
        key = (session_id, slug, _normalise(value))
        with self._lock:
            existing = self._by_value.get(key)
            if existing:
                return existing
            token = self._candidate(session_id, slug, value)
            self._publish(key, token, value)
            return token

    def _candidate(self, session_id: str, slug: str, value: str) -> str:
        """The token ``value`` would get: the shortest digest prefix no other value holds.

        Only a candidate.  Nothing is recorded, so no other caller can see it;
        it becomes a mapping when :meth:`_publish` records it, which a
        persistent vault does only once the row is committed.
        """
        for width in (4, 6, 8, 12):
            digest = hmac.new(
                self.salt,
                f"{session_id}|{slug}|{_normalise(value)}".encode(),
                hashlib.sha256,
            ).hexdigest().upper()
            token = f"[[{slug}_{digest[:width]}]]"
            if self._token_free(session_id, slug, value, token):
                return token
        raise RuntimeError("vault token collision after 12 hex characters")

    def _publish(self, key: tuple[str, str, str], token: str, value: str) -> None:
        """Record a final mapping in both caches.  The caller holds the lock.

        The caches hold nothing else: whatever is in them is confirmed.
        """
        self._by_value[key] = token
        self._by_token[(key[0], token)] = value

    def _token_free(self, session_id: str, slug: str, value: str, token: str) -> bool:
        owner = self._by_token.get((session_id, token))
        return owner is None or owner == value

    def resolve(self, token: str, session_id: str = "default") -> str | None:
        with self._lock:
            return self._by_token.get((session_id, token))

    def restore(self, text: str, session_id: str = "default") -> str:
        if not text or "[[" not in text:
            return text

        def repl(match: re.Match[str]) -> str:
            token = match.group(0)
            value = self.resolve(token, session_id)
            if value is None:
                self._misses += 1
                return token
            self._hits += 1
            return value

        return TOKEN_RE.sub(repl, text)

    def count(self, session_id: str | None = None) -> int:
        with self._lock:
            return sum(1 for (sid, _t, _v) in self._by_value if session_id is None or sid == session_id)

    def clear(self, session_id: str | None = None) -> None:
        with self._lock:
            if session_id is None:
                self._by_value.clear()
                self._by_token.clear()
                return
            for key in [k for k in self._by_value if k[0] == session_id]:
                token = self._by_value.pop(key)
                self._by_token.pop((session_id, token), None)

    def stats(self) -> dict[str, Any]:
        with self._lock:
            return {"entries": len(self._by_value), "hits": self._hits, "misses": self._misses}


class VaultKeyError(RuntimeError):
    """The supplied key does not open this vault.

    Raised at open time.  Carrying on with the wrong key would silently create a
    second, unreadable set of mappings in the same file.
    """


# 2: keyed lookup digest instead of a plaintext column.  3: one value per token
# (unique index on session, token).  Recorded in ``meta``; key derivation is
# versioned separately in :func:`_subkey`.
_SCHEMA_VERSION = 3
_MAPPINGS_DDL = (
    "CREATE TABLE {name} ("
    "session TEXT NOT NULL, slug TEXT NOT NULL, lookup BLOB NOT NULL,"
    "token TEXT NOT NULL, value BLOB NOT NULL, created REAL NOT NULL,"
    "PRIMARY KEY(session, slug, lookup))"
)


def _subkey(master: bytes, purpose: str) -> bytes:
    """One key per job, so the lookup digest is never an oracle for the cipher key."""
    return hmac.new(master, f"tapisan/vault/{purpose}/v2".encode("ascii"), hashlib.sha256).digest()


class SqliteVault(Vault):
    """Encrypted persistent vault.

    Nothing readable is written to the file:

    * ``value`` is the original, AES-256-GCM encrypted and bound to its
      ``(session, slug, token)`` row, so a row copied elsewhere does not decrypt;
    * ``lookup`` is ``HMAC-SHA256(lookup_key, session | slug | normalised value)``.
      It answers "have I seen this value before?" without storing the value.  It
      is keyed because identifiers such as an NRIC have so few possible values
      that an unkeyed hash is a lookup table.

    Session ids, entity types, tokens and timestamps stay in the clear: they are
    what the provider already sees.

    The salt is stored in the database, so tokens stay stable across restarts.
    The key comes from ``key=``, ``TAPISAN_VAULT_KEY`` or a generated
    ``<db>.key`` file created with mode 0600.  A key file beside the database
    protects a copied or synced database, not a host where both files can be
    read; keep the key in the environment if that distinction matters.

    Files written by tapisan 1.0.0 kept the normalised original in a ``norm``
    column.  They are converted in place on first open and the file is rebuilt
    so the old pages do not survive; see :meth:`_migrate_v1`.
    """

    def __init__(self, path: str | Path, *, key: bytes | str | None = None, salt: bytes | None = None) -> None:
        try:
            from cryptography.hazmat.primitives.ciphers.aead import AESGCM
        except ImportError as exc:  # pragma: no cover - environment dependent
            raise RuntimeError(
                "SqliteVault requires 'cryptography': pip install 'tapisan[crypto]'"
            ) from exc
        self._aes_cls = AESGCM
        self.path = Path(path).expanduser()
        self.path.parent.mkdir(parents=True, exist_ok=True)
        try:
            os.chmod(self.path.parent, 0o700)
        except OSError:
            pass
        master = _load_key(self.path, key)
        self._aes = AESGCM(_subkey(master, "enc"))
        self._lookup_key = _subkey(master, "lookup")
        self._key_check = _subkey(master, "check")
        self.migrated = 0

        self._conn = sqlite3.connect(str(self.path), check_same_thread=False)
        try:
            # Overwrite freed pages with zeros instead of leaving them on the free list.
            self._conn.execute("PRAGMA secure_delete=ON")
            self._conn.execute(
                "CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value BLOB NOT NULL)"
            )
            columns = {row[1] for row in self._conn.execute("PRAGMA table_info(mappings)")}
            if "norm" in columns:
                self._migrate_v1(AESGCM(master))
            elif not columns:
                self._conn.execute(_MAPPINGS_DDL.format(name="mappings"))
            self._check_key()
            # One token, one value.  Files written before this index existed may
            # hold several values under one token; keep the oldest (what a fresh
            # process already resolved to) and drop the rest so they re-tokenise.
            self.deduplicated = self._conn.execute(
                "DELETE FROM mappings WHERE rowid NOT IN"
                " (SELECT MIN(rowid) FROM mappings GROUP BY session, token)"
            ).rowcount
            self._conn.execute("DROP INDEX IF EXISTS idx_mappings_token")
            self._conn.execute(
                "CREATE UNIQUE INDEX IF NOT EXISTS idx_mappings_token_u ON mappings(session, token)"
            )
            self._conn.execute(
                "INSERT OR REPLACE INTO meta(key, value) VALUES('schema', ?)",
                (str(_SCHEMA_VERSION).encode("ascii"),),
            )
            self._conn.commit()
            stored = self._conn.execute("SELECT value FROM meta WHERE key='salt'").fetchone()
            if salt is not None:
                final_salt = salt
            elif stored:
                final_salt = bytes(stored[0])
            else:
                final_salt = secrets.token_bytes(32)
                self._conn.execute("INSERT INTO meta(key, value) VALUES('salt', ?)", (final_salt,))
                self._conn.commit()
        except BaseException:
            self._conn.close()
            raise
        super().__init__(salt=final_salt)
        try:
            os.chmod(self.path, 0o600)
        except OSError:
            pass

    # ------------------------------------------------------------------ #
    def _lookup(self, session_id: str, slug: str, norm: str) -> bytes:
        message = "\x1f".join((session_id, slug, norm)).encode("utf-8")  # noqa: FLY002  # join enforces string-only cryptographic fields.
        return hmac.new(self._lookup_key, message, hashlib.sha256).digest()

    @staticmethod
    def _aad(session_id: str, slug: str, token: str) -> bytes:
        return "\x1f".join((session_id, slug, token)).encode("utf-8")  # noqa: FLY002  # join enforces string-only cryptographic fields.

    def _seal(self, session_id: str, slug: str, token: str, value: str) -> bytes:
        nonce = secrets.token_bytes(12)
        return nonce + self._aes.encrypt(
            nonce, value.encode("utf-8"), self._aad(session_id, slug, token)
        )

    def _check_key(self) -> None:
        """Refuse a key that did not write this file."""
        row = self._conn.execute("SELECT value FROM meta WHERE key='keycheck'").fetchone()
        if row is None:
            self._conn.execute(
                "INSERT INTO meta(key, value) VALUES('keycheck', ?)", (self._key_check,)
            )
        elif not hmac.compare_digest(bytes(row[0]), self._key_check):
            raise VaultKeyError(
                f"{self.path} was written with a different key; nothing was changed"
            )

    def _migrate_v1(self, legacy_aes: Any) -> None:
        """Replace the plaintext ``norm`` column of a 1.0.0 file with a keyed digest.

        Every row is decrypted first.  If the key is wrong nothing is written:
        a digest computed with the wrong key would orphan every mapping.  The
        conversion is one transaction, and the file is then rebuilt with VACUUM
        so the pages that held the plaintext are gone rather than merely free.
        """
        rows = self._conn.execute(
            "SELECT session, slug, norm, token, value, created FROM mappings"
        ).fetchall()
        converted = []
        for session_id, slug, norm, token, blob, created in rows:
            blob = bytes(blob)
            try:
                value = legacy_aes.decrypt(blob[:12], blob[12:], None).decode("utf-8")
            except Exception as exc:
                raise VaultKeyError(
                    f"{self.path} is a tapisan 1.0.0 vault and this key does not open it; "
                    "nothing was changed"
                ) from exc
            converted.append(
                (
                    session_id,
                    slug,
                    self._lookup(session_id, slug, norm),
                    token,
                    self._seal(session_id, slug, token, value),
                    created,
                )
            )
        with self._conn:
            self._conn.execute("DROP TABLE IF EXISTS mappings_v2")
            self._conn.execute(_MAPPINGS_DDL.format(name="mappings_v2"))
            self._conn.executemany("INSERT INTO mappings_v2 VALUES(?,?,?,?,?,?)", converted)
            self._conn.execute("DROP TABLE mappings")
            self._conn.execute("ALTER TABLE mappings_v2 RENAME TO mappings")
        self._conn.execute("VACUUM")
        self.migrated = len(converted)

    # ------------------------------------------------------------------ #
    def tokenise(self, entity_type: str, value: str, session_id: str = "default") -> str:
        slug = _slug(entity_type)
        norm = _normalise(value)
        key = (session_id, slug, norm)
        lookup = self._lookup(session_id, slug, norm)
        # One critical section from the cache check to the commit.  The token
        # chosen stays a local candidate until its row is committed, and only
        # then reaches the caches.  Publishing it before the insert let another
        # thread take a token that this call could still lose to another
        # process and re-choose, leaving that thread a token for another value.
        with self._lock:
            self._discard_pending()
            if key in self._by_value:
                return self._by_value[key]
            for _attempt in range(8):
                row = self._conn.execute(
                    "SELECT token FROM mappings WHERE session=? AND slug=? AND lookup=?",
                    (session_id, slug, lookup),
                ).fetchone()
                if row:
                    self._publish(key, row[0], value)
                    return row[0]
                token = self._candidate(session_id, slug, value)
                blob = self._seal(session_id, slug, token, value)
                try:
                    # Plain INSERT: REPLACE would silently delete whichever row
                    # held the other unique key.
                    self._conn.execute(
                        "INSERT INTO mappings(session, slug, lookup, token, value, created)"
                        " VALUES(?,?,?,?,?,strftime('%s','now'))",
                        (session_id, slug, lookup, token, blob),
                    )
                    self._conn.commit()
                except BaseException as exc:
                    # Nothing of a failed attempt may outlive it.  A commit that
                    # fails ("database is locked") leaves the row in an open
                    # transaction on this connection, where the lookup above
                    # would find it and hand out a token no other connection
                    # can resolve.
                    self._conn.rollback()
                    self._unpublish(key, token)
                    if isinstance(exc, sqlite3.IntegrityError):
                        # Another process stored this value, or took this token,
                        # between our check and our insert.  The next pass sees
                        # its row: the lookup above, or _token_free.
                        continue
                    raise
                self._publish(key, token, value)
                return token
        raise RuntimeError("vault could not store a unique token")

    def _discard_pending(self) -> None:
        """Roll back a transaction left open on the connection.  The caller holds the lock.

        Nothing in it was confirmed to anyone, and reading through it would
        find rows that no other connection can see.
        """
        if self._conn.in_transaction:
            self._conn.rollback()

    def _unpublish(self, key: tuple[str, str, str], token: str) -> None:
        """Drop ``key`` -> ``token`` from both caches, if they hold it.  The caller holds the lock."""
        if self._by_value.get(key) == token:
            del self._by_value[key]
        self._by_token.pop((key[0], token), None)

    def _token_free(self, session_id: str, slug: str, value: str, token: str) -> bool:
        """Free in this process *and* in the file, which other processes share."""
        if not super()._token_free(session_id, slug, value, token):
            return False
        row = self._conn.execute(
            "SELECT lookup FROM mappings WHERE session=? AND token=?", (session_id, token)
        ).fetchone()
        return row is None or bytes(row[0]) == self._lookup(session_id, slug, _normalise(value))

    def resolve(self, token: str, session_id: str = "default") -> str | None:
        with self._lock:
            self._discard_pending()
            cached = self._by_token.get((session_id, token))
            if cached is not None:
                return cached
            row = self._conn.execute(
                "SELECT value, slug FROM mappings WHERE session=? AND token=?",
                (session_id, token),
            ).fetchone()
            if not row:
                return None
            blob, slug = bytes(row[0]), row[1]
            try:
                value = self._aes.decrypt(
                    blob[:12], blob[12:], self._aad(session_id, slug, token)
                ).decode("utf-8")
            except Exception:  # noqa: BLE001  # failed authentication must never return plaintext.
                return None
            self._by_token[(session_id, token)] = value
            self._by_value[(session_id, slug, _normalise(value))] = token
            return value

    def clear(self, session_id: str | None = None) -> None:
        with self._lock:
            # A transaction left open on the connection (a failed write) would
            # be committed with the delete; nothing in it was confirmed.
            self._discard_pending()
            try:
                if session_id is None:
                    self._conn.execute("DELETE FROM mappings")
                else:
                    self._conn.execute("DELETE FROM mappings WHERE session=?", (session_id,))
                self._conn.commit()
            except BaseException:
                self._conn.rollback()  # a failed commit would leave the delete, and its lock, pending
                raise
        super().clear(session_id)

    def stats(self) -> dict[str, Any]:
        with self._lock:
            entries = self._conn.execute("SELECT COUNT(*) FROM mappings").fetchone()[0]
            base = super().stats()
        base["entries"] = int(entries)
        base["persistent"] = True
        base["schema"] = _SCHEMA_VERSION
        return base

    def close(self) -> None:
        with self._lock:
            self._conn.close()


def _load_key(path: Path, key: bytes | str | None) -> bytes:
    if key is None:
        env = os.environ.get("TAPISAN_VAULT_KEY")
        if env:
            key = env
        else:
            # Not beside the database. A key in the same directory protects a
            # copied database and nothing else: backups, sync tools and support
            # bundles copy the directory, key included.
            key_dir = Path(os.environ.get("TAPISAN_VAULT_KEY_DIR", Path.home() / ".config" / "tapisan"))
            key_dir.mkdir(parents=True, exist_ok=True, mode=0o700)
            try:
                os.chmod(key_dir, 0o700)
            except OSError:
                pass
            key_file = key_dir / (path.name + ".key")
            if key_file.exists():
                key = key_file.read_bytes()
            else:
                key = secrets.token_bytes(32)
                # Created private.  Writing first and chmod-ing afterwards leaves
                # a window in which the key has whatever the umask allows.
                fd = os.open(key_file, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
                import sys as _sys
                print(f"tapisan: created vault key at {key_file} (mode 0600). It protects "
                      f"a copied database, not a copied directory: back the key up separately, "
                      f"or set TAPISAN_VAULT_KEY.", file=_sys.stderr)
                try:
                    if hasattr(os, "fchmod"):
                        os.fchmod(fd, 0o600)
                    os.write(fd, key)
                finally:
                    os.close(fd)
    if isinstance(key, str):
        key = key.encode("utf-8")
    return hashlib.sha256(key).digest()


_DEFAULT: Vault | None = None
_DEFAULT_LOCK = threading.Lock()


def default_vault() -> Vault:
    """Process-wide vault.

    Set ``TAPISAN_VAULT_DB`` for the encrypted persistent implementation;
    otherwise mappings live only in memory.
    """
    global _DEFAULT
    with _DEFAULT_LOCK:
        if _DEFAULT is None:
            db = os.environ.get("TAPISAN_VAULT_DB")
            _DEFAULT = SqliteVault(db) if db else Vault()
        return _DEFAULT
