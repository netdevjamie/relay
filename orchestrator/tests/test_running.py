"""Process records: a `relay` process is known to run exactly while it
holds the lock on its record under running/, however it ends."""

import fcntl
import json
import os
import signal
import subprocess
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

import install_layout
import relay
import running
import settings
from tests.install_fixtures import wait_for

WORKER = Path(__file__).resolve().parent / "running_record_worker.py"
VERSION = "20261121T120000Z-abcdef123456"


class Holder:
    """A child process holding a record until released or killed."""

    def __init__(self, relay_home: Path, signals: Path, version: str = VERSION):
        signals.mkdir(parents=True, exist_ok=True)
        self.signals = signals
        self.process = subprocess.Popen([sys.executable, str(WORKER), str(relay_home), version, str(signals)],
                                        env=dict(os.environ, PYTHONDONTWRITEBYTECODE="1"))
        wait_for(signals / "held", self.process)

    def release(self) -> None:
        (self.signals / "release").touch()
        self.process.wait(timeout=60)

    def kill(self) -> None:
        self.process.send_signal(signal.SIGKILL)
        self.process.wait(timeout=60)


@pytest.fixture
def relay_home(tmp_path) -> Path:
    home = tmp_path / "relay-home"
    home.mkdir()
    return home


def test_a_record_is_never_seen_before_it_is_locked(relay_home, monkeypatch):
    seen_at_rename = []
    real_rename = os.rename

    def watching_rename(source, target):
        hidden = os.open(source, os.O_RDONLY)
        try:
            fcntl.flock(hidden, fcntl.LOCK_EX | fcntl.LOCK_NB)
            locked = False
        except BlockingIOError:
            locked = True
        finally:
            os.close(hidden)
        seen_at_rename.append((locked, sorted(path.name for path in Path(source).parent.glob("*.running"))))
        return real_rename(source, target)

    monkeypatch.setattr(running.os, "rename", watching_rename)
    with running.this_process_recorded(relay_home, VERSION, ["next"]):
        monkeypatch.setattr(running.os, "rename", real_rename)
        (process,) = running.alive_processes(relay_home)
    assert seen_at_rename == [(True, [])], "a final record name appeared before its lock was held"
    assert (process.pid, process.version, process.command) == (os.getpid(), VERSION, "next")
    assert running.alive_processes(relay_home) == []
    assert list(running.running_dir(relay_home).iterdir()) == []


def test_a_dead_holders_record_is_removed(relay_home, tmp_path):
    holder = Holder(relay_home, tmp_path / "signals")
    (alive,) = running.alive_processes(relay_home)
    assert alive.pid == holder.process.pid
    holder.kill()
    assert running.alive_processes(relay_home) == []
    assert list(running.running_dir(relay_home).glob("*.running")) == []


def test_a_reused_pid_is_not_taken_for_the_dead_process(relay_home, tmp_path):
    """A record left by a killed process names a pid that now belongs to a
    live process (here: this one). Nobody holds its lock, so it is dead."""
    folder = running.running_dir(relay_home)
    folder.mkdir()
    stale = folder / f"{os.getpid()}-000000000000.running"
    stale.write_text(json.dumps({"version": VERSION, "pid": os.getpid(), "command": "next",
                                 "started_at": "2026-11-21T12:00:00Z"}))
    holder = Holder(relay_home, tmp_path / "signals")
    assert [process.pid for process in running.alive_processes(relay_home)] == [holder.process.pid]
    assert not stale.exists()
    holder.release()


def test_a_record_with_a_bad_version_is_ignored(relay_home, tmp_path):
    holder = Holder(relay_home, tmp_path / "signals", version="../../escape")
    assert running.alive_processes(relay_home) == []
    holder.release()


def test_a_record_that_cannot_be_written_warns_and_the_command_goes_on(relay_home, capsys):
    running.running_dir(relay_home).write_text("a file where the folder should be")
    ran = []
    with running.this_process_recorded(relay_home, VERSION, ["list"]):
        ran.append(True)
    assert ran == [True]
    assert "could not record this process" in capsys.readouterr().err


def test_in_process_main_writes_no_record(monkeypatch):
    monkeypatch.setattr(sys, "argv", ["relay", "versions"])
    with pytest.raises(SystemExit):
        relay.main()
    folder = running.running_dir(settings.RELAY_HOME)
    assert not folder.exists() or list(folder.iterdir()) == []


def test_the_test_suite_never_runs_on_the_real_install():
    """conftest.py points RELAY_HOME at a temporary folder before settings
    is imported."""
    from tests.install_fixtures import REAL_HOME
    assert REAL_HOME not in settings.RELAY_HOME.resolve().parents
    assert settings.RELAY_HOME.resolve() != (REAL_HOME / "Projects" / ".relay")


# ---------------------------------------------------------------------------
# What it was not written for: records, the switch log, manifests, step rows
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("content", [
    b"", b"{", b"[]", b"null", b'"text"', b"\xff\xfe\x00not utf-8",
    json.dumps({"version": VERSION}).encode(),                       # no pid
    json.dumps({"version": VERSION, "pid": "42"}).encode(),          # pid of the wrong type
    json.dumps({"version": VERSION, "pid": True}).encode(),          # a bool is not a pid
    json.dumps({"version": "x" * 10_000, "pid": 1}).encode(),        # far too long
    b'{"version": "' + VERSION.encode() + b'", "version": "../x", "pid": 1}',  # repeated field
    json.dumps({"version": "checkout/../..", "pid": 1}).encode(),
    pytest.param(b"[" * 200_000, id="nested-past-the-parsers-depth"),
])
def test_a_record_that_is_not_one_reads_as_no_process(content):
    assert running._parse_record(content) is None


