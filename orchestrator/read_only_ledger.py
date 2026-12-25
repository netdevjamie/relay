"""Opening the ledger to read it, never to write it.

The first choice is SQLite's own read-only mode (mode=ro), which refuses
every write. A ledger in WAL mode keeps relay.db-wal and relay.db-shm
beside it while it is open, and some SQLite builds (uv's CPython 3.13,
for one) remove both when their last connection closes. macOS's own
SQLite (3.51.0) then cannot open the ledger read-only at all: its first
statement fails with SQLITE_CANTOPEN, because a read-only connection may
not make the side files again.

For that case only, the ledger is opened read-write with
PRAGMA query_only = ON and an authorizer, both in place before anything
is read. SQLite may then make the two side files, empty. query_only
refuses the statements that change the ledger's content, and the
authorizer lets through only reads: it also refuses what query_only lets
pass, such as PRAGMA journal_mode = DELETE (which would take the ledger
out of WAL mode), PRAGMA wal_checkpoint and ATTACH. On Python 3.12 and
later it is also told not to checkpoint when it closes: a read-write
connection that is the last to close would otherwise fold the writes other
commands finished meanwhile from relay.db-wal into relay.db (on 3.11 it
still may; what the ledger holds is the same either way). mode=rw never
creates a missing ledger. A ledger whose header does not say WAL, and
every other error, is refused as before.

This module is standard library only: the installer uses it on the
system Python, where Relay's dependencies are not installed.
"""

from __future__ import annotations

import shutil
import sqlite3
import tempfile
import urllib.parse
from pathlib import Path

SQLITE_HEADER = b"SQLite format 3\x00"
# Bytes 18 and 19 of a database file are its write and read format
# versions; both are 2 for a database in WAL mode.
WAL_FORMAT = b"\x02\x02"
# What the fallback connection may do: read, and run transactions over
# its reads. A pragma may only be read, and not these, which write.
READ_ACTIONS = frozenset({sqlite3.SQLITE_SELECT, sqlite3.SQLITE_READ, sqlite3.SQLITE_FUNCTION,
                          sqlite3.SQLITE_RECURSIVE, sqlite3.SQLITE_TRANSACTION,
                          sqlite3.SQLITE_SAVEPOINT})
WRITING_PRAGMAS = frozenset({"wal_checkpoint", "optimize", "incremental_vacuum"})


def open_read_only(ledger: Path) -> sqlite3.Connection:
    """A connection to an existing ledger that never writes it. Raises
    sqlite3.Error when the ledger cannot be opened or read."""
    address = f"file:{urllib.parse.quote(str(ledger))}"
    try:
        return _opened(f"{address}?mode=ro", guarded=False)
    except sqlite3.Error as error:
        if not (_cannot_open(error) and is_wal_ledger(ledger)):
            raise
    return _opened(f"{address}?mode=rw", guarded=True)


def integrity_with_wal(ledger: Path) -> str | None:
    """PRAGMA integrity_check on the ledger as SQLite reads it, with the
    writes still in relay.db-wal, or None when that says nothing more than
    the main file does or cannot be read. The main file and the WAL are
    never changed.

    While a checkpoint copies those writes into the main file, or after one
    was cut short, the main file alone is torn but the ledger is whole.
    relay.db-shm says which way to read it. When it is there, a process may
    be writing, and a mode=ro connection reads under SQLite's locks, also
    when a checkpoint has just emptied the WAL. When it
    is not, nobody has the ledger open, and SQLite would have to recover it
    in place, so a private copy is recovered and checked instead."""
    wal, shared = (ledger.with_name(ledger.name + suffix) for suffix in ("-wal", "-shm"))
    try:
        if shared.exists():
            return _integrity(f"file:{urllib.parse.quote(str(ledger))}?mode=ro")
        if not is_wal_ledger(ledger) or wal.stat().st_size == 0:
            return None
        with tempfile.TemporaryDirectory(prefix="relay-ledger-check-") as folder:
            copy = Path(folder) / "ledger.db"
            shutil.copyfile(ledger, copy)
            shutil.copyfile(wal, copy.with_name(copy.name + "-wal"))
            return _integrity(f"file:{urllib.parse.quote(str(copy))}?mode=rw")
    except (OSError, sqlite3.Error):
        return None


def _integrity(address: str) -> str:
    connection = _opened(address, guarded=False)
    try:
        _never_checkpoint_on_close(connection)
        return health(connection)
    finally:
        connection.close()


def health(connection: sqlite3.Connection) -> str:
    """"ok", or what is wrong with the database as this connection reads
    it. integrity_check alone passes some impossible freelist counts."""
    result = connection.execute("PRAGMA integrity_check").fetchone()[0]
    if result == "ok":
        free_pages = connection.execute("PRAGMA freelist_count").fetchone()[0]
        total_pages = connection.execute("PRAGMA page_count").fetchone()[0]
        if free_pages > total_pages:
            return "freelist count exceeds the database page count"
    return result


def _never_checkpoint_on_close(connection: sqlite3.Connection) -> None:
    if hasattr(connection, "setconfig"):  # Python 3.12 and later
        connection.setconfig(sqlite3.SQLITE_DBCONFIG_NO_CKPT_ON_CLOSE, True)


def is_wal_ledger(ledger: Path) -> bool:
    """True when the file's header says it is a SQLite database in WAL mode."""
    try:
        with open(ledger, "rb") as file:
            header = file.read(20)
    except OSError:
        return False
    return header[:16] == SQLITE_HEADER and header[18:20] == WAL_FORMAT


def only_reads(action: int, first: str | None, second: str | None, *_names) -> int:
    """The fallback connection's authorizer (sqlite3 set_authorizer)."""
    if action in READ_ACTIONS:
        return sqlite3.SQLITE_OK
    if action == sqlite3.SQLITE_PRAGMA and second is None and (first or "").lower() not in WRITING_PRAGMAS:
        return sqlite3.SQLITE_OK
    return sqlite3.SQLITE_DENY


def _cannot_open(error: sqlite3.Error) -> bool:
    code = getattr(error, "sqlite_errorcode", None)
    return isinstance(code, int) and code & 0xFF == sqlite3.SQLITE_CANTOPEN


def _opened(address: str, guarded: bool) -> sqlite3.Connection:
    """Connect and read the schema, so a connection SQLite cannot use
    fails here and not at the caller's first statement. A guarded
    connection gets query_only and the authorizer first."""
    connection = sqlite3.connect(address, uri=True, timeout=30)
    try:
        if guarded:
            connection.execute("PRAGMA query_only = ON")
            connection.set_authorizer(only_reads)
            _never_checkpoint_on_close(connection)
        connection.execute("SELECT count(*) FROM sqlite_master").fetchone()
    except BaseException:
        connection.close()
        raise
    return connection
