"""Where Relay lives and what it is configured to do.

Paths (the central install), the phase and verdict vocabulary, YAML
helpers, the config file, the repo registry and the process's one ledger
connection.

Other modules read the values that tests replace (TASKS_DIR, REGISTRY_PATH,
CONFIG_PATH, load_config, the ledger connection) as `settings.NAME`, never
by importing the name, so a replaced value is seen everywhere.
"""

import copy
import os
import sqlite3
import sys
from datetime import datetime, timezone
from pathlib import Path

import awake
import db
import evidence
import install_layout
import running


# ---------------------------------------------------------------------------
# Paths: the central install
# ---------------------------------------------------------------------------

RELAY_HOME = Path(os.environ.get("RELAY_HOME", Path.home() / "Projects" / ".relay"))
TASKS_DIR = RELAY_HOME / "tasks"
AGENTS_DIR = RELAY_HOME / "agents"
# The config is shared by every installed version. Before versioned
# installs it sat inside the install's orchestrator/ folder; the first
# versioned install moves it and leaves a link there. The old path is read
# when the shared one is missing, so this code run against a home not yet
# moved still finds the owner's settings.
CONFIG_PATH = RELAY_HOME / install_layout.SHARED_CONFIG
LEGACY_CONFIG_PATH = RELAY_HOME / install_layout.LEGACY_CONFIG
REGISTRY_PATH = RELAY_HOME / "registry.yaml"
# The folder this code runs from: an installed version under
# RELAY_HOME/versions, or a checkout. Its own files (templates, the
# requirements) are found here, never through the live link.
VERSION_DIR = Path(__file__).resolve().parent.parent
VERSION_ID = install_layout.version_of_folder(VERSION_DIR)  # None in a checkout
_CLI_CMD = "relay"  # how the owner runs a command
_PIP_HINT = f"pip install -r {VERSION_DIR / 'orchestrator' / 'requirements.txt'}"

# ---------------------------------------------------------------------------
# YAML: requires PyYAML
# ---------------------------------------------------------------------------
# The orchestrator state (run.yaml) uses nested lists-of-dicts which cannot
# be correctly round-tripped by a naive parser. Rather than ship a broken
# fallback that silently corrupts state, we require PyYAML and fail fast.

try:
    import yaml as _yaml
except ImportError:
    print(
        "Error: PyYAML is required.\n"
        "  Install it:  pip install pyyaml\n"
        f"  Or:          {_PIP_HINT}",
        file=sys.stderr,
    )
    sys.exit(1)


def load_yaml(text: str) -> dict:
    return _yaml.safe_load(text) or {}


def dump_yaml(data: dict) -> str:
    return _yaml.dump(data, default_flow_style=False, sort_keys=False)


# ---------------------------------------------------------------------------
# Config
# ---------------------------------------------------------------------------

DEFAULT_AGENT_TIMEOUT_SECONDS = 2 * 60 * 60