def test_a_records_command_and_time_are_cut_to_a_word_and_a_time():
    content = json.dumps({"version": VERSION, "pid": 7, "command": "note\nForged line",
                          "started_at": "2026-11-21T12:00:00Z" + "x" * 500}).encode()
    process = running._parse_record(content)
    assert process.command == "" and process.started_at == "2026-11-21T12:00:00Z"


@pytest.mark.parametrize("line", ["", "garbage", "2026-11-21T12:00:00Z", "yesterday " + VERSION,
                                  "2026-11-21T12:00:00Z ../../escape install",
                                  "2026-13-41T99:00:00Z " + VERSION + " install"])
def test_a_switch_log_line_that_is_not_one_is_skipped(tmp_path, line):
    (tmp_path / "versions").mkdir()
    (tmp_path / "versions" / "switches.log").write_text(line + "\n")
    assert install_layout.switch_log(tmp_path) == []
    assert install_layout.version_live_at(tmp_path, datetime.now(timezone.utc)) is None


def test_a_switch_log_in_another_encoding_reads_as_missing(tmp_path):
    (tmp_path / "versions").mkdir()
    (tmp_path / "versions" / "switches.log").write_bytes(b"\xff\xfe2026")
    assert install_layout.switch_log(tmp_path) is None


@pytest.mark.parametrize("content", [b"", b"{", b"[1]", b"\xff",
                                     json.dumps({"id": "20261121T120000Z-other"}).encode(),
                                     json.dumps({"id": 7}).encode(),
                                     pytest.param(b"[" * 200_000, id="nested-past-the-parsers-depth")])
def test_a_manifest_that_is_not_one_leaves_the_folder_unfinished(tmp_path, content):
    folder = tmp_path / "versions" / VERSION
    folder.mkdir(parents=True)
    (folder / "VERSION.json").write_bytes(content)
    assert install_layout.read_manifest(folder) is None
    assert install_layout.kept_versions(tmp_path) == []


def test_a_manifest_that_is_a_link_is_not_read(tmp_path):
    elsewhere = tmp_path / "elsewhere.json"
    elsewhere.write_text(json.dumps({"id": VERSION}))
    folder = tmp_path / "versions" / VERSION
    folder.mkdir(parents=True)
    (folder / "VERSION.json").symlink_to(elsewhere)
    assert install_layout.read_manifest(folder) is None
    assert install_layout.kept_versions(tmp_path) == []


@pytest.mark.parametrize("target", ["versions/../../etc", "/abs/versions/" + VERSION, "versions",
                                    "elsewhere/" + VERSION, "versions/" + VERSION + "/x"])
def test_a_live_link_that_names_no_version_folder_reads_as_unversioned(tmp_path, target):
    (tmp_path / "current").symlink_to(target)
    assert install_layout.live_version(tmp_path) is None


def _ledger_with_step(tmp_path, task_id: str, artifact: str, created_at, phase="reviewer"):
    import sqlite3
    connection = sqlite3.connect(":memory:")
    connection.execute("CREATE TABLE steps (task_id TEXT, step INTEGER, phase TEXT, verdict TEXT, "
                       "artifact_filename TEXT, content_hash TEXT, created_at TEXT)")
    connection.execute("CREATE TABLE tasks (task_id TEXT, status TEXT)")
    connection.execute("INSERT INTO steps VALUES (?, 4, ?, NULL, ?, NULL, ?)",
                       (task_id, phase, artifact, created_at))
    return connection


@pytest.mark.parametrize("task_id, artifact, created_at", [
    ("../escape", "04-reviewer.md", "now"),
    ("t", "../../registry.yaml", "now"),
    ("t", "", "now"),
    ("t", "04-reviewer.md", None),
    ("t", "04-reviewer.md", "not a time"),
    ("t", "04-reviewer.md", 1700000000),
    ("t", "04-reviewer.md", "2026-11-21 12:00:00"),
])
def test_a_step_row_that_is_not_a_plain_recent_step_never_counts(tmp_path, task_id, artifact, created_at):
    now = datetime.now(timezone.utc)
    if created_at == "now":
        created_at = install_layout.utc_text(now)
    connection = _ledger_with_step(tmp_path, task_id, artifact, created_at)
    assert running.active_steps(connection, tmp_path, now) == []


def test_a_step_rows_phase_is_printed_only_as_a_word(tmp_path):
    now = datetime.now(timezone.utc)
    connection = _ledger_with_step(tmp_path, "t", "04-reviewer.md", install_layout.utc_text(now),
                                   phase="reviewer\nRelay: forged")
    (step,) = running.active_steps(connection, tmp_path, now)
    assert step.phase == "?"


def test_a_recent_step_with_no_report_counts_until_the_window_ends(tmp_path):
    now = datetime.now(timezone.utc)
    connection = _ledger_with_step(tmp_path, "t", "04-reviewer.md",
                                   install_layout.utc_text(now - timedelta(minutes=119)))
    assert [step.task_id for step in running.active_steps(connection, tmp_path, now)] == ["t"]
    assert running.active_steps(connection, tmp_path, now + timedelta(minutes=2)) == []


def test_a_step_of_an_aborted_task_holds_nothing(tmp_path):
    ledger = _ledger_with_step(tmp_path, "t", "04-reviewer.md", datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"))
    assert len(running.active_steps(ledger, tmp_path, datetime.now(timezone.utc))) == 1
    ledger.execute("INSERT INTO tasks VALUES ('t', 'abandoned')")
    assert running.active_steps(ledger, tmp_path, datetime.now(timezone.utc)) == []
