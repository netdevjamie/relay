"""Where an install keeps its versions, and the few operations that change
which one is live.

Every install goes into its own folder, `versions/<id>/`, under Relay's
home (RELAY_HOME). The live one is named by one link, `current`, which is
only ever switched by renaming a new link over it, so at every instant it
names exactly one complete version. The ledger, `tasks/`, `locks/`,
`registry.yaml` and `config.yaml` sit beside `versions/`, shared by every
version, and nothing here copies or changes them.

A version folder is complete once its manifest, VERSION.json, is there: it
is written last, by rename. A folder under `versions/` without one was left
by an install that did not finish.

This module is standard library only: the installer runs it on the system
Python, before any version's dependencies exist.
"""

from __future__ import annotations

import fcntl
import json
import os
import re
import secrets
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path

VERSIONS = "versions"
CURRENT = "current"
WRAPPER = "relay"
SHARED_CONFIG = "config.yaml"
LEGACY_CONFIG = Path("orchestrator") / "config.yaml"
RUNNING = "running"
INSTALL_LOCK = ".install.lock"
SWITCHES_LOG = "switches.log"
MANIFEST = "VERSION.json"
CLAUDE_AGENTS = "claude-agents"
TEMPORARY_MARK = ".relay-tmp-"

# Every id read from disk, a record or the command line is checked against
# this before it is joined to a path or printed.
VERSION_ID_PATTERN = re.compile(r"^\d{8}T\d{6}Z-[0-9a-z][0-9a-z-]*$")
TIME_FORMAT = "%Y-%m-%dT%H:%M:%SZ"
STAMP_FORMAT = "%Y%m%dT%H%M%SZ"


class InstallUnderWay(RuntimeError):
    """Another install or rollback holds the install lock."""


def is_version_id(text) -> bool:
    return isinstance(text, str) and len(text) <= 128 and VERSION_ID_PATTERN.match(text) is not None


def ledger_path(relay_home: Path) -> Path:
    return Path(os.environ.get("RELAY_DB_PATH", relay_home / "relay.db"))


def versions_dir(relay_home: Path) -> Path:
    return Path(relay_home) / VERSIONS


def version_dir(relay_home: Path, version_id: str) -> Path:
    if not is_version_id(version_id):
        raise ValueError(f"not a version id: {version_id!r}")
    return versions_dir(relay_home) / version_id


def utc_text(moment: datetime) -> str:
    return moment.astimezone(timezone.utc).strftime(TIME_FORMAT)


def parse_utc(text) -> datetime | None:
    """A time as Relay writes it ("2026-11-21T19:02:11Z"), or None."""
    if not isinstance(text, str):
        return None
    try:
        return datetime.strptime(text, TIME_FORMAT).replace(tzinfo=timezone.utc)
    except ValueError:
        return None


# ---------------------------------------------------------------------------
# Manifests and the versions kept
# ---------------------------------------------------------------------------

def read_manifest(folder: Path) -> dict | None:
    """The manifest of a version folder, or None when there is none or it
    cannot be read, or its id is not the folder's own name."""
    path = Path(folder) / MANIFEST
    try:
        if path.is_symlink():
            return None
        manifest = json.loads(path.read_text())
    except (OSError, ValueError, RecursionError):
        return None
    if not isinstance(manifest, dict) or manifest.get("id") != Path(folder).name:
        return None
    if not is_version_id(manifest["id"]):
        return None
    return manifest


def version_of_folder(folder: Path) -> str | None:
    manifest = read_manifest(folder)
    return manifest["id"] if manifest else None


def kept_versions(relay_home: Path) -> list[str]:
    """The complete versions under `versions/`, oldest first. An entry that
    is a link, has a name that is not an id, or has no manifest is not a
    version."""
    folder = versions_dir(relay_home)
    try:
        entries = list(folder.iterdir())
    except OSError:
        return []
    return sorted(entry.name for entry in entries
                  if is_version_id(entry.name) and not entry.is_symlink() and entry.is_dir()
                  and read_manifest(entry) is not None)


def live_version(relay_home: Path) -> str | None:
    """The id `current` names, when it names a version folder by the one
    form an install writes (`versions/<id>`), else None."""
    try:
        target = os.readlink(Path(relay_home) / CURRENT)
    except OSError:
        return None
    parts = Path(target).parts
    if len(parts) != 2 or parts[0] != VERSIONS or not is_version_id(parts[1]):
        return None
    return parts[1]


def is_versioned(relay_home: Path) -> bool:
    return live_version(relay_home) is not None


# ---------------------------------------------------------------------------
# Writing without a moment where a path is missing or half written
# ---------------------------------------------------------------------------

def _temporary_name(path: Path) -> Path:
    return path.with_name(f".{path.name}{TEMPORARY_MARK}{secrets.token_hex(6)}")


def replace_with_symlink(path: Path, target: str) -> None:
    """Make `path` a link to `target` in one step: a new link under a
    temporary name, renamed over `path`. `ln -sf` would remove the old
    link first, leaving a moment with none."""
    temporary = _temporary_name(Path(path))
    os.symlink(target, temporary)
    try:
        os.replace(temporary, path)
    except BaseException:
        temporary.unlink(missing_ok=True)
        raise


