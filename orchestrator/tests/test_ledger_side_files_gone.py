"""Reading the ledger after another SQLite has removed its side files.

A ledger in WAL mode keeps relay.db-wal and relay.db-shm beside it while
it is open. Some SQLite builds remove both when their last connection
closes (uv's CPython 3.13, SQLite 3.53.1, which the owner's in-place
install runs on). Others, macOS's own SQLite 3.51.0 among them, then
cannot open the ledger with mode=ro at all: "unable to open database
file". Relay's read-only readers (rollback's check of the ledger version,
`relay versions`, retention's look at what is in use, and the read API)
must still read such a ledger, and still never write it.

Where the test interpreter's SQLite opens such a ledger read-only anyway,
the tests named "...when_sqlite_cannot_open_it_read_only" stand a
refusing read-only open in for that build, so the fallback is checked on
every machine. Every ledger here is built in a temp folder.
"""

import json
import sqlite3
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

import db
import install
import running
from settings import VALID_PHASES, VALID_STATUSES, VALID_VERDICTS
from tests.install_fixtures import Sandbox, fake_dependencies, make_source

SIDE_FILES = ("-wal", "-shm")


@pytest.fixture(autouse=True)
def enums():
    db.configure(VALID_PHASES, VALID_VERDICTS, VALID_STATUSES)


def side_files_gone(ledger: Path) -> None:
    """Leave the ledger as a SQLite that removes -wal and -shm on its last
    close leaves it: every write checkpointed into relay.db, then both
    side files gone."""
    connection = sqlite3.connect(str(ledger))
    connection.execute("PRAGMA wal_checkpoint(TRUNCATE)")
    connection.close()
    for suffix in SIDE_FILES:
        Path(f"{ledger}{suffix}").unlink(missing_ok=True)


def wal_ledger(folder: Path) -> Path:
    """A healthy current ledger holding one task, with its side files gone."""
    ledger = folder / "relay.db"
    connection = db.init_database(ledger)
    connection.execute("INSERT INTO tasks (task_id, created, updated, status, current_phase) "
                       "VALUES ('kept-task', 'then', 'then', 'in_progress', 'builder')")
    connection.commit()
    connection.close()
    side_files_gone(ledger)
    return ledger


def task_ids(ledger: Path) -> list[str]:
    connection = sqlite3.connect(f"file:{ledger}?mode=ro&immutable=1", uri=True)
    try:
        return [row[0] for row in connection.execute("SELECT task_id FROM tasks")]
    finally:
        connection.close()


class RefusingReadOnlyOpens:
    """Stands in for a SQLite build that cannot open a WAL ledger with
    mode=ro while its side files are gone: such a connection opens, and
    its first statement fails with SQLITE_CANTOPEN, as macOS's 3.51.0 does.
    The corruption probe (immutable=1) and read-write opens are real.
    `error_code` picks another error for the tests that it must not be
    taken for this one."""

    def __init__(self, monkeypatch, error_code: int = sqlite3.SQLITE_CANTOPEN):
        self.opened: list[str] = []
        self._real_connect = sqlite3.connect
        self._error_code = error_code
        monkeypatch.setattr(sqlite3, "connect", self.connect)

    def connect(self, database, *arguments, **keywords):
        self.opened.append(str(database))
        name = str(database)
        if "mode=ro" in name and "immutable=1" not in name:
            keywords["factory"] = self._refusing_connection()
        return self._real_connect(database, *arguments, **keywords)

    def _refusing_connection(self):
        error_code = self._error_code

        class Refusing(sqlite3.Connection):
            def execute(self, *arguments, **keywords):
                error = sqlite3.OperationalError("unable to open database file")
                error.sqlite_errorcode = error_code
                raise error

        return Refusing

    def writable_opens(self) -> list[str]:
        return [name for name in self.opened if "mode=ro" not in name]


# ---------------------------------------------------------------------------
# The owner's commands, on a versioned home (the Tester's finding 1)
# ---------------------------------------------------------------------------

@pytest.fixture
def box(tmp_path) -> Sandbox:
    sandbox = Sandbox(tmp_path)
    sandbox.write_config()
    return sandbox


def test_rollback_versions_and_list_json_read_a_ledger_whose_side_files_are_gone(box, tmp_path):
    version_a = box.installed(make_source(tmp_path, "a"))
    version_b = box.installed(make_source(tmp_path, "b"))
    ledger = box.make_ledger()

    side_files_gone(ledger)
    shown = box.relay("versions")
    assert shown.returncode == 0, shown.stdout + shown.stderr
    assert "could not be read" not in shown.stdout and "cannot be told" not in shown.stdout
    assert f"Ledger: version {db.LEDGER_VERSION}" in shown.stdout

    side_files_gone(ledger)
    listed = box.relay("list", "--json")
    assert json.loads(listed.stdout)["ok"] is True, listed.stdout

    side_files_gone(ledger)
    rolled_back = box.relay("rollback")
    assert rolled_back.returncode == 0, rolled_back.stdout + rolled_back.stderr
    assert f"Live: {version_b} -> {version_a}." in rolled_back.stdout
    assert box.live() == version_a


