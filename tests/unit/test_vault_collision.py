"""One token, one value, in a persistent vault shared across processes.

A token is the shortest digest prefix (4, 6, 8, 12 hex) no other value holds.
"Holds" used to mean "holds in this process's cache".  A second process, or the
same proxy after a restart, then handed a colliding value the token another
value already had, and the file kept two values under one token: `resolve`
returned whichever row SQLite found first.
"""

from __future__ import annotations

import hashlib
import hmac
import itertools
import random
import secrets
import sqlite3
import threading
import time
from concurrent.futures import ThreadPoolExecutor

import pytest

pytest.importorskip("cryptography")

from cryptography.hazmat.primitives.ciphers.aead import AESGCM

from tapisan.anonymizer import SqliteVault, Vault
from tapisan.anonymizer.vault import VaultKeyError

KEY = b"k"
SALT = b"\x02" * 32
SESSION = "s1"


def _colliding_pairs(count: int) -> list[tuple[str, str]]:
    """NRIC-shaped value pairs whose first-choice (4-hex) tokens are identical under SALT."""
    seen: dict[str, str] = {}
    pairs: list[tuple[str, str]] = []
    for n in itertools.count():
        value = f"{900101 + n // 10_000:06d}-14-{n % 10_000:04d}"
        token = Vault(salt=SALT).tokenise("MY_NRIC", value, SESSION)  # a fresh cache: always 4 hex
        if token in seen:
            pairs.append((seen.pop(token), value))
            if len(pairs) == count:
                return pairs
        else:
            seen[token] = value
    raise AssertionError("unreachable")


def _shared_tokens(path) -> int:
    """How many (session, token) pairs name more than one stored value."""
    conn = sqlite3.connect(path)
    try:
        return conn.execute(
            "SELECT COUNT(*) FROM (SELECT 1 FROM mappings GROUP BY session, token HAVING COUNT(*) > 1)"
        ).fetchone()[0]
    finally:
        conn.close()


def _subkey(master: bytes, purpose: str) -> bytes:
    return hmac.new(master, f"tapisan/vault/{purpose}/v2".encode("ascii"), hashlib.sha256).digest()


def _file_with_a_shared_token(path, kept: str, dropped: str) -> str:
    """What tapisan 1.1.0 left behind after a collision: two values stored under one token."""
    master = hashlib.sha256(KEY).digest()
    aes = AESGCM(_subkey(master, "enc"))
    token = Vault(salt=SALT).tokenise("MY_NRIC", kept, SESSION)
    conn = sqlite3.connect(path)
    conn.execute("CREATE TABLE meta (key TEXT PRIMARY KEY, value BLOB NOT NULL)")
    conn.execute(
        "CREATE TABLE mappings (session TEXT NOT NULL, slug TEXT NOT NULL, lookup BLOB NOT NULL,"
        "token TEXT NOT NULL, value BLOB NOT NULL, created REAL NOT NULL,"
        "PRIMARY KEY(session, slug, lookup))"
    )
    conn.execute("CREATE INDEX idx_mappings_token ON mappings(session, token)")
    conn.executemany(
        "INSERT INTO meta(key, value) VALUES(?, ?)",
        [("salt", SALT), ("keycheck", _subkey(master, "check")), ("schema", b"2")],
    )
    for created, value in enumerate((kept, dropped)):
        lookup = hmac.new(
            _subkey(master, "lookup"), f"{SESSION}\x1fMY_NRIC\x1f{value}".encode(), hashlib.sha256
        ).digest()
        nonce = secrets.token_bytes(12)
        blob = nonce + aes.encrypt(nonce, value.encode(), f"{SESSION}\x1fMY_NRIC\x1f{token}".encode())
        conn.execute(
            "INSERT INTO mappings VALUES(?,?,?,?,?,?)", (SESSION, "MY_NRIC", lookup, token, blob, created)
        )
    conn.commit()
    conn.close()
    return token


