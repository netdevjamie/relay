"""What is running on which version of Relay right now.

Two kinds of thing count. A `relay` process records itself under
`running/` for as long as it runs, holding a lock on its record, so a
reader can tell a live process from one that ended, however it ended (the
kernel lets the lock go on exit, a kill included, and a reused pid never
holds another process's lock). And a step handed out in the last two hours
whose report is not written yet counts as a role at work: Relay cannot see
a Claude Code session it did not start, so the window stands in for it.

Both hold back a ledger upgrade (`what_holds_the_upgrade`), and both keep
the version they run on from being removed (`versions_in_use`).

This module is standard library only: the installer uses it on the system
Python.
"""

from __future__ import annotations

import fcntl
import json
import os
import secrets
import sqlite3
import sys
from contextlib import contextmanager
from datetime import datetime, timedelta
from pathlib import Path
from typing import NamedTuple

import install_layout
import read_only_ledger

# The owner's answer to "what counts as a role running" (2026-11-21): a
# step handed out in the last two hours with no report yet, on any version.
ACTIVE_STEP_WINDOW = timedelta(hours=2)
CHECKOUT = "checkout"  # the version a process records when run from a checkout
RECORD_SUFFIX = ".running"
RECORD_READ_LIMIT = 4096


class Process(NamedTuple):
    pid: int
    version: str
    command: str
    started_at: str
    task: str | None = None  # the task the command works on; None when it names none

    def describe(self) -> str:
        return f"relay {self.command or '(no command)'} (process {self.pid}) on {self.version}"


class ActiveStep(NamedTuple):
    task_id: str
    step: int
    phase: str
    created_at: str

    def describe(self) -> str:
        return (f"task {self.task_id}, step {self.step} ({self.phase}), handed out "
                f"{self.created_at} with no report yet")


class InUse(NamedTuple):
    """Which versions something runs on: {version: [what uses it]}. When
    Relay cannot tell, `cannot_tell` says why and nothing may be removed."""
    by_version: dict
    cannot_tell: str | None


# ---------------------------------------------------------------------------
# Process records
# ---------------------------------------------------------------------------

def running_dir(relay_home: Path) -> Path:
    return Path(relay_home) / install_layout.RUNNING


def _safe_command(arguments: list[str]) -> str:
    """Only the command's name is kept, never note text or a path."""
    if not arguments:
        return ""
    command = arguments[0]
    return command if command.replace("-", "").isalnum() and len(command) <= 32 else ""


# The commands whose first argument is a task id. For any other command the
# argument can be a path or a note, which is never kept.
_TASK_COMMANDS = frozenset({"new", "start", "next", "run", "resume", "override", "send-back", "decide"})
_TASK_ID_LIMIT = 200


def _named_task(arguments: list[str]) -> str | None:
    """The task a command works on, when it names one a file could be named
    after. The dashboard reads it to tell a running task from a stale one."""
    if len(arguments) < 2 or arguments[0] not in _TASK_COMMANDS:
        return None
    return _task_or_none(arguments[1])


def _task_or_none(text) -> str | None:
    if not isinstance(text, str) or len(text) > _TASK_ID_LIMIT or not _is_plain_name(text):
        return None
    return text if text.isprintable() and not text.startswith("-") else None


@contextmanager
def this_process_recorded(relay_home: Path, version_id: str | None, arguments: list[str]):
    """Record this process under `running/` for the body. The record is
    written and locked under a hidden name and only then renamed to its
    final one, so a reader never finds an unlocked final record. When it
    cannot be made, one warning goes to stderr and the command goes on:
    an install would then not know this command runs."""
    relay_home = Path(relay_home)
    record = None
    descriptor = None
    if relay_home.is_dir():
        try:
            record, descriptor = _make_record(relay_home, version_id or CHECKOUT,
                                              _safe_command(arguments), _named_task(arguments))
        except OSError as problem:
            print(f"Relay could not record this process under {running_dir(relay_home)} "
                  f"({problem}); an install during this command will not know it is running.",
                  file=sys.stderr)
    try:
        yield
    finally:
        if record is not None:
            record.unlink(missing_ok=True)
        if descriptor is not None:
            os.close(descriptor)