def write_file_atomically(path: Path, content: bytes, mode: int = 0o644) -> None:
    """Write `content` to `path` so a reader sees the old file or the new
    one, never part of it: a temporary file beside it, renamed over it."""
    path = Path(path)
    temporary = _temporary_name(path)
    descriptor = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, mode)
    try:
        with os.fdopen(descriptor, "wb") as handle:
            handle.write(content)
            handle.flush()
            os.fsync(handle.fileno())
        os.chmod(temporary, mode)
        os.replace(temporary, path)
    except BaseException:
        temporary.unlink(missing_ok=True)
        raise


# ---------------------------------------------------------------------------
# The switch, and the log of what was live when
# ---------------------------------------------------------------------------

def append_switch(relay_home: Path, version_id: str, reason: str, when: datetime) -> None:
    log = versions_dir(relay_home) / SWITCHES_LOG
    with open(log, "a") as handle:
        handle.write(f"{utc_text(when)} {version_id} {reason}\n")


def switch_live(relay_home: Path, version_id: str, reason: str, when: datetime | None = None) -> None:
    """Make `version_id` the live version: one rename of a new `current`
    link over the old one. Then note the switch in the log, which is how
    Relay later tells which version a step was handed out on."""
    version_dir(relay_home, version_id)  # checks the id
    replace_with_symlink(Path(relay_home) / CURRENT, f"{VERSIONS}/{version_id}")
    append_switch(relay_home, version_id, reason, when or datetime.now(timezone.utc))


def switch_log(relay_home: Path) -> list[tuple[datetime, str]] | None:
    """Every readable line of the log as (when, version), in file order, or
    None when the log is missing or cannot be read."""
    try:
        lines = (versions_dir(relay_home) / SWITCHES_LOG).read_text().splitlines()
    except (OSError, UnicodeDecodeError):
        return None
    entries = []
    for line in lines:
        fields = line.split()
        if len(fields) >= 2 and parse_utc(fields[0]) and is_version_id(fields[1]):
            entries.append((parse_utc(fields[0]), fields[1]))
    return entries


def version_live_at(relay_home: Path, when: datetime) -> str | None:
    """The version that was live at `when`: the last switch at or before
    it. None when the log is missing or no switch is that old."""
    entries = switch_log(relay_home)
    if entries is None:
        return None
    live = None
    for switched_at, version_id in entries:
        if switched_at <= when:
            live = version_id
    return live


# ---------------------------------------------------------------------------
# One install or rollback at a time
# ---------------------------------------------------------------------------

@contextmanager
def install_lock(relay_home: Path):
    """Hold the install lock for the body. The lock is the kernel's, so it
    is let go however the holder ends, a kill included. A second install
    or rollback is refused at once, with nothing changed."""
    path = Path(relay_home) / INSTALL_LOCK
    descriptor = os.open(path, os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW, 0o600)
    try:
        try:
            fcntl.flock(descriptor, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            holder = os.pread(descriptor, 32, 0).decode("ascii", "replace").strip()
            holder = holder if holder.isdigit() else "unknown"
            raise InstallUnderWay(
                f"Another install or rollback is under way (process {holder}); nothing was changed.")
        os.ftruncate(descriptor, 0)
        os.pwrite(descriptor, f"{os.getpid()}\n".encode(), 0)
        yield
    finally:
        os.close(descriptor)


# ---------------------------------------------------------------------------
# Relay's role files in ~/.claude/agents
# ---------------------------------------------------------------------------

def agents_folder(home: Path) -> Path:
    return Path(home) / ".claude" / "agents"


def shipped_role_files(version_folder: Path) -> dict[str, bytes]:
    """{file name: bytes} of the role files a version installs."""
    folder = Path(version_folder) / CLAUDE_AGENTS
    try:
        return {path.name: path.read_bytes() for path in sorted(folder.glob("*.md"))
                if path.is_file() and not path.is_symlink()}
    except OSError:
        return {}


def install_role_files(home: Path, incoming: Path, outgoing: Path | None) -> list[str]:
    """Put the incoming version's role files in ~/.claude/agents, each one
    whole by rename, so a reader never sees half a file. Then take out each
    file the outgoing version shipped and the incoming one does not, but
    only when it is still the outgoing version's own bytes. Returns the
    names left alone because they had been changed. A file whose name no
    version ships is never touched."""
    folder = agents_folder(home)
    folder.mkdir(parents=True, exist_ok=True)
    incoming_files = shipped_role_files(incoming)
    for name, content in incoming_files.items():
        write_file_atomically(folder / name, content)
    left_alone = []
    outgoing_files = shipped_role_files(outgoing) if outgoing else {}
    for name, content in outgoing_files.items():
        if name in incoming_files:
            continue
        installed = folder / name
        if installed.is_symlink() or not installed.is_file():
            continue
        if installed.read_bytes() == content:
            installed.unlink()
        else:
            left_alone.append(name)
    return left_alone


def role_files_differing(home: Path, version_folder: Path) -> list[str]:
    """The role files of a version that ~/.claude/agents does not hold as
    that version ships them. Empty when they all match."""
    folder = agents_folder(home)
    differing = []
    for name, content in shipped_role_files(version_folder).items():
        installed = folder / name
        try:
            if installed.is_symlink() or installed.read_bytes() != content:
                differing.append(name)
        except OSError:
            differing.append(name)
    return differing
