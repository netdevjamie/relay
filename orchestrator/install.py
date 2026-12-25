"""Install Relay beside the live version, then switch to it; and roll back.

`./setup.sh` runs this file on the system Python. An install builds a new
version folder under RELAY_HOME/versions with its own code, dependencies,
hooks, templates, wrapper and role files, checks that it starts, and only
then makes it live by switching the `current` link in one rename. A
command or role already running keeps the version it started on; the next
one runs the new version. The ledger, tasks, locks, registry and config are
shared and never copied.

The first install over a home laid out the old way (code copied straight
into RELAY_HOME/orchestrator) moves it to this layout, keeping the old
code as a version to roll back to. Every step of that move leaves `relay`
working, and running the install again finishes it.

A rollback is one switch of the same link to a version still kept, and that
version's role files put back in ~/.claude/agents.

This module is standard library only: it runs before any version's
dependencies exist.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import sqlite3
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import NamedTuple

# Run as `python3 -I install.py`, which leaves the script's own folder off
# the module path.
sys.path.insert(0, str(Path(__file__).resolve().parent))

import install_layout as layout  # noqa: E402
import read_only_ledger  # noqa: E402
import running  # noqa: E402

VERSIONS_KEPT = 3  # the live version and the two before it (the owner's answer, 2026-11-21)
NEW_SESSION_NOTE = ("A Claude Code session opened before this install may give the next role the "
                    "old or the new role text. Dispatch the next role from a new session.")
ROOT_HOOKS = "${RELAY_HOME:-$HOME/Projects/.relay}/hooks/"
ROOT_HOOKS_MARK = ".relay}/hooks/"
IN_PLACE_SUFFIX = "in-place"
# The first moment the switch log can name. The in-place version is logged
# as live from then, so every step handed out before the first versioned
# install maps to it.
BEFORE_ANY_SWITCH = datetime(1970, 1, 1, tzinfo=timezone.utc)
# The migration's own steps, in order, by name. Each is idempotent and
# leaves `relay` working; a test stops the install after each.
MIGRATION_STEPS = ("build_in_place_version", "move_config", "log_in_place_version")
BACKUP_VERSION = re.compile(r"^backup-v(\d+)-")
COMMIT_PATTERN = re.compile(r"^[0-9a-f]{40}$")
PROBE_TIMEOUT_SECONDS = 120
LEDGER_VERSION_PROBE = ("import sys; sys.path.insert(0, sys.argv[1]); import db; "
                        "print(getattr(db, 'LEDGER_VERSION', 1))")
INTERPRETER_PROBE = ("import platform, sqlite3, sys; print(platform.python_version()); "
                     "print(sqlite3.sqlite_version); print(getattr(sys, '_base_executable', sys.executable))")
VERSION_TEXT = re.compile(r"[0-9]{1,4}(\.[0-9]{1,4}){1,3}[A-Za-z0-9+]{0,12}")
PATH_LIMIT = 1024
PYVENV_READ_LIMIT = 64 * 1024


class InstallFailed(Exception):
    """An install stopped before its switch. Nothing went live."""


class Interpreter(NamedTuple):
    """The interpreter a version's venv is made from. `made_by_uv`: the
    venv it came from was made by uv, so the new one is too. `origin`
    says where it came from, for the install's output."""
    python: str
    made_by_uv: bool
    origin: str


def utc_now() -> datetime:
    return datetime.now(timezone.utc)


# ---------------------------------------------------------------------------
# Version ids
# ---------------------------------------------------------------------------

def git_state(source: Path) -> tuple[str | None, bool | None]:
    """(commit, clean) of the checkout at `source`, or (None, None) when
    `source` is not the top of a git checkout."""
    def git(*arguments: str) -> str | None:
        try:
            done = subprocess.run(["git", "-C", str(source), *arguments], capture_output=True,
                                  text=True, timeout=60)
        except (OSError, subprocess.TimeoutExpired):
            return None
        return done.stdout.strip() if done.returncode == 0 else None

    top = git("rev-parse", "--show-toplevel")
    if top is None or Path(top).resolve() != Path(source).resolve():
        return None, None
    commit = git("rev-parse", "--verify", "HEAD")
    if commit is None or not COMMIT_PATTERN.match(commit):
        return None, None
    status = git("status", "--porcelain")
    return commit, (status == "" if status is not None else None)