class Clock:
    def __init__(self):
        self.now = datetime.now(timezone.utc) - timedelta(minutes=30)

    def __call__(self) -> datetime:
        self.now += timedelta(minutes=1)
        return self.now


def test_retention_removes_a_surplus_version_when_the_ledgers_side_files_are_gone(box, tmp_path, monkeypatch):
    monkeypatch.setattr(install, "make_dependencies", fake_dependencies)
    source = make_source(tmp_path, "checkout")
    clock = Clock()
    ledger = box.make_ledger()
    installed = []
    for _ in range(4):
        side_files_gone(ledger)
        lines = []
        assert install.install(source, box.relay_home, box.home, out=lines.append, clock=clock) == 0, lines
        installed.append(box.live())
    assert not [line for line in lines if line.startswith("Removed no old version")], lines
    assert f"Removed {installed[0]}." in lines
    assert box.kept() == installed[1:]


# ---------------------------------------------------------------------------
# The readers themselves
# ---------------------------------------------------------------------------

def test_the_read_only_readers_read_a_ledger_whose_side_files_are_gone(tmp_path):
    ledger = wal_ledger(tmp_path)
    assert install.ledger_version_on_disk(ledger) == db.latest_ledger_version()

    side_files_gone(ledger)
    connection = db.connect_existing(ledger, read_only=True)
    try:
        assert [row[0] for row in connection.execute("SELECT task_id FROM tasks")] == ["kept-task"]
    finally:
        connection.close()

    side_files_gone(ledger)
    in_use = running.versions_in_use(tmp_path, ledger, tmp_path / "tasks", datetime.now(timezone.utc))
    assert in_use.cannot_tell is None


def test_when_sqlite_cannot_open_it_read_only_the_readers_fall_back_and_read_it(tmp_path, monkeypatch):
    ledger = wal_ledger(tmp_path)
    opens = RefusingReadOnlyOpens(monkeypatch)
    assert install.ledger_version_on_disk(ledger) == db.latest_ledger_version()
    in_use = running.versions_in_use(tmp_path, ledger, tmp_path / "tasks", datetime.now(timezone.utc))
    assert in_use.cannot_tell is None
    connection = db.connect_existing(ledger, read_only=True)
    try:
        assert [row[0] for row in connection.execute("SELECT task_id FROM tasks")] == ["kept-task"]
        assert connection.execute("PRAGMA query_only").fetchone()[0] == 1
    finally:
        connection.close()
    assert opens.writable_opens(), "no reader fell back, so the stand-in refused nothing"


@pytest.mark.parametrize("write", [
    "INSERT INTO tasks (task_id, created, updated, status, current_phase) "
    "VALUES ('forged', 'now', 'now', 'in_progress', 'builder')",
    "DELETE FROM tasks",
    "CREATE TABLE intruder (x)",
    "PRAGMA user_version = 99",
    "PRAGMA journal_mode = DELETE",
    "PRAGMA wal_checkpoint",
    "PRAGMA query_only = OFF",
    "ATTACH DATABASE '{folder}/other.db' AS other",
    "REINDEX",
], ids=["insert", "delete", "create-table", "user-version", "journal-mode", "checkpoint", "query-only-off",
        "attach", "reindex"])
def test_when_sqlite_cannot_open_it_read_only_the_fallback_refuses_every_write(tmp_path, monkeypatch, write):
    ledger = wal_ledger(tmp_path)
    RefusingReadOnlyOpens(monkeypatch)
    connection = db.connect_existing(ledger, read_only=True)
    try:
        with pytest.raises(sqlite3.DatabaseError):
            connection.execute(write.replace("{folder}", str(tmp_path)))
            connection.commit()
    finally:
        connection.close()
    monkeypatch.undo()
    assert {path.name for path in tmp_path.iterdir()} <= {"relay.db", "relay.db-wal", "relay.db-shm"}
    assert task_ids(ledger) == ["kept-task"]
    checker = sqlite3.connect(f"file:{ledger}?mode=ro&immutable=1", uri=True)
    try:
        assert checker.execute("PRAGMA user_version").fetchone()[0] == db.latest_ledger_version()
        assert checker.execute("SELECT name FROM sqlite_master WHERE name = 'intruder'").fetchone() is None
    finally:
        checker.close()
    assert ledger.read_bytes()[18:20] == b"\x02\x02", "the ledger left WAL mode"