def _make_record(relay_home: Path, version: str, command: str,
                 task: str | None = None) -> tuple[Path, int]:
    folder = running_dir(relay_home)
    folder.mkdir(mode=0o700, exist_ok=True)
    name = f"{os.getpid()}-{secrets.token_hex(6)}"
    hidden = folder / f".{name}.tmp"
    descriptor = os.open(hidden, os.O_RDWR | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
    try:
        fcntl.flock(descriptor, fcntl.LOCK_EX)
        content = {"version": version, "pid": os.getpid(), "command": command,
                   "started_at": install_layout.utc_text(datetime.now().astimezone())}
        if task:
            content["task"] = task  # a version from before this key passes over it
        os.write(descriptor, json.dumps(content).encode())
        final = folder / f"{name}{RECORD_SUFFIX}"
        os.rename(hidden, final)
    except BaseException:
        os.close(descriptor)
        hidden.unlink(missing_ok=True)
        raise
    return final, descriptor


def alive_processes(relay_home: Path) -> list[Process]:
    """Every recorded process still running. A record whose lock is free
    belongs to a process that ended, and is removed."""
    try:
        records = sorted(running_dir(relay_home).glob(f"*{RECORD_SUFFIX}"))
    except OSError:
        return []
    alive = []
    for record in records:
        process = _read_if_alive(record)
        if process is not None:
            alive.append(process)
    return alive


def _read_if_alive(record: Path) -> Process | None:
    try:
        descriptor = os.open(record, os.O_RDONLY | os.O_NOFOLLOW)
    except OSError:
        return None
    try:
        try:
            fcntl.flock(descriptor, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            return _parse_record(os.read(descriptor, RECORD_READ_LIMIT))
        record.unlink(missing_ok=True)
        return None
    finally:
        os.close(descriptor)


def _parse_record(content: bytes) -> Process | None:
    try:
        data = json.loads(content.decode("utf-8"))
    except (UnicodeDecodeError, ValueError, RecursionError):
        return None
    if not isinstance(data, dict):
        return None
    version, pid = data.get("version"), data.get("pid")
    if version != CHECKOUT and not install_layout.is_version_id(version):
        return None
    if not isinstance(pid, int) or isinstance(pid, bool):
        return None
    command = data.get("command") if isinstance(data.get("command"), str) else ""
    started_at = data.get("started_at") if isinstance(data.get("started_at"), str) else ""
    return Process(pid, version, _safe_command([command]), started_at[:20],
                   _task_or_none(data.get("task")))


# ---------------------------------------------------------------------------
# Steps handed out with no report yet
# ---------------------------------------------------------------------------

_LATEST_STEPS = """
SELECT task_id, step, phase, verdict, artifact_filename, created_at
FROM steps AS outer_step
WHERE step = (SELECT MAX(step) FROM steps WHERE task_id = outer_step.task_id)
  AND task_id NOT IN (SELECT task_id FROM tasks WHERE status = 'abandoned')
"""


def _is_plain_name(text) -> bool:
    return isinstance(text, str) and text not in ("", ".", "..") and "/" not in text \
        and "\\" not in text and ".." not in text and "\x00" not in text


def _printable_word(text) -> str:
    return text if isinstance(text, str) and text.replace("-", "").isalnum() and len(text) <= 32 else "?"


def active_steps(conn: sqlite3.Connection, tasks_dir: Path, now: datetime) -> list[ActiveStep]:
    """The latest step of each task that has no verdict, was handed out no
    more than two hours ago and has no report file yet. A row whose task id
    or file name could reach outside the tasks folder is skipped."""
    active = []
    for task_id, step, phase, verdict, artifact, created_at in conn.execute(_LATEST_STEPS):
        if verdict is not None or not _is_plain_name(task_id) or not _is_plain_name(artifact):
            continue
        handed_out = install_layout.parse_utc(created_at)
        if handed_out is None or now - handed_out > ACTIVE_STEP_WINDOW:
            continue
        if (Path(tasks_dir) / task_id / artifact).exists():
            continue
        active.append(ActiveStep(task_id, step, _printable_word(phase), created_at))
    return active


# ---------------------------------------------------------------------------
# What holds an upgrade, and which versions are in use
# ---------------------------------------------------------------------------

def what_holds_the_upgrade(relay_home: Path, conn: sqlite3.Connection, tasks_dir: Path,
                           now: datetime, own_version: str | None = None) -> list[str]:
    """Why the ledger may not be upgraded now, one line per holder: every
    live `relay` process on a version other than the live one (this
    process aside), and every active step. Empty when nothing holds it.
    On a home that is not versioned yet the reference is this process's
    own version."""
    reference = install_layout.live_version(relay_home) or own_version or CHECKOUT
    holders = [process.describe() for process in alive_processes(relay_home)
               if process.pid != os.getpid() and process.version != reference]
    try:
        holders += [step.describe() for step in active_steps(conn, tasks_dir, now)]
    except sqlite3.Error as problem:
        holders.append(f"the ledger's steps could not be read ({problem})")
    return holders


def versions_in_use(relay_home: Path, ledger: Path | None, tasks_dir: Path,
                    now: datetime) -> InUse:
    """Which versions a live process (this one aside) or an active step
    uses. A process counts against the version it recorded; a step against the version
    that was live when it was handed out, from the switch log."""
    by_version: dict[str, list[str]] = {}
    for process in alive_processes(relay_home):
        if process.pid == os.getpid():
            continue
        by_version.setdefault(process.version, []).append(process.describe())
    if ledger is None or not Path(ledger).exists():
        return InUse(by_version, None)
    try:
        steps = _active_steps_in(Path(ledger), tasks_dir, now)
    except sqlite3.Error as problem:
        return InUse(by_version, f"the ledger could not be read ({problem})")
    for step in steps:
        version = install_layout.version_live_at(relay_home, install_layout.parse_utc(step.created_at))
        if version is None:
            return InUse(by_version, f"Relay cannot tell which version {step.describe()} "
                                     "was handed out on")
        by_version.setdefault(version, []).append(step.describe())
    return InUse(by_version, None)


def _active_steps_in(ledger: Path, tasks_dir: Path, now: datetime) -> list[ActiveStep]:
    conn = read_only_ledger.open_read_only(ledger)
    try:
        return active_steps(conn, tasks_dir, now)
    finally:
        conn.close()