def new_version_id(relay_home: Path, moment: datetime, commit: str | None,
                   clean: bool | None) -> str:
    """`<UTC stamp>-<12-hex commit>[-dirty]`, or `-nogit` outside git; a
    clash in the same second gets `-2`, `-3`..."""
    suffix = commit[:12] if commit else "nogit"
    if commit and clean is False:
        suffix += "-dirty"
    base = f"{moment.astimezone(timezone.utc).strftime(layout.STAMP_FORMAT)}-{suffix}"
    candidate, number = base, 2
    while os.path.lexists(layout.versions_dir(relay_home) / candidate):
        candidate, number = f"{base}-{number}", number + 1
    return candidate


# ---------------------------------------------------------------------------
# Building a version folder
# ---------------------------------------------------------------------------

def _regular_files(folder: Path, pattern: str) -> list[Path]:
    return sorted(path for path in Path(folder).glob(pattern)
                  if path.is_file() and not path.is_symlink())


def _copy(source: Path, target: Path, mode: int = 0o644) -> None:
    shutil.copyfile(source, target, follow_symlinks=False)
    os.chmod(target, mode)


def _copy_all(files: list[Path], folder: Path, mode: int = 0o644) -> None:
    folder.mkdir(exist_ok=True)
    for path in files:
        _copy(path, folder / path.name, mode)


def role_text_for(version_id: str, text: str) -> str:
    """A role file's text with its hook path pointing at this version's
    own hooks, so a role started on it keeps calling them after a switch."""
    rewritten = text.replace(ROOT_HOOKS, f"${{RELAY_HOME:-$HOME/Projects/.relay}}/"
                                         f"{layout.VERSIONS}/{version_id}/hooks/")
    if ROOT_HOOKS_MARK in rewritten:
        raise InstallFailed("a role file names the hooks folder in a way the install cannot "
                            "point at the version's own hooks")
    return rewritten


def write_role_files(folder: Path, version_id: str, role_files: list[Path]) -> list[str]:
    target = folder / layout.CLAUDE_AGENTS
    target.mkdir(exist_ok=True)
    for path in role_files:
        (target / path.name).write_text(role_text_for(version_id, path.read_text()))
        os.chmod(target / path.name, 0o644)
    return [path.name for path in role_files]


def copy_wrapper(source: Path, folder: Path) -> None:
    """The self-locating wrapper, read-only: an older setup.sh that tries
    to copy over it through the live link stops there."""
    _copy(source / layout.WRAPPER, folder / layout.WRAPPER, 0o555)


def build_version(source: Path, folder: Path, version_id: str) -> list[str]:
    """Copy a checkout's install files into a new version folder. Returns
    the role file names."""
    folder.mkdir()
    orchestrator = folder / "orchestrator"
    _copy_all(_regular_files(source / "orchestrator", "*.py")
              + [source / "orchestrator" / name for name in ("requirements.txt", "config.example.yaml")],
              orchestrator)
    role_files = _regular_files(source / "agents", "*.md")
    _copy_all(role_files, folder / "agents")
    _copy_all(_regular_files(source / "hooks", "*.sh"), folder / "hooks", 0o755)
    _copy_all(_regular_files(source / "templates", "*.md")
              + _regular_files(source / "templates", "*.yaml"), folder / "templates")
    _copy_all(_regular_files(source / "orchestrator" / "dashboard", "*"), orchestrator / "dashboard")
    copy_wrapper(source, folder)
    return write_role_files(folder, version_id, role_files)


def venv_python(folder: Path) -> Path:
    return folder / "orchestrator" / ".venv" / "bin" / "python3"


# ---------------------------------------------------------------------------
# Which interpreter a version runs on
# ---------------------------------------------------------------------------

