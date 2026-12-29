"""`relay doctor`: is this machine fit to run Relay?

Each check looks at one thing Relay depends on and reports what it found.
Nothing is changed: the ledger is opened read-only and every other check
only reads. An ERROR is something that stops a command or makes a result
wrong; a WARN is something to look at. The exit code is 1 when there is an
ERROR and 0 otherwise.

A check that fails in a way nobody foresaw is itself an ERROR, so one
broken part never hides the others.
"""
from __future__ import annotations

import enum
import shlex
import shutil
import sqlite3
import subprocess
import sys
from collections.abc import Callable
from pathlib import Path
from typing import NamedTuple

import audit_ledger
import db
import install_layout
import providers
import registry
import repo_tests
import settings
from printable import printable

OLDEST_PYTHON = (3, 11)
SHOWN_ITEMS = 5
MOST_LOST = 20


class Severity(enum.Enum):
    OK = "OK"
    WARN = "WARN"
    ERROR = "ERROR"


class Finding(NamedTuple):
    severity: Severity
    message: str
    fix: str | None = None


def ok(message: str) -> list[Finding]:
    return [Finding(Severity.OK, message)]


def warn(message: str, fix: str | None = None) -> list[Finding]:
    return [Finding(Severity.WARN, message, fix)]


def error(message: str, fix: str | None = None) -> list[Finding]:
    return [Finding(Severity.ERROR, message, fix)]


def some_of(names: list[str]) -> str:
    """The first few names, and how many more there are."""
    more = len(names) - SHOWN_ITEMS
    return ", ".join(names[:SHOWN_ITEMS]) + (f" and {more} more" if more > 0 else "")


# ---------------------------------------------------------------------------
# The checks
# ---------------------------------------------------------------------------

def check_python() -> list[Finding]:
    """Relay reads test results as XML. A Python whose XML library does not
    load starts Relay fine and fails later, when the tests have run."""
    version = ".".join(str(part) for part in sys.version_info[:3])
    if sys.version_info[:2] < OLDEST_PYTHON:
        return error(f"Python {version} at {sys.executable} is older than 3.11", "install Python 3.11 or later")
    try:
        import xml.etree.ElementTree as ElementTree
        ElementTree.fromstring("<ok/>")
    except ImportError as problem:
        return error(f"Python {version} at {sys.executable} cannot read XML, so test results cannot be read "
                     f"({printable(problem, 200)})", "run Relay on another Python 3.11 or later")
    return ok(f"{version} at {sys.executable}")


def check_programs() -> list[Finding]:
    findings = []
    if shutil.which("git") is None:
        findings += error("git is not on PATH", "install git")
    if shutil.which("claude") is None:
        findings += warn("claude is not on PATH, so --auto cannot start a role", "install Claude Code")
    try:
        config = settings.load_config()
    except (Exception, SystemExit):  # noqa: BLE001 - check_config reports broken config
        config = {}
    for label, binary in providers.configured_provider_binaries(config):
        if binary == "claude":
            continue
        if shutil.which(binary) is None:
            findings += warn(
                f"{binary} (configured for provider '{label}') is not on PATH",
                f"install {binary} or switch that role's provider in {settings.CONFIG_PATH}",
            )
    if findings:
        return findings
    extras = [name for name in providers.detected_providers() if name != "claude"]
    if extras:
        return ok(f"git and claude are on PATH (also available: {', '.join(extras)})")
    return ok("git and claude are on PATH")


def check_config() -> list[Finding]:
    try:
        config = settings.load_config()
    except (Exception, SystemExit) as problem:  # noqa: BLE001 - whatever stops the config loading stops every command
        return error(f"{settings.CONFIG_PATH} cannot be read ({printable(problem, 200)})", "correct the file")
    backend = config.get("persistence_backend")
    if backend not in ("files", "sqlite"):
        return error(f"persistence_backend is {printable(backend, 40)!r}", "set it to sqlite or files")
    return ok(f"loads; tasks are kept in {'the ledger' if backend == 'sqlite' else 'files'}")