def test_when_sqlite_cannot_open_it_read_only_the_fallback_closing_last_leaves_others_writes_in_the_wal(
        tmp_path, monkeypatch):
    """A writer commits while the fallback connection is open and closes
    first. The fallback's own close must not fold that write into
    relay.db: on Python 3.12 and later relay.db's bytes stay as they were
    and the write waits in relay.db-wal. On 3.11, which cannot ask SQLite
    for that, only what the ledger holds is checked."""
    ledger = wal_ledger(tmp_path)
    before = ledger.read_bytes()
    RefusingReadOnlyOpens(monkeypatch)
    reader = db.connect_existing(ledger, read_only=True)
    monkeypatch.undo()
    writer = sqlite3.connect(str(ledger))
    writer.execute("INSERT INTO tasks (task_id, created, updated, status, current_phase) "
                   "VALUES ('written-meanwhile', 'now', 'now', 'in_progress', 'builder')")
    writer.commit()
    writer.close()
    reader.close()
    if hasattr(sqlite3.Connection, "setconfig"):
        assert ledger.read_bytes() == before
    reopened = sqlite3.connect(str(ledger))
    try:
        assert sorted(row[0] for row in reopened.execute("SELECT task_id FROM tasks")) == [
            "kept-task", "written-meanwhile"]
    finally:
        reopened.close()


def test_when_sqlite_cannot_open_it_read_only_a_missing_ledger_is_never_created(tmp_path, monkeypatch):
    RefusingReadOnlyOpens(monkeypatch)
    ledger = tmp_path / "relay.db"
    with pytest.raises(sqlite3.Error):
        install.ledger_version_on_disk(ledger)
    assert list(tmp_path.iterdir()) == []


def test_a_ledger_not_in_wal_mode_is_never_opened_writable_to_read_it(tmp_path, monkeypatch):
    ledger = tmp_path / "relay.db"
    connection = sqlite3.connect(str(ledger))
    connection.execute("CREATE TABLE tasks (task_id TEXT)")
    connection.commit()
    connection.close()
    before = ledger.read_bytes()
    opens = RefusingReadOnlyOpens(monkeypatch)
    with pytest.raises(sqlite3.Error):
        install.ledger_version_on_disk(ledger)
    assert opens.writable_opens() == []
    assert ledger.read_bytes() == before


@pytest.mark.parametrize("error_code", [sqlite3.SQLITE_BUSY, sqlite3.SQLITE_IOERR, sqlite3.SQLITE_CORRUPT,
                                        sqlite3.SQLITE_NOTADB])
def test_another_sqlite_error_is_never_taken_for_missing_side_files(tmp_path, monkeypatch, error_code):
    ledger = wal_ledger(tmp_path)
    opens = RefusingReadOnlyOpens(monkeypatch, error_code=error_code)
    with pytest.raises(sqlite3.Error):
        install.ledger_version_on_disk(ledger)
    assert opens.writable_opens() == []


# ---------------------------------------------------------------------------
# What it was not written for: files that only look like a WAL ledger
# ---------------------------------------------------------------------------

WAL_HEADER = b"SQLite format 3\x00" + b"\x10\x00" + b"\x02\x02"


@pytest.mark.parametrize("content", [
    b"",                                       # empty
    WAL_HEADER[:10],                           # cut short inside the header
    WAL_HEADER,                                # a WAL header and nothing after it
    WAL_HEADER + b"\xff" * 4076,               # a forged header over garbage
    b"not a database at all " * 200,           # the wrong type of file
    b"SQLite format 3\x00" + b"\x10\x00" + b"\x01\x01" + b"\x00" * 4076,  # rollback mode, zeroed
], ids=["empty", "cut-short", "header-only", "forged-header", "not-sqlite", "rollback-zeroed"])
def test_a_file_that_is_not_a_readable_wal_ledger_is_refused_and_left_as_it_was(tmp_path, monkeypatch, content):
    ledger = tmp_path / "relay.db"
    ledger.write_bytes(content)
    RefusingReadOnlyOpens(monkeypatch)
    with pytest.raises(sqlite3.Error):
        install.ledger_version_on_disk(ledger)
    assert ledger.read_bytes() == content


def test_a_folder_where_the_ledger_should_be_is_refused(tmp_path, monkeypatch):
    ledger = tmp_path / "relay.db"
    ledger.mkdir()
    RefusingReadOnlyOpens(monkeypatch)
    with pytest.raises(sqlite3.Error):
        install.ledger_version_on_disk(ledger)
    assert ledger.is_dir() and list(ledger.iterdir()) == []


# ---------------------------------------------------------------------------
# The refusal names the real cause
# ---------------------------------------------------------------------------

def test_a_read_only_refusal_in_a_folder_this_user_can_write_does_not_blame_its_permissions(tmp_path, monkeypatch):
    ledger = wal_ledger(tmp_path)

    def cannot_open(*arguments, **keywords):
        error = sqlite3.OperationalError("unable to open database file")
        error.sqlite_errorcode = sqlite3.SQLITE_CANTOPEN
        raise error

    real_connect = sqlite3.connect
    monkeypatch.setattr(sqlite3, "connect", lambda database, *arguments, **keywords: (
        real_connect(database, *arguments, **keywords) if "immutable=1" in str(database)
        else cannot_open()))
    with pytest.raises(db.LedgerCannotBeOpened) as refusal:
        db.connect_existing(ledger, read_only=True)
    message = str(refusal.value)
    assert "unable to open database file" in message
    assert "must be writable" not in message
    assert "Nothing was changed" in message and "\n" not in message