def venv_made_by_uv(venv: Path) -> bool:
    """True when the venv's pyvenv.cfg has a `uv = ...` line, which uv
    writes and the standard library's venv does not."""
    try:
        with open(Path(venv) / "pyvenv.cfg", "rb") as config:
            text = config.read(PYVENV_READ_LIMIT).decode("utf-8", errors="replace")
    except OSError:
        return False
    return any(line.split("=", 1)[0].strip() == "uv" for line in text.splitlines() if "=" in line)


def is_printable_path(text) -> bool:
    return isinstance(text, str) and text.startswith("/") and len(text) <= PATH_LIMIT and text.isprintable()


def parse_interpreter_report(output: str) -> dict | None:
    """{python, sqlite, interpreter} from INTERPRETER_PROBE's three lines,
    or None when the answer is not exactly two versions and an absolute
    path."""
    lines = output.splitlines()
    if len(lines) != 3:
        return None
    python, sqlite, interpreter = lines
    if not (VERSION_TEXT.fullmatch(python) and VERSION_TEXT.fullmatch(sqlite) and is_printable_path(interpreter)):
        return None
    return {"python": python, "sqlite": sqlite, "interpreter": interpreter}


def runs(python: Path) -> bool:
    """True when `python` starts and says which Python and SQLite it is."""
    try:
        done = subprocess.run([str(python), "-I", "-c", INTERPRETER_PROBE], capture_output=True, text=True,
                              timeout=PROBE_TIMEOUT_SECONDS)
    except (OSError, subprocess.TimeoutExpired):
        return False
    return done.returncode == 0 and parse_interpreter_report(done.stdout) is not None


def choose_interpreter(relay_home: Path) -> Interpreter:
    """The interpreter of the venv the live Relay runs on, so an install
    keeps the owner on the Python, and so the SQLite, he already uses. On
    the first install over an in-place home that is the in-place install's
    venv: the interpreter every command and role running on the old code
    uses, which the owner chose when he made it. The in-place version gets
    it too, so a rollback to the old code runs it on the interpreter it
    always ran on. On a fresh home, or when that interpreter does not run,
    the python3 that ran ./setup.sh."""
    live = layout.live_version(relay_home)
    if live:
        folder, whose = layout.version_dir(relay_home, live), "the live version's"
    elif is_in_place(relay_home):
        folder, whose = Path(relay_home), "the in-place install's"
    else:
        return Interpreter(sys.executable, False, "the python3 that ran ./setup.sh")
    python = venv_python(folder)
    if not runs(python):
        return Interpreter(sys.executable, False,
                           f"the python3 that ran ./setup.sh, because {whose} interpreter did not run")
    return Interpreter(str(python), venv_made_by_uv(python.parent.parent), f"{whose} interpreter")


def make_dependencies(folder: Path, interpreter: Interpreter) -> None:
    """A venv of the version's own, made from `interpreter` (by uv when uv
    made the venv it comes from), with its requirements: by uv when it is
    on PATH (it needs no pip in the venv), else by the venv's own pip."""
    venv = folder / "orchestrator" / ".venv"
    requirements = folder / "orchestrator" / "requirements.txt"
    uv = shutil.which("uv")
    if interpreter.made_by_uv and uv:
        steps = [[uv, "venv", "-q", "--python", interpreter.python, str(venv)]]
    else:
        steps = [[interpreter.python, "-I", "-m", "venv", *(["--without-pip"] if uv else []), str(venv)]]
    if uv:
        steps.append([uv, "pip", "install", "-q", "--python", str(venv / "bin" / "python"),
                      "-r", str(requirements)])
    else:
        steps.append([str(venv / "bin" / "pip"), "install", "-q", "-r", str(requirements)])
    for step in steps:
        try:
            done = subprocess.run(step)
        except OSError as problem:
            raise InstallFailed(f"Installing the dependencies failed ({problem}).")
        if done.returncode != 0:
            raise InstallFailed(f"Installing the dependencies failed: {Path(step[0]).name} "
                                f"exited with {done.returncode}.")