# --------------------------------------------------------------------------- #
# Two processes, one file
# --------------------------------------------------------------------------- #
def test_two_vaults_on_one_file_never_give_two_values_one_token(tmp_path):
    path = tmp_path / "vault.db"
    [(first, second)] = _colliding_pairs(1)
    one = SqliteVault(path, key=KEY, salt=SALT)
    two = SqliteVault(path, key=KEY, salt=SALT)
    try:
        token_one = one.tokenise("MY_NRIC", first, SESSION)
        token_two = two.tokenise("MY_NRIC", second, SESSION)
    finally:
        one.close()
        two.close()

    assert token_one != token_two
    # Same digest prefix, so the second value was widened rather than handed the first's token.
    assert token_two[:-2].startswith(token_one[:-2])
    assert _shared_tokens(path) == 0

    fresh = SqliteVault(path, key=KEY, salt=SALT)
    assert fresh.resolve(token_one, SESSION) == first
    assert fresh.resolve(token_two, SESSION) == second
    fresh.close()


def test_restarts_never_hand_out_a_token_another_value_holds(tmp_path):
    """300 NRIC-shaped values over 10 openings, with collisions that straddle a restart."""
    path = tmp_path / "vault.db"
    pairs = _colliding_pairs(9)
    batches: list[list[str]] = [[] for _ in range(10)]
    for opening, (first, second) in enumerate(pairs):
        batches[opening].append(first)
        batches[opening + 1].append(second)
    taken = {value for pair in pairs for value in pair}
    rnd = random.Random(7)
    for batch in batches:
        while len(batch) < 30:
            value = f"{rnd.randint(500101, 991231):06d}-{rnd.randint(1, 16):02d}-{rnd.randint(0, 9999):04d}"
            if value not in taken:
                taken.add(value)
                batch.append(value)

    tokens: dict[str, str] = {}
    for batch in batches:
        vault = SqliteVault(path, key=KEY, salt=SALT)
        # Durability is not under test; an fsync per insert made this take seconds.
        vault._conn.execute("PRAGMA synchronous=OFF")
        for value in batch:
            tokens[value] = vault.tokenise("MY_NRIC", value, SESSION)
        vault.close()

    assert len(tokens) == 300
    assert len(set(tokens.values())) == 300
    assert _shared_tokens(path) == 0
    vault = SqliteVault(path, key=KEY, salt=SALT)
    for value, token in tokens.items():
        assert vault.resolve(token, SESSION) == value
        assert vault.tokenise("MY_NRIC", value, SESSION) == token
    vault.close()


def test_a_token_taken_between_check_and_insert_is_retried_without_losing_either_value(
    tmp_path, monkeypatch
):
    path = tmp_path / "vault.db"
    [(first, second)] = _colliding_pairs(1)
    other = SqliteVault(path, key=KEY, salt=SALT)
    mine = SqliteVault(path, key=KEY, salt=SALT)
    raced: list[str] = []
    seal = mine._seal

    def other_process_inserts_first(session_id, slug, token, value):
        # Runs after `mine` found the token free and before it inserts.
        if not raced:
            raced.append(other.tokenise("MY_NRIC", first, session_id))
        return seal(session_id, slug, token, value)

    monkeypatch.setattr(mine, "_seal", other_process_inserts_first)
    try:
        token = mine.tokenise("MY_NRIC", second, SESSION)
    finally:
        other.close()
        mine.close()

    assert raced and raced[0] != token
    assert _shared_tokens(path) == 0
    fresh = SqliteVault(path, key=KEY, salt=SALT)
    assert fresh.resolve(raced[0], SESSION) == first
    assert fresh.resolve(token, SESSION) == second
    assert fresh.stats()["entries"] == 2
    fresh.close()


def test_the_same_value_stored_first_by_another_process_reuses_its_row(tmp_path, monkeypatch):
    path = tmp_path / "vault.db"
    other = SqliteVault(path, key=KEY, salt=SALT)
    mine = SqliteVault(path, key=KEY, salt=SALT)
    raced: list[str] = []
    seal = mine._seal

    def other_process_inserts_first(session_id, slug, token, value):
        if not raced:
            raced.append(other.tokenise("MY_NRIC", value, session_id))
        return seal(session_id, slug, token, value)

    monkeypatch.setattr(mine, "_seal", other_process_inserts_first)
    try:
        token = mine.tokenise("MY_NRIC", "900101-14-5567", SESSION)
        assert token == raced[0]
        assert mine.stats()["entries"] == 1
    finally:
        other.close()
        mine.close()


