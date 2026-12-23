"""Shared steps for tests of a task's size and risk: a throwaway git
worktree on a task branch, a stand-in for the role launch, and helpers
that play the Builder's rounds and the roles' reports.

Every task runs on the temp ledger of the `config` fixture
(walk_fixtures.py); no agent is launched.
"""

from pathlib import Path

import pytest
import yaml

import agents
import commands
import db
import read_api
import settings
from tests.git_fixtures import build_in, commit_all, git, write_profile
from tests.walk_fixtures import events_of_type


KEEP = {"sizing": "keep", "sizing_reason": "Only a test fixture is named like that."}


@pytest.fixture
def launched(monkeypatch) -> list[dict]:
    """Every role Relay would start, with its prompt; nothing is run."""
    calls = []

    def stand_in(phase, task_id, prompt, config, auto=False, cwd=None, then_run=None, step=None):
        calls.append({"phase": phase, "prompt": prompt, "auto": auto, "step": step})
        return 0
    monkeypatch.setattr(agents, "invoke_agent", stand_in)
    return calls


@pytest.fixture
def worktree(tmp_path) -> Path:
    """A git repo whose tests pass, on a task branch off `main`."""
    repo = tmp_path / "repo"
    repo.mkdir()
    git(repo, "init", "-q", "-b", "main")
    write_profile(repo, "true")
    commit_all(repo, "start")
    git(repo, "switch", "-q", "-c", "task")
    return repo


def change(worktree: Path, *paths: str) -> None:
    for relative in paths:
        path = worktree / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(f"{relative}\n" + path.read_text() if path.exists() else f"{relative}\n")
    commit_all(worktree, "a round")


def start(task_id: str, config: dict, worktree: Path | None, size: str = "fix",
          risky: str = "no") -> None:
    task_dir = settings.TASKS_DIR / task_id
    task_dir.mkdir(parents=True)
    (task_dir / "brief.md").write_text(f"---\nsize: {size}\nrisky: {risky}\ndeploy: no\n---\n# Brief\n")
    assert commands.cmd_start(task_id, auto=False, config=config) == 0
    if worktree is not None:
        build_in(task_id, config, worktree)


def report(task_id: str, config: dict, verdict: str, **fields) -> None:
    """Play the role whose step is latest: its report, with these frontmatter fields."""
    latest = read_api.status_payload(task_id, config)["latest_step"]
    frontmatter = {"task_id": task_id, "phase": latest["phase"], "step": latest["step"],
                   "verdict": verdict, **fields}
    (settings.TASKS_DIR / task_id / latest["artifact"]).write_text(
        "---\n" + yaml.safe_dump(frontmatter, sort_keys=False) + "---\n\nBody.\n")


def next_(task_id: str, config: dict, auto: bool = False) -> None:
    assert commands.cmd_next(task_id, auto=auto, config=config) == 0


def built(task_id: str, config: dict, worktree: Path, *paths: str) -> None:
    """The Builder changes these paths, commits and reports ready; `relay next` reads it."""
    change(worktree, *paths)
    report(task_id, config, "ready-for-review")
    next_(task_id, config)


def at_the_reviewer(task_id: str, config: dict, worktree: Path, *paths: str, **sized) -> None:
    start(task_id, config, worktree, **sized)
    built(task_id, config, worktree, *(paths or ("auth/session.py",)))
    assert phase_now(task_id, config) == "reviewer"


def phase_now(task_id: str, config: dict) -> str:
    return read_api.status_payload(task_id, config)["task"]["current_phase"]


def gate_of(task_id: str, config: dict) -> dict:
    return read_api.gate_check_payload(task_id, config)["gate"]


def changes(task_id: str) -> list[dict]:
    """The `sized` events after the start."""
    return [event["payload"] for event in events_of_type(task_id, db.EVENT_SIZED)][1:]