def _probe(command: list[str], relay_home: Path, cwd: Path) -> str:
    environment = dict(os.environ, RELAY_HOME=str(relay_home), PYTHONDONTWRITEBYTECODE="1")
    try:
        done = subprocess.run(command, cwd=cwd, env=environment, capture_output=True, text=True,
                              timeout=PROBE_TIMEOUT_SECONDS)
    except (OSError, subprocess.TimeoutExpired) as problem:
        raise InstallFailed(f"The new version did not start ({problem}).")
    if done.returncode != 0:
        last = (done.stderr.strip().splitlines() or ["no message"])[-1]
        raise InstallFailed(f"The new version did not start: {last[:300]}")
    return done.stdout


def probe_ledger_version(folder: Path, relay_home: Path) -> int:
    """Import the version's db module with its own dependencies; the
    highest ledger version it reads. Code from before ledger versions has
    no LEDGER_VERSION and reads version 1, which changed no table."""
    output = _probe([str(venv_python(folder)), "-I", "-c", LEDGER_VERSION_PROBE,
                     str(folder / "orchestrator")], relay_home, folder)
    try:
        return int(output.strip())
    except ValueError:
        raise InstallFailed("The new version did not say which ledger version it reads.")


def make_venv_and_say_which(folder: Path, interpreter: Interpreter, relay_home: Path, out) -> dict:
    """make_dependencies, then ask the new venv which Python and SQLite it
    runs, say so, and return that for the manifest."""
    make_dependencies(folder, interpreter)
    report = parse_interpreter_report(_probe([str(venv_python(folder)), "-I", "-c", INTERPRETER_PROBE],
                                             relay_home, folder))
    if report is None:
        raise InstallFailed("The new version did not say which Python it runs on.")
    out(f"{folder.name} runs on Python {report['python']} with SQLite {report['sqlite']} "
        f"({report['interpreter']}), built from {interpreter.origin}.")
    return report


def probe_relay_starts(folder: Path, relay_home: Path) -> None:
    _probe([str(venv_python(folder)), str(folder / "orchestrator" / "relay.py"), "--help"],
           relay_home, folder)


def write_manifest(folder: Path, **fields) -> None:
    manifest = {"id": folder.name, **fields}
    layout.write_file_atomically(folder / layout.MANIFEST,
                                 (json.dumps(manifest, indent=2) + "\n").encode())


# ---------------------------------------------------------------------------
# Migration from the in-place layout
# ---------------------------------------------------------------------------

def old_main_module(relay_home: Path) -> Path:
    return Path(relay_home) / "orchestrator" / "relay.py"


def is_in_place(relay_home: Path) -> bool:
    """A home laid out the old way: no live link yet, and the code copied
    straight into its orchestrator folder."""
    main_module = old_main_module(relay_home)
    return (not os.path.lexists(Path(relay_home) / layout.CURRENT)
            and main_module.is_file() and not main_module.is_symlink())


def in_place_version_id(relay_home: Path) -> str:
    """Named by when the old code was installed, so a rerun finds the same
    folder and it sorts before every later version."""
    installed = datetime.fromtimestamp(old_main_module(relay_home).stat().st_mtime, timezone.utc)
    return f"{installed.strftime(layout.STAMP_FORMAT)}-{IN_PLACE_SUFFIX}"


