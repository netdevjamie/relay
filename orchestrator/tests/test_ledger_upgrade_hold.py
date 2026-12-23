"""A ledger upgrade waits until nothing is running on an older version.

What counts (the owner's answer of 2026-11-21): a `relay` process still
running on a version other than the live one, or a step handed out in the
last two hours whose report is not written yet. While one holds it, a
command that writes goes on at the old ledger version when the pending
upgrade leaves the ledger readable and writable as it is. Otherwise the
write waits for the upgrade. The first
command that writes once nothing holds it upgrades the ledger, after the
backup, and says so in one line.

Each test runs the checkout's relay.py in a child process against a
versioned home made in tmp_path: a live version folder named by `current`,
a shared config and a ledger at version 0.
"""

import json
import os
import sqlite3
import subprocess
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

import db
import install_layout
import settings
from tests.ledger_fixtures import V0_SCHEMA
from tests.test_running import Holder

ORCHESTRATOR = Path(__file__).resolve().parents[1]
LIVE = "20261121T120000Z-aaaaaaaaaaaa"
OLDER = "20261120T120000Z-bbbbbbbbbbbb"
TASK = "t"
REPORT = "04-reviewer.md"


def utc(moment: datetime) -> str:
    return install_layout.utc_text(moment)


@pytest.fixture
def home(tmp_path) -> Path:
    relay_home = tmp_path / "relay-home"
    live = relay_home / "versions" / LIVE
    live.mkdir(parents=True)
    (live / "VERSION.json").write_text(json.dumps({"id": LIVE, "ledger_version": db.LEDGER_VERSION, "layout": "versioned"}))
    (relay_home / "current").symlink_to(f"versions/{LIVE}")
    (relay_home / "config.yaml").write_text("persistence_backend: sqlite\nkeep_awake_seconds: 0\n")
    (relay_home / "registry.yaml").write_text("repos: {}\n")
    (relay_home / "tasks" / TASK).mkdir(parents=True)
    ledger = relay_home / "relay.db"
    connection = sqlite3.connect(str(ledger))
    with connection:
        connection.executescript(V0_SCHEMA)
        connection.execute("PRAGMA journal_mode=WAL")
        connection.execute(
            "INSERT INTO tasks VALUES (?, NULL, '2026-11-01T00:00:00Z', '2026-11-01T00:00:00Z', "
            "'in_progress', 'reviewer', 5, 0, NULL, NULL, NULL, 1)", (TASK,))
    connection.close()
    return relay_home


def hand_out_step(relay_home: Path, created_at: str) -> None:
    connection = sqlite3.connect(str(relay_home / "relay.db"))
    with connection:
        connection.execute("INSERT INTO steps VALUES (?, 4, 'reviewer', NULL, ?, NULL, ?)",
                           (TASK, REPORT, created_at))
    connection.close()


def relay(relay_home: Path, *arguments: str) -> subprocess.CompletedProcess:
    environment = dict(os.environ, RELAY_HOME=str(relay_home), HOME=str(relay_home.parent),
                       PYTHONDONTWRITEBYTECODE="1")
    return subprocess.run([sys.executable, str(ORCHESTRATOR / "relay.py"), *arguments],
                          env=environment, capture_output=True, text=True, timeout=120)


def ledger_version(relay_home: Path) -> int:
    connection = sqlite3.connect(f"file:{relay_home / 'relay.db'}?mode=ro", uri=True)
    try:
        return connection.execute("PRAGMA user_version").fetchone()[0]
    finally:
        connection.close()


def backups(relay_home: Path) -> list[Path]:
    return sorted(relay_home.glob("relay.db.backup-v*"))


def ledger_files(relay_home: Path) -> dict[str, bytes]:
    return {name: (relay_home / name).read_bytes() for name in ("relay.db", "relay.db-wal")
            if (relay_home / name).exists()}


def assert_held(relay_home: Path, done: subprocess.CompletedProcess) -> None:
    assert done.returncode == 1 and "upgrade waits for" in done.stdout, done.stdout + done.stderr
    assert ledger_version(relay_home) == 0, "the ledger was upgraded while something held it"
    assert backups(relay_home) == []
    assert "upgraded the ledger" not in done.stderr


def assert_upgraded_once(relay_home: Path, done: subprocess.CompletedProcess) -> None:
    assert done.returncode == 0, done.stdout + done.stderr
    assert ledger_version(relay_home) == 2
    (backup,) = backups(relay_home)
    notices = [line for line in done.stderr.splitlines() if "upgraded the ledger" in line]
    assert notices == [f"Relay upgraded the ledger from version 0 to 2. The backup taken first is at {backup}."]


def test_an_upgrade_is_held_while_an_older_relay_process_runs(home, tmp_path):
    holder = Holder(home, tmp_path / "signals", version=OLDER)
    assert_held(home, relay(home, "list"))
    holder.release()
    assert_upgraded_once(home, relay(home, "list"))


