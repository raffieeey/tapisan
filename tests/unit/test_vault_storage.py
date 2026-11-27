"""SqliteVault at rest.

The persistent vault used to keep the normalised original in its lookup column,
so the "encrypted" file could be read with `strings`.  These tests read the raw
bytes on disk, because that is what an attacker with a copy of the file sees.
"""

from __future__ import annotations

import hashlib
import os
import secrets
import sqlite3
import stat

import pytest

pytest.importorskip("cryptography")

from cryptography.hazmat.primitives.ciphers.aead import AESGCM

from tapisan.anonymizer import SqliteVault, Vault
from tapisan.anonymizer.vault import _slug

VALUES = [
    ("MY_NRIC", "900101-14-5567"),
    ("PERSON", "Ahmad bin Ali"),
    ("EMAIL_ADDRESS", "ahmad.ali@example.my"),
]
LEGACY_SALT = b"\x01" * 32


def _disk_bytes(path) -> bytes:
    """Everything SQLite left next to the database, minus the key file."""
    blob = b""
    for item in sorted(path.parent.glob(path.name + "*")):
        if item.name.endswith(".key"):
            continue
        blob += item.read_bytes()
    return blob


def _assert_no_plaintext(path) -> None:
    blob = _disk_bytes(path)
    for _entity, value in VALUES:
        assert value.encode("utf-8") not in blob, f"{value!r} is readable in {path.name}"


def _columns(path) -> set[str]:
    conn = sqlite3.connect(path)
    try:
        return {row[1] for row in conn.execute("PRAGMA table_info(mappings)")}
    finally:
        conn.close()


def _legacy_vault(path, key: bytes) -> list[str]:
    """Write a file byte-compatible with what tapisan 1.0.0 produced."""
    master = hashlib.sha256(key).digest()
    reference = Vault(salt=LEGACY_SALT)
    conn = sqlite3.connect(path)
    conn.execute("CREATE TABLE meta (key TEXT PRIMARY KEY, value BLOB NOT NULL)")
    conn.execute(
        "CREATE TABLE mappings (session TEXT NOT NULL, slug TEXT NOT NULL, norm TEXT NOT NULL,"
        "token TEXT NOT NULL, value BLOB NOT NULL, created REAL NOT NULL,"
        "PRIMARY KEY(session, slug, norm))"
    )
    conn.execute("CREATE INDEX idx_mappings_token ON mappings(session, token)")
    conn.execute("INSERT INTO meta(key, value) VALUES('salt', ?)", (LEGACY_SALT,))
    tokens = []
    for entity, value in VALUES:
        token = reference.tokenise(entity, value, "s1")
        nonce = secrets.token_bytes(12)
        blob = nonce + AESGCM(master).encrypt(nonce, value.encode("utf-8"), None)
        conn.execute(
            "INSERT INTO mappings VALUES(?,?,?,?,?,0)", ("s1", _slug(entity), value, token, blob)
        )
        tokens.append(token)
    conn.commit()
    conn.close()
    return tokens


def test_vault_file_holds_no_plaintext(tmp_path):
    path = tmp_path / "vault.db"
    vault = SqliteVault(path, key=b"k")
    for entity, value in VALUES:
        vault.tokenise(entity, value, "s1")
    vault.close()
    _assert_no_plaintext(path)


def test_lookup_column_is_a_keyed_digest(tmp_path):
    path = tmp_path / "vault.db"
    vault = SqliteVault(path, key=b"k")
    vault.tokenise("MY_NRIC", "900101-14-5567", "s1")
    vault.close()

    assert "norm" not in _columns(path)
    conn = sqlite3.connect(path)
    lookup = bytes(conn.execute("SELECT lookup FROM mappings").fetchone()[0])
    conn.close()
    assert len(lookup) == 32
    # An NRIC has roughly 10^9 plausible values: an unkeyed hash is a lookup table.
    assert lookup != hashlib.sha256(b"900101-14-5567").digest()


def test_lookup_digest_differs_per_key_and_per_session(tmp_path):
    digests = set()
    for name, key, session in (("a", b"key-a", "s1"), ("b", b"key-a", "s2"), ("c", b"key-b", "s1")):
        path = tmp_path / f"{name}.db"
        vault = SqliteVault(path, key=key, salt=LEGACY_SALT)
        vault.tokenise("MY_NRIC", "900101-14-5567", session)
        vault.close()
        conn = sqlite3.connect(path)
        digests.add(bytes(conn.execute("SELECT lookup FROM mappings").fetchone()[0]))
        conn.close()
    assert len(digests) == 3