def build_in_place_version(source: Path, relay_home: Path, interpreter: Interpreter, out) -> str:
    """Migration step 1: copy the old code into a version of its own, with
    the new wrapper and a fresh venv made from `interpreter`. The old files
    stay where they are, so a process or role started on them keeps them."""
    version_id = in_place_version_id(relay_home)
    folder = layout.version_dir(relay_home, version_id)
    if layout.read_manifest(folder) is not None:
        return version_id
    old_code = Path(relay_home) / "orchestrator"
    try:
        folder.mkdir()
        _copy_all(_regular_files(old_code, "*.py")
                  + [path for path in (old_code / "requirements.txt", old_code / "config.example.yaml")
                     if path.is_file() and not path.is_symlink()],
                  folder / "orchestrator")
        role_files = _regular_files(Path(relay_home) / "agents", "*.md")
        _copy_all(role_files, folder / "agents")
        _copy_all(_regular_files(Path(relay_home) / "hooks", "*.sh"), folder / "hooks", 0o755)
        _copy_all(_regular_files(Path(relay_home) / "templates", "*"), folder / "templates")
        copy_wrapper(source, folder)
        names = write_role_files(folder, version_id, role_files)
        runs_on = make_venv_and_say_which(folder, interpreter, relay_home, out)
        ledger_version = probe_ledger_version(folder, relay_home)
    except (InstallFailed, OSError) as failure:
        shutil.rmtree(folder, ignore_errors=True)
        raise InstallFailed(f"Nothing went live; the in-place install is untouched. {failure}")
    write_manifest(folder, commit=None, clean=None, source=str(relay_home),
                   installed_at=layout.utc_text(utc_now()), ledger_version=ledger_version,
                   role_files=names, layout="in-place", **runs_on)
    out(f"Kept the code installed in place as version {version_id}; "
        f"`relay rollback {version_id}` goes back to it.")
    return version_id


def move_config(relay_home: Path, out) -> None:
    """Migration step 2: the config moves to RELAY_HOME/config.yaml, shared
    by every version, and its old path becomes a link to it. The file is
    hard-linked first, so both paths read the same bytes at every instant."""
    shared = Path(relay_home) / layout.SHARED_CONFIG
    legacy = Path(relay_home) / layout.LEGACY_CONFIG
    if legacy.is_symlink() or not legacy.is_file():
        return
    if os.path.lexists(shared):
        if shared.is_symlink() or not os.path.samefile(shared, legacy):
            raise InstallFailed(f"Two config files: {shared} and {legacy}; keep one and run "
                                "./setup.sh again.")
    else:
        try:
            os.link(legacy, shared, follow_symlinks=False)
        except OSError:
            layout.write_file_atomically(shared, legacy.read_bytes(),
                                         os.stat(legacy).st_mode & 0o777)
    layout.replace_with_symlink(legacy, f"../{layout.SHARED_CONFIG}")
    out(f"Your config is now {shared} (the old path links to it).")


def log_in_place_version(relay_home: Path, version_id: str) -> None:
    """Migration step 3: the switch log names the in-place version as live
    from the start, so a step handed out before the move maps to it."""
    entries = layout.switch_log(relay_home) or []
    if version_id not in {logged for _, logged in entries}:
        layout.append_switch(relay_home, version_id, IN_PLACE_SUFFIX, BEFORE_ANY_SWITCH)


# ---------------------------------------------------------------------------
# The install
# ---------------------------------------------------------------------------

def remove_unfinished(relay_home: Path, out) -> None:
    """Remove what an install or a removal that did not finish left under
    versions/. Safe: the install lock is held."""
    for entry in sorted(layout.versions_dir(relay_home).iterdir()):
        if entry.is_symlink():
            continue
        if entry.name.startswith(".removing-") and entry.is_dir():
            shutil.rmtree(entry)
        elif layout.is_version_id(entry.name) and entry.is_dir() and layout.read_manifest(entry) is None:
            shutil.rmtree(entry)
            out(f"Removed {entry.name}, left unfinished by an install that did not finish.")


def link_the_wrapper(relay_home: Path, home: Path) -> None:
    """RELAY_HOME/relay names current/relay, and ~/.local/bin/relay names
    RELAY_HOME/relay. Each is replaced, by rename, only when it differs."""
    wrapper = Path(relay_home) / layout.WRAPPER
    wanted = f"{layout.CURRENT}/{layout.WRAPPER}"
    if not (wrapper.is_symlink() and os.readlink(wrapper) == wanted):
        layout.replace_with_symlink(wrapper, wanted)
    bin_folder = Path(home) / ".local" / "bin"
    bin_folder.mkdir(parents=True, exist_ok=True)
    command = bin_folder / "relay"
    if not (command.is_symlink() and os.readlink(command) == str(wrapper)):
        layout.replace_with_symlink(command, str(wrapper))