def check_install() -> list[Finding]:
    """The live version is whole, and the role files Claude Code reads are
    the ones it shipped."""
    home = settings.RELAY_HOME
    live = install_layout.live_version(home)
    if live is None:
        return warn(f"no installed version is live in {home}", "run ./setup.sh in Relay's repository")
    folder = install_layout.version_dir(home, live)
    if install_layout.read_manifest(folder) is None or not install_layout.shipped_role_files(folder):
        return error(f"the live version {live} is incomplete", "run `relay rollback`, or ./setup.sh again")
    findings = []
    differing = install_layout.role_files_differing(Path.home(), folder)
    if differing:
        findings += error(f"role files in {install_layout.agents_folder(Path.home())} are missing or not the live "
                          f"version's: {some_of(differing)}",
                          "compare them with the version's own, then run ./setup.sh again")
    if settings.VERSION_ID not in (None, live):
        findings += warn(f"this command runs {settings.VERSION_ID}, and {live} is live")
    return findings or ok(f"{live} is live and its role files are in place")


def _is_git_repo(path: Path) -> bool:
    command = ["git", "-C", str(path), "rev-parse", "--git-dir"]
    try:
        return subprocess.run(command, capture_output=True, timeout=20).returncode == 0
    except (OSError, subprocess.TimeoutExpired):
        return False


def check_registry() -> list[Finding]:
    path = settings.REGISTRY_PATH
    if not path.exists():
        return warn("no repository is registered", "run `relay init` in each project")
    try:
        repos = settings.load_yaml(path.read_text()).get("repos") or {}
        folders = {str(alias): Path(str(folder)).expanduser() for alias, folder in repos.items()}
    except Exception as problem:  # noqa: BLE001 - a registry nobody can read stops every task
        return error(f"{path} cannot be read ({printable(problem, 200)})", "correct the file")
    gone = [f"{alias} ({folder})" for alias, folder in folders.items() if not _is_git_repo(folder)]
    if gone:
        return warn(f"not a git repository any more: {some_of(gone)}", f"correct the path in {path}, or take it out")
    return ok(f"{len(folders)} registered, every one a git repository")


def restore_checkout(repo_path, checkout: str, branch: str | None) -> str | None:
    """The command that puts a task's deleted checkout back, or None when
    its branch is not in the repository. `-f` because git still has the
    deleted folder on its list and refuses without it."""
    if not repo_path or not branch:
        return None
    asked = ["git", "-C", str(repo_path), "rev-parse", "--verify", "--quiet", f"refs/heads/{branch}"]
    try:
        if subprocess.run(asked, capture_output=True, timeout=20).returncode != 0:
            return None
    except (OSError, subprocess.TimeoutExpired):
        return None
    return " ".join(shlex.quote(word) for word in
                    ["git", "-C", str(repo_path), "worktree", "add", "-f", checkout, branch])


def _lost_checkouts(lost: list) -> list[Finding]:
    """One line for each open task whose checkout is gone: whether the work
    is still on its branch, and what to run. Relay does neither by itself."""
    try:
        folders = {alias: Path(str(folder)).expanduser()
                   for alias, folder in (settings.load_yaml(settings.REGISTRY_PATH.read_text()).get("repos") or {}).items()}
    except Exception:  # noqa: BLE001 - check_registry says what is wrong with it
        folders = {}
    findings = []
    for task_id, checkout, repo, branch in lost[:MOST_LOST]:
        restore = restore_checkout(folders.get(repo), checkout, branch)
        if restore:
            findings += warn(f"the checkout of {task_id} is gone; its committed work is on branch {printable(branch, 200)}",
                             f"to go on, `{restore}` and then `relay resume {task_id}`; to end it, `relay abort {task_id}`")
        else:
            findings += warn(f"the checkout of {task_id} is gone, and its branch {printable(branch or 'was never recorded', 200)} "
                             f"is not in the repository", f"its reports are kept; to end it, `relay abort {task_id}`")
    if len(lost) > MOST_LOST:
        findings += warn(f"{len(lost) - MOST_LOST} more open tasks have lost their checkout")
    return findings


