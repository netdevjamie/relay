"""Shared steps for tests of the task's base: an upstream repo with a
clone registered as `app` and a worktree on `feature`, a stand-in for the
role launch, and helpers that start a task there and play its roles.

Every repo is a throwaway under tmp_path, and every task runs on the temp
ledger of the `config` fixture (walk_fixtures.py).
"""

from dataclasses import dataclass
from pathlib import Path

import pytest

import agents
import commands
import db
import read_api
import settings
from tests.git_fixtures import commit_all, git


@dataclass
class Remote:
    upstream: Path
    clone: Path
    worktree: Path


@pytest.fixture
def remote(tmp_path, monkeypatch, config) -> Remote:
    """An upstream repo, a clone of it registered as `app`, and a worktree
    of the clone on `feature`, made from `origin/main`."""
    upstream = tmp_path / "upstream"
    upstream.mkdir()
    git(upstream, "init", "-q", "-b", "main")
    (upstream / "README").write_text("app\n")
    commit_all(upstream, "the base")
    clone = tmp_path / "clone"
    git(tmp_path, "clone", "-q", str(upstream), str(clone))
    worktree = tmp_path / "feature"
    git(clone, "worktree", "add", "-q", "-b", "feature", str(worktree), "origin/main")
    settings.REGISTRY_PATH.write_text(f"repos:\n  app: {clone}\n")
    return Remote(upstream, clone, worktree)


@pytest.fixture
def launched(monkeypatch) -> list[str]:
    """The phase of every role Relay launches."""
    phases = []
    monkeypatch.setattr(agents, "invoke_agent",
                        lambda phase, *args, **kwargs: phases.append(phase) or 0)
    return phases


def start(remote: Remote, config: dict, task_id: str = "t", base: str | None = "origin/main") -> int:
    (settings.TASKS_DIR / task_id).mkdir(parents=True, exist_ok=True)
    (settings.TASKS_DIR / task_id / "brief.md").write_text("# Brief\n")
    return commands.cmd_start(task_id, auto=False, config=config, repo="app", base=base,
                              worktree=str(remote.worktree))


def base_events(task_id: str = "t") -> list[dict]:
    return [event["payload"] for event in db.get_events(settings.get_db_connection(), task_id)
            if event["event_type"] == db.EVENT_BASE_CONFIRMED]


def advance(upstream: Path, name: str = "next.txt") -> str:
    (upstream / name).write_text(f"{name}\n")
    return commit_all(upstream, f"add {name}")


def finish_the_current_step(task_id: str, verdict: str, config: dict) -> None:
    """Play the role whose step is latest: its report, with this verdict."""
    latest = read_api.status_payload(task_id, config)["latest_step"]
    (settings.TASKS_DIR / task_id / latest["artifact"]).write_text(
        f"---\ntask_id: {task_id}\nphase: {latest['phase']}\nstep: {latest['step']}\n"
        f"verdict: {verdict}\n---\n\nBody.\n")


def next_(capsys, config: dict, task_id: str = "t") -> tuple[int, str]:
    capsys.readouterr()
    code = commands.cmd_next(task_id, auto=False, config=config)
    return code, capsys.readouterr().out