def make_shared_files_if_missing(source: Path, relay_home: Path, out) -> None:
    """A new home gets a config from the example and an empty registry. An
    existing config or registry is never replaced."""
    shared = Path(relay_home) / layout.SHARED_CONFIG
    legacy = Path(relay_home) / layout.LEGACY_CONFIG
    if not os.path.lexists(shared) and not os.path.lexists(legacy):
        layout.write_file_atomically(shared, (source / "orchestrator" / "config.example.yaml").read_bytes())
        out(f"Created {shared} from the example.")
    registry = Path(relay_home) / "registry.yaml"
    if not os.path.lexists(registry):
        layout.write_file_atomically(registry, b"repos: {}\n")


def install(source: Path, relay_home: Path, home: Path, out=print, clock=utc_now) -> int:
    """Build a version from the checkout at `source`, make it live and
    remove versions past the three kept. Returns the exit code."""
    source, relay_home, home = Path(source), Path(relay_home), Path(home)
    out(f"Installing Relay into {relay_home}")
    for folder in (relay_home, relay_home / "tasks", relay_home / "locks", layout.versions_dir(relay_home)):
        folder.mkdir(parents=True, exist_ok=True)
    with layout.install_lock(relay_home):
        remove_unfinished(relay_home, out)
        previous = layout.live_version(relay_home)
        migrating = is_in_place(relay_home)
        interpreter = choose_interpreter(relay_home)
        try:
            in_place = build_in_place_version(source, relay_home, interpreter, out) if migrating else None
        except InstallFailed as failure:
            out(str(failure))
            return 1
        still_live = previous or ("the in-place install" if migrating else None)
        commit, clean = git_state(source)
        version_id = new_version_id(relay_home, clock(), commit, clean)
        folder = layout.version_dir(relay_home, version_id)
        try:
            role_files = build_version(source, folder, version_id)
            runs_on = make_venv_and_say_which(folder, interpreter, relay_home, out)
            ledger_version = probe_ledger_version(folder, relay_home)
            probe_relay_starts(folder, relay_home)
            write_manifest(folder, commit=commit, clean=clean, source=str(source),
                           installed_at=layout.utc_text(clock()), ledger_version=ledger_version,
                           role_files=role_files, layout="versioned", **runs_on)
            if migrating:
                move_config(relay_home, out)
                log_in_place_version(relay_home, in_place)
        except (InstallFailed, OSError) as failure:
            shutil.rmtree(folder, ignore_errors=True)
            if still_live:
                out(f"Nothing went live: {still_live} is still live. {failure}")
            else:
                out(f"Nothing went live, and nothing was live before. {failure}")
            return 1
        make_shared_files_if_missing(source, relay_home, out)
        layout.switch_live(relay_home, version_id, "install", clock())
        link_the_wrapper(relay_home, home)
        outgoing = previous or in_place
        left_alone = layout.install_role_files(
            home, folder, layout.version_dir(relay_home, outgoing) if outgoing else None)
        out(f"Relay {version_id} ({describe_commit(commit, clean)}) is now live.")
        remove_old_versions(relay_home, version_id, out, clock)
        report_role_files_left_alone(home, left_alone, outgoing, out)
        if not layout.ledger_path(relay_home).exists():
            out("Next: `relay demo` shows Relay at work in a throwaway project. "
                "`relay init <path>` sets up a project of yours.")
    out(NEW_SESSION_NOTE)
    return 0


def describe_commit(commit: str | None, clean: bool | None) -> str:
    if commit is None:
        return "not from a git checkout"
    return f"commit {commit[:12]}" + (", uncommitted changes" if clean is False else "")


def report_role_files_left_alone(home: Path, names: list[str], outgoing: str | None, out) -> None:
    for name in names:
        out(f"Left {layout.agents_folder(home) / name} alone: it was changed since {outgoing} "
            "installed it, and the new version does not ship it.")