DEFAULT_CONFIG = {
    # Automatic rounds in a row into one phase before Relay stops and asks.
    # A send-back or an override into the phase starts its count again.
    "max_retries": 3,
    # Review loops on one plan before calling the Arbiter. None uses
    # arbiter.REVIEW_LOOPS_BEFORE_THE_ARBITER (2). Set to 1 to cap auto loops.
    "review_loops_before_arbiter": None,
    # Which warning verdicts route to the Arbiter:
    #   "all"           -> reviewer approved_with_warnings, tester pass_with_concerns, security findings
    #   "security_only" -> only security findings; reviewer/tester warnings advance unless gated in human_gates
    "arbiter_on_warnings": "all",
    "auto_invoke": False,
    "model": None,  # use default
    "effort": None,  # use Claude's own default
    # Context percentage (1-100) passed to Claude Code via CLAUDE_AUTOCOMPACT_PCT_OVERRIDE.
    "autocompact_pct": None,
    # How long a role started under --auto may run before Relay stops it.
    "agent_timeout_seconds": DEFAULT_AGENT_TIMEOUT_SECONDS,
    "parallel_gates": True,  # under --auto, Security runs beside the Reviewer on a risky task
    # Per-role model, effort, timeout_seconds and permission_mode (agents.launch_settings).
    "roles": {},
    # "files" | "sqlite". config.example.yaml sets sqlite for a new install. The
    # default stays files so an older config.yaml without the key, which an
    # install never replaces (it is the shared RELAY_HOME/config.yaml), keeps
    # the backend its tasks are on.
    "persistence_backend": "files",
    "test_timeout_seconds": evidence.DEFAULT_TIMEOUT_SECONDS,  # Relay's own test runs
    "keep_awake_seconds": awake.DEFAULT_SECONDS,  # hold the Mac awake per phase; 0 = never
    "human_gates": {
        "after_designer": True,
        "after_architect": True,
        "reviewer_approved_with_warnings": True,
        "tester_pass_with_concerns": True,
    },
}


def load_config() -> dict:
    # Python: deepcopy copies nested dicts too. A plain dict(...) copy would share
    #   the inner dicts, so editing the copy would edit the defaults.
    config = copy.deepcopy(DEFAULT_CONFIG)
    path = CONFIG_PATH if CONFIG_PATH.exists() else LEGACY_CONFIG_PATH
    if path.exists():
        try:
            user_config = load_yaml(path.read_text())
        except (_yaml.YAMLError, ValueError, RecursionError) as problem:
            where = getattr(problem, "problem_mark", None)
            raise SystemExit(f"Error: {path} is not valid YAML" + (f" (line {where.line + 1})" if where else "") +
                             ". Correct it, then try again.") from None
        if not isinstance(user_config, dict):
            raise SystemExit(f"Error: {path} must be a list of settings, one `name: value` a line. "
                             f"Correct it, then try again.")
        # Shallow merge
        for k, v in user_config.items():
            if isinstance(v, dict) and k in config and isinstance(config[k], dict):
                config[k].update(v)
            else:
                config[k] = v
    return config


# ---------------------------------------------------------------------------
# SQLite backend wiring
# ---------------------------------------------------------------------------
# Inert unless config["persistence_backend"] == "sqlite" (the default is
# "files"). When active, run_state.py's functions dispatch
# to db.py instead of the filesystem: load_run_state, save_run_state,
# find_latest_artifact and get_next_step, and the calls that record what
# happens (create_run, dispatch_step, record_verdict, count_retry) inside
# ledger_writes(). Routing, retries and the CLI commands call these and are
# unaware of which backend is in use; the commands also write events
# straight to db.py, which the files backend does not keep.

_db_connection: sqlite3.Connection | None = None


def _sqlite_enabled(config: dict) -> bool:
    return config.get("persistence_backend") == "sqlite"


def _db_path() -> Path:
    return install_layout.ledger_path(RELAY_HOME)


def get_db_connection():
    """Lazily open (and cache) the sqlite connection for this process.

    Uses db.connect_existing(), not db.connect() -- the canonical database
    must already exist and pass an integrity check. A missing or corrupt
    database raises db.DatabaseUnavailable rather than silently creating
    or limping along on a fresh/broken file; see cmd_recover() for the
    only sanctioned way to create or rebuild it.
    """
    global _db_connection
    if _db_connection is None:
        configure_ledger()
        _db_connection = db.connect_existing(_db_path())
    return _db_connection


def use_read_only_ledger():
    """Make this process's ledger connection read-only. The read API calls
    this first, so a reader cannot write even by mistake: SQLite refuses.
    Same fail-closed checks as get_db_connection()."""
    global _db_connection
    configure_ledger()
    _db_connection = db.connect_existing(_db_path(), read_only=True)