def test_legacy_file_is_migrated_and_scrubbed(tmp_path):
    path = tmp_path / "vault.db"
    tokens = _legacy_vault(path, b"k")
    assert b"900101-14-5567" in path.read_bytes(), "precondition: the 1.0.0 format leaks"

    vault = SqliteVault(path, key=b"k")
    for (entity, value), token in zip(VALUES, tokens):
        assert vault.resolve(token, "s1") == value
        assert vault.tokenise(entity, value, "s1") == token
    assert vault.stats()["entries"] == len(VALUES)
    vault.close()

    assert "norm" not in _columns(path)
    _assert_no_plaintext(path)

    # A second open is a no-op, not a second migration.
    again = SqliteVault(path, key=b"k")
    assert again.resolve(tokens[0], "s1") == VALUES[0][1]
    again.close()


def test_wrong_key_refuses_to_migrate_and_leaves_the_file_untouched(tmp_path):
    from tapisan.anonymizer.vault import VaultKeyError

    path = tmp_path / "vault.db"
    _legacy_vault(path, b"k")
    before = path.read_bytes()
    with pytest.raises(VaultKeyError):
        SqliteVault(path, key=b"not-the-key")
    assert path.read_bytes() == before


def test_wrong_key_on_the_current_format_is_rejected(tmp_path):
    from tapisan.anonymizer.vault import VaultKeyError

    path = tmp_path / "vault.db"
    vault = SqliteVault(path, key=b"k")
    vault.tokenise("MY_NRIC", "900101-14-5567", "s1")
    vault.close()
    with pytest.raises(VaultKeyError):
        SqliteVault(path, key=b"not-the-key")


def test_row_copied_into_another_session_does_not_decrypt(tmp_path):
    path = tmp_path / "vault.db"
    vault = SqliteVault(path, key=b"k")
    token = vault.tokenise("MY_NRIC", "900101-14-5567", "s1")
    vault.close()

    conn = sqlite3.connect(path)
    conn.execute("UPDATE mappings SET session='s2'")
    conn.commit()
    conn.close()

    reopened = SqliteVault(path, key=b"k")
    assert reopened.resolve(token, "s2") is None
    reopened.close()


def test_generated_key_file_is_never_world_readable(tmp_path, monkeypatch):
    """The key used to be written with the process umask and chmod-ed afterwards."""
    monkeypatch.delenv("TAPISAN_VAULT_KEY", raising=False)
    monkeypatch.setenv("TAPISAN_VAULT_KEY_DIR", str(tmp_path / "keys"))
    real_chmod = os.chmod
    monkeypatch.setattr(
        os, "chmod", lambda p, mode: None if str(p).endswith(".key") else real_chmod(p, mode)
    )
    previous = os.umask(0)
    try:
        vault = SqliteVault(tmp_path / "vault.db")
        vault.close()
    finally:
        os.umask(previous)
    key_file = tmp_path / "keys" / "vault.db.key"
    assert key_file.exists()
    # The key is never created beside the database: a copied directory would
    # otherwise carry both halves.
    assert not (tmp_path / "vault.db.key").exists()
    mode = stat.S_IMODE(key_file.stat().st_mode)
    assert mode == 0o600


# --------------------------------------------------------------------------- #
# `tapisan vault`: the migration path an operator actually runs
# --------------------------------------------------------------------------- #
def test_cli_status_reports_a_legacy_file_without_changing_it(tmp_path, monkeypatch, capsys):
    from tapisan.cli import main

    monkeypatch.setenv("TAPISAN_VAULT_KEY", "k")
    path = tmp_path / "vault.db"
    _legacy_vault(path, b"k")
    before = path.read_bytes()

    assert main(["vault", "status", str(path)]) == 1
    assert "plaintext" in capsys.readouterr().out
    assert path.read_bytes() == before


def test_cli_migrate_converts_a_legacy_file(tmp_path, monkeypatch, capsys):
    from tapisan.cli import main

    monkeypatch.setenv("TAPISAN_VAULT_KEY", "k")
    path = tmp_path / "vault.db"
    _legacy_vault(path, b"k")

    assert main(["vault", "migrate", str(path)]) == 0
    assert "migrated 3" in capsys.readouterr().out
    _assert_no_plaintext(path)
    assert main(["vault", "status", str(path)]) == 0


def test_cli_migrate_without_a_key_changes_nothing(tmp_path, monkeypatch, capsys):
    from tapisan.cli import main

    monkeypatch.delenv("TAPISAN_VAULT_KEY", raising=False)
    path = tmp_path / "vault.db"
    _legacy_vault(path, b"k")
    before = path.read_bytes()

    assert main(["vault", "migrate", str(path)]) == 2
    assert path.read_bytes() == before
    assert not (tmp_path / "vault.db.key").exists(), "must not invent a key for someone else's file"