# ---------------------------------------------------------------------------
# Removing old versions
# ---------------------------------------------------------------------------

def old_layout_processes(relay_home: Path) -> list[str] | None:
    """Command lines of running processes started on the in-place code,
    which write no record of their own; None when `ps` cannot say."""
    try:
        done = subprocess.run(["ps", "-Aww", "-o", "args="], capture_output=True, text=True, timeout=60)
    except (OSError, subprocess.TimeoutExpired):
        return None
    if done.returncode != 0:
        return None
    marks = {str(old_main_module(relay_home)), str(old_main_module(Path(relay_home).resolve()))}
    return [line for line in done.stdout.splitlines() if any(mark in line for mark in marks)]


def remove_in_place_leftovers(relay_home: Path) -> None:
    """The code the in-place layout kept at the top of RELAY_HOME, once
    its version goes. The config link and everything shared stay."""
    old_code = Path(relay_home) / "orchestrator"
    for path in _regular_files(old_code, "*.py") + [old_code / "requirements.txt",
                                                    old_code / "config.example.yaml"]:
        if path.is_file() and not path.is_symlink():
            path.unlink()
    for folder in (old_code / ".venv", old_code / "__pycache__", Path(relay_home) / "agents",
                   Path(relay_home) / "hooks", Path(relay_home) / "templates"):
        if folder.is_dir() and not folder.is_symlink():
            shutil.rmtree(folder)


def remove_version(relay_home: Path, version_id: str) -> None:
    """Rename first, so a removal cut short leaves a name the next install
    cleans up and never a half-removed version under its own name."""
    folder = layout.version_dir(relay_home, version_id)
    if folder.is_symlink():
        return
    doomed = layout.versions_dir(relay_home) / f".removing-{version_id}"
    os.rename(folder, doomed)
    shutil.rmtree(doomed)


def remove_old_versions(relay_home: Path, live_id: str, out, clock=utc_now) -> None:
    """Keep the live version and the two newest before it; remove older
    ones unless a live process or an active step uses them."""
    older = [version for version in reversed(layout.kept_versions(relay_home)) if version != live_id]
    surplus = older[VERSIONS_KEPT - 1:]
    if not surplus:
        return
    in_use = running.versions_in_use(relay_home, layout.ledger_path(relay_home),
                                     Path(relay_home) / "tasks", clock())
    if in_use.cannot_tell:
        out(f"Removed no old version: {in_use.cannot_tell}.")
        return
    for version_id in surplus:
        users = in_use.by_version.get(version_id)
        if users:
            out(f"Kept {version_id}: in use by {'; '.join(users)}.")
            continue
        manifest = layout.read_manifest(layout.version_dir(relay_home, version_id)) or {}
        in_place = manifest.get("layout") == "in-place"
        if in_place:
            old_processes = old_layout_processes(relay_home)
            if old_processes is None or old_processes:
                out(f"Kept {version_id} and the old code at the top of {relay_home}: "
                    + ("Relay could not list running processes." if old_processes is None else
                       f"{len(old_processes)} process(es) still run the old code."))
                continue
        remove_version(relay_home, version_id)
        if in_place:
            remove_in_place_leftovers(relay_home)
        out(f"Removed {version_id}.")


# ---------------------------------------------------------------------------
# Rollback
# ---------------------------------------------------------------------------

def ledger_version_on_disk(ledger: Path) -> int:
    conn = read_only_ledger.open_read_only(ledger)
    try:
        return conn.execute("PRAGMA user_version").fetchone()[0]
    finally:
        conn.close()


def newest_backup_up_to(ledger: Path, readable_up_to: int) -> str:
    candidates = []
    prefix = ledger.name + "."
    for path in ledger.parent.glob("*.backup-v*"):
        if not path.name.startswith(prefix):
            continue
        match = BACKUP_VERSION.match(path.name[len(prefix):])
        if match and int(match.group(1)) <= readable_up_to:
            candidates.append(path)
    return str(max(candidates, key=lambda path: path.name)) if candidates else "no such backup was found"


