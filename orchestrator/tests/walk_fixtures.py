"""Shared steps for tests that walk a task through the pipeline: a ledger
in a temp folder (the `config` fixture), playing an agent by writing its
report, and walking a task to a phase.

Every helper works on that temp ledger; none touches the real Relay home.
"""

from datetime import datetime
from pathlib import Path

import pytest

import commands
import db
import gate_card
import read_api
import settings
from settings import DEFAULT_CONFIG, VALID_PHASES, VALID_STATUSES, VALID_VERDICTS
from tests.arbiter_fixtures import finish_arbiter
from tests.git_fixtures import build_in


@pytest.fixture
def config(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "TASKS_DIR", tmp_path / "tasks")
    monkeypatch.setattr(settings, "_db_connection", None)
    monkeypatch.setattr(settings, "REGISTRY_PATH", tmp_path / "registry.yaml")
    db_path = tmp_path / "relay.db"
    monkeypatch.setenv("RELAY_DB_PATH", str(db_path))
    (tmp_path / "tasks").mkdir()
    db.configure(VALID_PHASES, VALID_VERDICTS, VALID_STATUSES)
    db.init_database(db_path).close()
    config = dict(DEFAULT_CONFIG)
    config["persistence_backend"] = "sqlite"
    config["human_gates"] = {name: False for name in DEFAULT_CONFIG["human_gates"]}
    yield config
    if settings._db_connection is not None:
        settings._db_connection.close()


def finish_step(task_id: str, config: dict, verdict: str, extra_frontmatter: str = "") -> None:
    """Play the agent: write the current step's artifact with this verdict."""
    latest = read_api.status_payload(task_id, config)["latest_step"]
    (settings.TASKS_DIR / task_id / latest["artifact"]).write_text(
        f"---\ntask_id: {task_id}\nphase: {latest['phase']}\nstep: {latest['step']}\n"
        f"verdict: {verdict}\n{extra_frontmatter}---\n\nBody.\n")


def task_at(task_id: str, config: dict, verdicts: list[tuple[str, str]]) -> None:
    """Start a task and walk it through these verdicts, stopping wherever `relay next` stops."""
    task_dir = settings.TASKS_DIR / task_id
    task_dir.mkdir(parents=True)
    (task_dir / "brief.md").write_text("# Brief\n")
    assert commands.cmd_start(task_id, auto=False, config=config) == 0
    for verdict, extra_frontmatter in verdicts:
        finish_step(task_id, config, verdict, extra_frontmatter)
        assert commands.cmd_next(task_id, auto=False, config=config) == 0


UP_TO_REVIEW = [("ready-for-architect", ""), ("ready-for-builder", "deploy: no\n"),
                ("ready-for-review", "")]


def the_arbiter_escalates(task_id: str, config: dict, *, recorded: bool = True) -> None:
    """The Reviewer passes with warnings, the Arbiter is called and its
    report escalates; with `recorded`, `relay next` has read it too."""
    finish_step(task_id, config, "approved_with_warnings")
    assert commands.cmd_next(task_id, auto=False, config=config) == 0
    finish_arbiter(task_id, config, "escalate")
    if recorded:
        assert commands.cmd_next(task_id, auto=False, config=config) == 0


def events_of_type(task_id: str, event_type: str) -> list[dict]:
    return [event for event in db.get_events(settings.get_db_connection(), task_id)
            if event["event_type"] == event_type]


def before_the_stop_card(out: str, task_id: str, config: dict) -> str:
    """What `relay next` printed before the gate card and stop line it ends
    every stop for the owner with (gate_card.py). Fails when they are not
    there, word for word."""
    card = "\n".join([""] + gate_card.card_lines(task_id, config, datetime.now())
                     + [gate_card.STOP_LINE]) + "\n"
    assert out.endswith(card)
    return out[:-len(card)]


def task_in_repo(task_id: str, config: dict, repo: Path, verdicts) -> None:
    """Like task_at, with the task's worktree pointed at `repo` from the start."""
    task_at(task_id, config, [])
    build_in(task_id, config, repo, branch=None)
    for verdict, extra_frontmatter in verdicts:
        finish_step(task_id, config, verdict, extra_frontmatter)
        assert commands.cmd_next(task_id, auto=False, config=config) == 0


UP_TO_BUILD = UP_TO_REVIEW[:-1]


def current(task_id: str, config: dict) -> tuple[str, str]:
    task = read_api.status_payload(task_id, config)["task"]
    return task["status"], task["current_phase"]


@pytest.fixture
def files_config(config):
    return dict(config, persistence_backend="files")


def start_on_files(task_id: str, files_config: dict) -> None:
    task_dir = settings.TASKS_DIR / task_id
    task_dir.mkdir(parents=True)
    (task_dir / "brief.md").write_text("# Brief\n")
    assert commands.cmd_start(task_id, auto=False, config=files_config) == 0