def configure_ledger() -> None:
    """Hand db.py the enums it checks, and what holds a ledger upgrade
    back: a `relay` process still running on another version, or a step
    handed out in the last two hours with no report yet (running.py). An
    upgrade that runs is announced on stderr, so `--json` output stays
    JSON."""
    db.configure(VALID_PHASES, VALID_VERDICTS, VALID_STATUSES)
    db.set_upgrade_policy(hold=_what_holds_the_upgrade, notice=_print_upgrade_notice)


def _what_holds_the_upgrade(conn: sqlite3.Connection) -> list[str]:
    return running.what_holds_the_upgrade(RELAY_HOME, conn, TASKS_DIR, datetime.now(timezone.utc),
                                          own_version=VERSION_ID)


def _print_upgrade_notice(found: int, latest: int, backup: Path) -> None:
    print(f"Relay upgraded the ledger from version {found} to {latest}. "
          f"The backup taken first is at {backup}.", file=sys.stderr)


def close_ledger():
    """Close this process's ledger connection, if one is open, so the next
    read opens a fresh one and no connection outlives its thread."""
    global _db_connection
    if _db_connection is not None:
        _db_connection.close()
        _db_connection = None


# ---------------------------------------------------------------------------
# Phases, verdicts and statuses
# ---------------------------------------------------------------------------

# Pipeline order for new tasks. "pentest" is legacy: it stays a valid phase
# and keeps its verdicts so tasks recorded before Security absorbed it still
# load and read, but it has no routes (routing.ROUTING) and nothing routes
# into it.
PIPELINE_ORDER = ["designer", "architect", "builder", "reviewer", "tester", "security", "ops"]
LEGACY_PHASES = ["pentest"]
# The Arbiter (arbiter.py) is a step Relay calls, never a place in the
# pipeline: it is not in PIPELINE_ORDER, so no override, --to or card offers
# to move a task into it.
ARBITER = "arbiter"
VALID_PHASES = PIPELINE_ORDER + [ARBITER] + LEGACY_PHASES
FIRST_PHASE = "designer"

OPS_PREPARE_VERDICTS = ["deploy-ready", "not-ready", "needs-manual-steps"]
OPS_EXECUTE_VERDICTS = ["not-executed", "deployed", "rolled-back", "deploy-failed"]

VALID_VERDICTS = {
    "designer": ["ready-for-architect", "ready-for-builder", "needs-human-input", "recommend-no-build"],
    "architect": ["ready-for-builder", "needs-designer", "needs-human-input"],
    "builder": ["ready-for-review", "blocked", "needs-architect"],
    "reviewer": ["approved", "approved_with_warnings", "changes_requested", "blocked"],
    "tester": ["pass", "fail", "pass_with_concerns"],
    "security": ["secure", "findings", "critical-findings"],
    "ops": OPS_PREPARE_VERDICTS + OPS_EXECUTE_VERDICTS,
    "pentest": ["secure", "findings", "vulnerable"],
    ARBITER: ["move-on", "targeted-round", "re-plan", "escalate"],
}

VALID_STATUSES = ["in_progress", "completed", "blocked", "abandoned"]


def _resolve_repo_path(alias: str) -> Path | None:
    """Look up a repo alias in the registry and return its path."""
    if not REGISTRY_PATH or not REGISTRY_PATH.exists():
        return None
    with open(REGISTRY_PATH) as f:
        registry = load_yaml(f.read()) or {}
    repos = registry.get("repos", {})
    path_str = repos.get(alias)
    if path_str:
        return Path(path_str)
    return None


def _task_cwd(state: dict) -> str | None:
    """Working directory for a task's phases: the checkout `relay start`
    recorded. Falls back to the registered repo path (a task with no
    worktree_path). None when nothing resolves (the agent inherits relay's
    cwd)."""
    worktree = state.get("worktree_path")
    if worktree:
        return worktree
    repo = state.get("repo")
    if repo:
        repo_path = _resolve_repo_path(repo)
        if repo_path:
            return str(repo_path)
    return None