def ledger_refusal(relay_home: Path, target: str, manifest: dict) -> str | None:
    """Why `target` cannot run on the ledger as it is, or None when it can."""
    ledger = layout.ledger_path(relay_home)
    if not ledger.exists():
        return None
    readable_up_to = manifest.get("ledger_version")
    if not isinstance(readable_up_to, int) or isinstance(readable_up_to, bool):
        return f"{target} does not say which ledger versions it reads. Nothing was changed."
    try:
        found = ledger_version_on_disk(ledger)
    except sqlite3.Error as problem:
        return f"The ledger's version could not be read ({problem}). Nothing was changed."
    if found <= readable_up_to:
        return None
    return (f"{target} reads ledger versions up to {readable_up_to} and the ledger is at {found}. "
            f"Nothing was changed. The newest backup it could read is "
            f"{newest_backup_up_to(ledger, readable_up_to)} (restoring a backup is your call, "
            "not part of a rollback).")


def choose_target(live: str, kept: list[str], target: str | None) -> tuple[str | None, str | None]:
    """(target, refusal): the version asked for, or by default the newest
    kept version older than the live one."""
    if target is None:
        older = [version for version in kept if version < live]
        if not older:
            return None, f"No version older than {live} is kept. Nothing was changed."
        return older[-1], None
    if not layout.is_version_id(target):
        return None, "That is not a version id (`relay versions` lists them). Nothing was changed."
    if target not in kept:
        return None, f"{target} is not kept (kept: {', '.join(kept)}). Nothing was changed."
    return target, None


def roll_back(relay_home: Path, home: Path, target: str | None, out=print) -> int:
    """Make a kept version live again: one switch of the live link, and
    its role files put back. Nothing is copied and the ledger is not
    touched. Returns the exit code."""
    relay_home, home = Path(relay_home), Path(home)
    if not layout.is_versioned(relay_home):
        out("This install is not versioned yet, so there is nothing to roll back to; "
            "./setup.sh moves it to the versioned layout. Nothing was changed.")
        return 1
    try:
        with layout.install_lock(relay_home):
            return _roll_back_locked(relay_home, home, target, out)
    except layout.InstallUnderWay as busy:
        out(str(busy))
        return 1


def _roll_back_locked(relay_home: Path, home: Path, target: str | None, out) -> int:
    live = layout.live_version(relay_home)
    target, refusal = choose_target(live, layout.kept_versions(relay_home), target)
    if refusal:
        out(refusal)
        return 1
    target_folder = layout.version_dir(relay_home, target)
    refusal = ledger_refusal(relay_home, target, layout.read_manifest(target_folder))
    if refusal:
        out(refusal)
        return 1
    if target == live:
        left_alone = layout.install_role_files(home, target_folder, None)
        out(f"{live} is already live. Role files in {layout.agents_folder(home)} are {live}'s again.")
    else:
        layout.switch_live(relay_home, target, "rollback")
        left_alone = layout.install_role_files(home, target_folder, layout.version_dir(relay_home, live))
        out(f"Live: {live} -> {target}. Role files in {layout.agents_folder(home)} are {target}'s.")
    report_role_files_left_alone(home, left_alone, live, out)
    out(NEW_SESSION_NOTE)
    return 0


# ---------------------------------------------------------------------------
# Entry point (setup.sh)
# ---------------------------------------------------------------------------

def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Install Relay from a checkout.")
    parser.add_argument("--from", dest="source", required=True, help="the checkout to install")
    arguments = parser.parse_args(argv)
    home = Path(os.environ.get("HOME") or Path.home())
    relay_home = Path(os.environ.get("RELAY_HOME") or home / "Projects" / ".relay")
    try:
        return install(Path(arguments.source).resolve(), relay_home, home)
    except layout.InstallUnderWay as busy:
        print(busy)
        return 1


if __name__ == "__main__":
    sys.exit(main())