# --------------------------------------------------------------------------- #
# Threads sharing one vault
# --------------------------------------------------------------------------- #
def _in_thread(results: dict, name: str, call) -> threading.Thread:
    def run():
        results[name] = call()

    thread = threading.Thread(target=run, daemon=True)
    thread.start()
    return thread


def test_no_thread_sees_a_token_before_its_row_is_committed(tmp_path, monkeypatch):
    """A candidate token lost to another process must never have reached anyone.

    The call below is paused after choosing its token and before inserting it.
    Meanwhile another process commits the colliding value under that token, so
    the paused call has to re-choose.  A second thread asking for the same
    value, and a third resolving the candidate, used to be answered from the
    cache with the candidate: the second thread then held a token that the file
    (and so every later resolve) maps to the other value.
    """
    path = tmp_path / "vault.db"
    [(first, second)] = _colliding_pairs(1)
    candidate = Vault(salt=SALT).tokenise("MY_NRIC", second, SESSION)
    other = SqliteVault(path, key=KEY, salt=SALT)  # another process on the same file
    mine = SqliteVault(path, key=KEY, salt=SALT)  # shared by the threads below
    sealing, resume = threading.Event(), threading.Event()
    seal = mine._seal

    def pause_the_first_seal(*args):
        if not sealing.is_set():
            sealing.set()
            assert resume.wait(10)
        return seal(*args)

    monkeypatch.setattr(mine, "_seal", pause_the_first_seal)
    got: dict = {}
    try:
        threads = [_in_thread(got, "paused", lambda: mine.tokenise("MY_NRIC", second, SESSION))]
        assert sealing.wait(10)
        threads.append(_in_thread(got, "same value", lambda: mine.tokenise("MY_NRIC", second, SESSION)))
        threads.append(_in_thread(got, "resolved", lambda: mine.resolve(candidate, SESSION)))
        time.sleep(0.2)  # long enough for a cache hit to come back
        assert other.tokenise("MY_NRIC", first, SESSION) == candidate
        resume.set()
        for thread in threads:
            thread.join(10)
            assert not thread.is_alive()
    finally:
        resume.set()
        other.close()
        mine.close()

    fresh = SqliteVault(path, key=KEY, salt=SALT)
    try:
        assert got["paused"] != candidate, "precondition: the paused call lost its first choice"
        assert got["same value"] == got["paused"]
        assert fresh.resolve(got["paused"], SESSION) == second
        # What the third thread read is what the committed file says.
        assert got["resolved"] == fresh.resolve(candidate, SESSION) == first
        assert _shared_tokens(path) == 0
    finally:
        fresh.close()