def test_a_process_on_the_live_version_does_not_hold(home, tmp_path):
    holder = Holder(home, tmp_path / "signals", version=LIVE)
    assert_upgraded_once(home, relay(home, "list"))
    holder.release()


def test_an_upgrade_is_held_while_a_step_handed_out_in_the_last_two_hours_has_no_report(home):
    hand_out_step(home, utc(datetime.now(timezone.utc) - timedelta(minutes=5)))
    assert_held(home, relay(home, "list"))


def test_the_first_write_once_nothing_is_active_upgrades_and_names_the_backup(home):
    assert_upgraded_once(home, relay(home, "list"))
    again = relay(home, "list")
    assert again.returncode == 0 and "upgraded the ledger" not in again.stderr
    assert len(backups(home)) == 1


def test_a_step_stops_holding_once_its_report_is_written(home):
    hand_out_step(home, utc(datetime.now(timezone.utc) - timedelta(minutes=5)))
    assert_held(home, relay(home, "list"))
    (home / "tasks" / TASK / REPORT).write_text("---\nverdict: approved\n---\n")
    assert_upgraded_once(home, relay(home, "list"))


def test_a_step_stops_holding_once_two_hours_have_passed(home):
    hand_out_step(home, utc(datetime.now(timezone.utc) - timedelta(hours=2, minutes=1)))
    assert_upgraded_once(home, relay(home, "list"))


def test_a_step_from_an_earlier_day_never_holds(home):
    hand_out_step(home, utc(datetime.now(timezone.utc) - timedelta(hours=26)))
    assert_upgraded_once(home, relay(home, "list"))


def test_a_killed_process_stops_holding(home, tmp_path):
    holder = Holder(home, tmp_path / "signals", version=OLDER)
    assert_held(home, relay(home, "list"))
    holder.kill()
    assert_upgraded_once(home, relay(home, "list"))


def test_read_only_commands_work_while_the_upgrade_is_held(home):
    hand_out_step(home, utc(datetime.now(timezone.utc) - timedelta(minutes=5)))
    for arguments in (("list", "--json"), ("status", TASK, "--json"), ("waiting",), ("versions",)):
        done = relay(home, *arguments)
        assert done.returncode == 0, (arguments, done.stdout, done.stderr)
    assert ledger_version(home) == 0 and backups(home) == []


def test_writes_wait_for_the_audit_upgrade(home):
    hand_out_step(home, utc(datetime.now(timezone.utc) - timedelta(minutes=5)))
    done = relay(home, "note", TASK, "--note", "written while the upgrade waits")
    assert_held(home, done)
    connection = sqlite3.connect(str(home / "relay.db"))
    try:
        notes = connection.execute("SELECT COUNT(*) FROM events WHERE event_type = ?",
                                   (db.EVENT_OWNER_NOTE,)).fetchone()[0]
    finally:
        connection.close()
    assert notes == 0


def test_writes_are_refused_unchanged_when_the_held_upgrade_does_not(home, tmp_path, monkeypatch):
    connection = sqlite3.connect(str(home / "relay.db"))
    connection.execute("PRAGMA user_version = 1")
    connection.close()
    bytes_before = ledger_files(home)
    monkeypatch.setattr(settings, "RELAY_HOME", home)
    monkeypatch.setattr(settings, "TASKS_DIR", home / "tasks")
    monkeypatch.setattr(settings, "_db_connection", None)
    monkeypatch.delenv("RELAY_DB_PATH", raising=False)
    holder = Holder(home, tmp_path / "signals", version=OLDER)
    try:
        with pytest.raises(db.LedgerUpgradeHeld) as refused:
            settings.get_db_connection()
    finally:
        holder.release()
    message = str(refused.value)
    assert f"relay next (process {holder.process.pid}) on {OLDER}" in message
    assert "version 1" in message and "to 2" in message and "Nothing was changed" in message
    assert ledger_files(home) == bytes_before
    assert ledger_version(home) == 1 and backups(home) == []


def test_versions_shows_the_pending_upgrade_and_what_holds_it(home):
    handed_out = utc(datetime.now(timezone.utc) - timedelta(minutes=5))
    hand_out_step(home, handed_out)
    done = relay(home, "versions")
    assert done.returncode == 0, done.stderr
    assert (f"Ledger: version 0, upgrade to 2 pending, held by: task {TASK}, step 4 (reviewer), "
            f"handed out {handed_out} with no report yet") in done.stdout
    (home / "tasks" / TASK / REPORT).write_text("done\n")
    assert "Ledger: version 0, upgrade to 2 pending; the next command that writes upgrades it" \
        in relay(home, "versions").stdout
    assert ledger_version(home) == 0