def check_tests() -> list[Finding]:
    """Every registered repo has a test setup its owner accepted, or is
    recorded as having no tests on purpose. No other repo can start a task."""
    setups = repo_tests.every_setup()
    missing = [Finding(Severity.WARN, f"{printable(setup.alias)} cannot run a task: {setup.words}", setup.fix)
               for setup in setups if not setup.ready]
    on_purpose = [f"{printable(setup.alias)} ({setup.words})" for setup in setups
                  if setup.state == repo_tests.NONE_ON_PURPOSE]
    ready = ok(f"{sum(setup.ready for setup in setups)} of {len(setups)} registered repositories can run a task"
               + (f"; {', '.join(on_purpose)}" if on_purpose else ""))
    return missing + ready if len(missing) < len(setups) or not setups else missing


def check_ledger() -> list[Finding]:
    """The ledger opens, its event chain is unbroken, and each open task
    still has the checkout it builds in."""
    try:
        backend = settings.load_config().get("persistence_backend")
    except SystemExit:
        return warn("not checked: the config cannot be read", "correct the config first")
    if backend != "sqlite":
        return ok("not used (persistence_backend is files)")
    try:
        settings.use_read_only_ledger()
        conn = settings.get_db_connection()
        events = audit_ledger.verify(conn)["events"]
        open_tasks = conn.execute("SELECT task_id, worktree_path, repo, branch FROM tasks "
                                  "WHERE status IN ('in_progress', 'blocked') ORDER BY task_id").fetchall()
    except db.DatabaseMissing as problem:
        # The installer writes an empty registry and an empty tasks folder.
        try:
            used = bool(registry.projects()) or settings.TASKS_DIR.is_dir() and any(settings.TASKS_DIR.iterdir())
        except registry.RegistryError:
            used = True
        if not used:
            return ok("none yet; `relay init` in a project makes it")
        return error(printable(problem, 400), "a new install: `relay init` in a project, or `relay recover --init`")
    except (db.DatabaseUnavailable, sqlite3.Error, ValueError) as problem:
        return error(printable(problem, 400), "keep the file as it is and compare it with the newest backup beside it")
    lost = [tuple(row) for row in open_tasks if row[1] and not Path(row[1]).is_dir()]
    return _lost_checkouts(lost) + ok(f"{events} events verified, {len(open_tasks)} open tasks")


Check = Callable[[], list[Finding]]
CHECKS: tuple[tuple[str, Check], ...] = (
    ("python", check_python),
    ("programs", check_programs),
    ("config", check_config),
    ("install", check_install),
    ("registry", check_registry),
    ("tests", check_tests),
    ("ledger", check_ledger),
)


# ---------------------------------------------------------------------------
# Running them
# ---------------------------------------------------------------------------

def examine(checks: tuple[tuple[str, Check], ...] = CHECKS) -> list[tuple[str, Finding]]:
    """Run every check. (check's name, finding) for all of them."""
    found = []
    for name, check in checks:
        try:
            findings = check()
        except Exception as problem:  # noqa: BLE001 - a check that breaks must not hide the rest
            findings = error(f"the check itself failed: {type(problem).__name__}: {printable(problem, 200)}")
        found += [(name, finding) for finding in findings]
    return found


def run_doctor(checks: tuple[tuple[str, Check], ...] = CHECKS) -> int:
    """Run every check, print what each found, and return the exit code."""
    counts = dict.fromkeys(Severity, 0)
    for name, finding in examine(checks):
        counts[finding.severity] += 1
        print(f"{finding.severity.value:<5}  {name}: {finding.message}")
        if finding.fix:
            print(f"       fix: {finding.fix}")
    print(f"\n{counts[Severity.ERROR]} errors, {counts[Severity.WARN]} warnings.")
    return 1 if counts[Severity.ERROR] else 0