def test_every_token_any_thread_receives_resolves_to_its_own_value(tmp_path, monkeypatch):
    """Two vaults on one file, four threads each, racing over colliding values.

    Each pair's values share a first-choice token.  Every thread walks the pairs
    in the same order, one vault taking the first value of each pair and the
    other the second, so the two vaults race to insert the same token while
    their sibling threads ask for the value being inserted.  Whichever vault
    loses re-chooses its token.
    """
    path = tmp_path / "vault.db"
    pairs = _colliding_pairs(6)
    vaults = [SqliteVault(path, key=KEY, salt=SALT) for _ in range(2)]
    for vault in vaults:
        seal = vault._seal

        def slow_seal(*args, _seal=seal):
            time.sleep(0.02)  # widen the window between choosing a token and inserting it
            return _seal(*args)

        monkeypatch.setattr(vault, "_seal", slow_seal)
    start = threading.Barrier(8)

    def worker(which: int, delay: float) -> list[tuple[str, str]]:
        start.wait(10)
        time.sleep(delay)  # siblings arrive while the first thread is between choosing and inserting
        return [(pair[which], vaults[which].tokenise("MY_NRIC", pair[which], SESSION)) for pair in pairs]

    try:
        with ThreadPoolExecutor(max_workers=8) as pool:
            futures = [pool.submit(worker, n % 2, n // 2 * 0.005) for n in range(8)]
            received = [item for future in futures for item in future.result(timeout=30)]
    finally:
        for vault in vaults:
            vault.close()

    assert len(received) == 8 * len(pairs)
    assert _shared_tokens(path) == 0
    fresh = SqliteVault(path, key=KEY, salt=SALT)
    try:
        for value, token in received:
            assert fresh.resolve(token, SESSION) == value
        assert len({token for _value, token in received}) == 2 * len(pairs)
    finally:
        fresh.close()


# --------------------------------------------------------------------------- #
# A write that fails
# --------------------------------------------------------------------------- #
def _reader_holding_a_shared_lock(path) -> sqlite3.Connection:
    """Another process inside a read transaction: our inserts work, our commits do not."""
    reader = sqlite3.connect(path)
    reader.execute("BEGIN")
    assert reader.execute("SELECT COUNT(*) FROM mappings").fetchone() == (0,)
    return reader


def test_a_commit_that_fails_hands_out_no_token_and_leaves_the_vault_usable(tmp_path):
    """INSERT succeeded, COMMIT raised "database is locked".

    The row stayed in an open transaction on the vault's connection; the retry
    found it through its own lookup and returned its token, which no other
    connection could resolve.
    """
    path = tmp_path / "vault.db"
    value = "900101-14-5567"
    candidate = Vault(salt=SALT).tokenise("MY_NRIC", value, SESSION)
    vault = SqliteVault(path, key=KEY, salt=SALT)
    vault._conn.execute("PRAGMA busy_timeout=0")
    reader = _reader_holding_a_shared_lock(path)
    try:
        with pytest.raises(sqlite3.OperationalError, match="locked"):
            vault.tokenise("MY_NRIC", value, SESSION)
        assert not vault._conn.in_transaction
        # The retry must not find the first call's uncommitted row.
        with pytest.raises(sqlite3.OperationalError, match="locked"):
            vault.tokenise("MY_NRIC", value, SESSION)
        assert not vault._conn.in_transaction
        assert vault.resolve(candidate, SESSION) is None
        assert reader.execute("SELECT COUNT(*) FROM mappings").fetchone() == (0,)
    finally:
        reader.rollback()
        reader.close()

    fresh = SqliteVault(path, key=KEY, salt=SALT)
    try:
        assert fresh.resolve(candidate, SESSION) is None
    finally:
        fresh.close()
    try:
        token = vault.tokenise("MY_NRIC", value, SESSION)  # usable once the lock is gone
    finally:
        vault.close()
    assert token == candidate
    fresh = SqliteVault(path, key=KEY, salt=SALT)
    try:
        assert fresh.resolve(token, SESSION) == value
        assert fresh.stats()["entries"] == 1
    finally:
        fresh.close()


def _leave_a_row_uncommitted(vault: SqliteVault, value: str, session: str = SESSION) -> str:
    """An open transaction on the vault's connection holding a row for ``value``, as any failed write could."""
    token = Vault(salt=SALT).tokenise("MY_NRIC", value, session)
    vault._conn.execute(
        "INSERT INTO mappings(session, slug, lookup, token, value, created) VALUES(?,?,?,?,?,0)",
        (session, "MY_NRIC", vault._lookup(session, "MY_NRIC", value), token,
         vault._seal(session, "MY_NRIC", token, value)),
    )
    assert vault._conn.in_transaction
    return token


def test_tokenise_does_not_read_through_a_transaction_left_open(tmp_path):
    path = tmp_path / "vault.db"
    value = "900101-14-5567"
    vault = SqliteVault(path, key=KEY, salt=SALT)
    try:
        _leave_a_row_uncommitted(vault, value)
        token = vault.tokenise("MY_NRIC", value, SESSION)
        assert not vault._conn.in_transaction
    finally:
        vault.close()
    fresh = SqliteVault(path, key=KEY, salt=SALT)
    try:
        assert fresh.resolve(token, SESSION) == value
    finally:
        fresh.close()


def test_resolve_does_not_read_through_a_transaction_left_open(tmp_path):
    vault = SqliteVault(tmp_path / "vault.db", key=KEY, salt=SALT)
    try:
        pending = _leave_a_row_uncommitted(vault, "900101-14-5567")
        assert vault.resolve(pending, SESSION) is None
        assert not vault._conn.in_transaction
        assert vault.stats()["entries"] == 0
    finally:
        vault.close()


def test_a_clear_that_fails_leaves_no_delete_pending(tmp_path):
    """The same failed commit in clear(): the delete stayed pending, and so did its lock."""
    path = tmp_path / "vault.db"
    vault = SqliteVault(path, key=KEY, salt=SALT)
    token = vault.tokenise("MY_NRIC", "900101-14-5567", SESSION)
    vault._conn.execute("PRAGMA busy_timeout=0")
    reader = sqlite3.connect(path)
    reader.execute("BEGIN")
    reader.execute("SELECT COUNT(*) FROM mappings").fetchone()
    try:
        with pytest.raises(sqlite3.OperationalError, match="locked"):
            vault.clear(SESSION)
        assert not vault._conn.in_transaction
        assert vault.stats()["entries"] == 1
        assert vault.resolve(token, SESSION) == "900101-14-5567"
    finally:
        reader.rollback()
        reader.close()
        vault.close()


def test_clear_does_not_commit_a_transaction_left_open(tmp_path):
    """clear("different") committed whatever the connection still had open: another session's pending row."""
    path = tmp_path / "vault.db"
    vault = SqliteVault(path, key=KEY, salt=SALT)
    other = sqlite3.connect(path)
    try:
        kept = vault.tokenise("MY_NRIC", "900101-14-5567", "kept")
        cleared = vault.tokenise("MY_NRIC", "880202-10-1234", "different")
        pending = _leave_a_row_uncommitted(vault, "770303-08-4321", session="pending")
        vault.clear("different")
        assert not vault._conn.in_transaction
        assert other.execute("SELECT session FROM mappings").fetchall() == [("kept",)]
        assert vault.resolve(pending, "pending") is None
        assert vault.resolve(cleared, "different") is None
        assert vault.resolve(kept, "kept") == "900101-14-5567"
        vault.clear()
        assert other.execute("SELECT COUNT(*) FROM mappings").fetchone() == (0,)
    finally:
        other.close()
        vault.close()
    fresh = SqliteVault(path, key=KEY, salt=SALT)
    try:
        assert fresh.resolve(pending, "pending") is None
        assert fresh.stats()["entries"] == 0
    finally:
        fresh.close()


# --------------------------------------------------------------------------- #
# Files that already hold two values under one token
# --------------------------------------------------------------------------- #
def test_a_file_with_two_values_under_one_token_is_repaired_on_open(tmp_path):
    path = tmp_path / "vault.db"
    [(kept, dropped)] = _colliding_pairs(1)
    token = _file_with_a_shared_token(path, kept, dropped)
    assert _shared_tokens(path) == 1, "precondition"

    vault = SqliteVault(path, key=KEY)
    try:
        assert vault.deduplicated == 1
        assert vault.stats()["entries"] == 1
        assert vault.stats()["schema"] == 3
        assert _shared_tokens(path) == 0
        # The oldest row survives: the value a fresh 1.1.0 process already resolved to.
        assert vault.resolve(token, SESSION) == kept
        assert vault.tokenise("MY_NRIC", kept, SESSION) == token
        renewed = vault.tokenise("MY_NRIC", dropped, SESSION)
        assert renewed != token
        assert vault.resolve(renewed, SESSION) == dropped
    finally:
        vault.close()

    again = SqliteVault(path, key=KEY)
    assert again.deduplicated == 0
    again.close()


def test_a_wrong_key_does_not_repair_anything(tmp_path):
    path = tmp_path / "vault.db"
    [(kept, dropped)] = _colliding_pairs(1)
    _file_with_a_shared_token(path, kept, dropped)
    before = path.read_bytes()
    with pytest.raises(VaultKeyError):
        SqliteVault(path, key=b"not-the-key")
    assert path.read_bytes() == before


def test_cli_migrate_reports_the_repair(tmp_path, monkeypatch, capsys):
    from tapisan.cli import main

    monkeypatch.setenv("TAPISAN_VAULT_KEY", KEY.decode())
    path = tmp_path / "vault.db"
    [(kept, dropped)] = _colliding_pairs(1)
    _file_with_a_shared_token(path, kept, dropped)

    assert main(["vault", "migrate", str(path)]) == 0
    out = capsys.readouterr().out
    assert "removed 1 mapping(s)" in out
    assert "nothing to do" not in out
    assert main(["vault", "migrate", str(path)]) == 0
    assert "nothing to do" in capsys.readouterr().out
