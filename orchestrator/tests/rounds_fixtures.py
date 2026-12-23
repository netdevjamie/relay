"""Shared steps for tests of review rounds: running `relay next`, playing
the Reviewer and the Builder through automatic rounds, the owner's
send-back at an Arbiter's escalation, and a rating role reporting a high.

Every helper works on the temp ledger of the `config` fixture
(walk_fixtures.py). A helper runs under the set-up of the test file that
calls it: the count of fix rounds that calls the Arbiter is whatever that
file has set.
"""

from datetime import datetime, timedelta, timezone

import agents
import commands
import run_state
import settings
from settings import DEFAULT_CONFIG
from tests.arbiter_fixtures import finish_arbiter
from tests.cli_edge import run_relay
from tests.walk_fixtures import UP_TO_REVIEW, finish_step, task_at


NOON = datetime(2026, 10, 7, 12, 0, tzinfo=timezone(timedelta(hours=-4)))


def next_(task_id: str, config: dict) -> None:
    assert commands.cmd_next(task_id, auto=False, config=config) == 0


def next_from_the_command_line(task_id: str, config: dict) -> None:
    """`relay next`, for a test that asserts how the command line exits."""
    run_relay(config, "next", task_id)


def reviewer_asks_for_changes(task_id: str, config: dict) -> None:
    """An automatic round: Relay routes the task back to the Builder itself
    (or stops, at the limit)."""
    finish_step(task_id, config, "changes_requested")
    next_(task_id, config)


def builder_finishes(task_id: str, config: dict) -> None:
    finish_step(task_id, config, "ready-for-review")
    next_(task_id, config)


def automatic_rounds(task_id: str, config: dict, rounds: int) -> None:
    """Start a task and run this many automatic rounds, leaving the Reviewer running."""
    task_at(task_id, config, UP_TO_REVIEW)
    for _ in range(rounds):
        reviewer_asks_for_changes(task_id, config)
        builder_finishes(task_id, config)


def the_arbiter_asks_the_owner(task_id: str, config: dict) -> None:
    """The Reviewer passes with warnings, the Arbiter is called, and it
    escalates: the task stops for the owner at the Arbiter's step."""
    finish_step(task_id, config, "approved_with_warnings")
    next_(task_id, config)
    finish_arbiter(task_id, config, "escalate")
    next_(task_id, config)


def send_back_at_the_gate(task_id: str, config: dict, note: str | None = "Fix the warnings.") -> None:
    """A chosen round: the Arbiter asks the owner at a warnings verdict, and
    the owner sends the work back. (Since the Arbiter, a warning verdict no
    longer stops for the owner by itself; an escalation is where the owner
    still sends finished work back.)"""
    the_arbiter_asks_the_owner(task_id, config)
    assert commands.cmd_send_back(task_id, config, note=note) == 0


def files_backend_task_in_review(task_id: str, tmp_path, monkeypatch):
    """A task on the legacy files backend with the Reviewer running. Returns
    its config and a function that plays the agent and runs `relay next`."""
    monkeypatch.setattr(settings, "TASKS_DIR", tmp_path / "tasks")
    files_config = dict(DEFAULT_CONFIG)
    files_config["human_gates"] = {name: False for name in DEFAULT_CONFIG["human_gates"]}

    def finish(verdict: str, extra_frontmatter: str = "") -> None:
        """On this backend a step's file name is known only once the file exists."""
        state = run_state.load_run_state(task_id, files_config)
        phase, step = state["history"][-1]["phase"], state["history"][-1]["step"]
        (settings.TASKS_DIR / task_id / agents.artifact_name(phase, step, state)).write_text(
            f"---\ntask_id: {task_id}\nphase: {phase}\nstep: {step}\n"
            f"verdict: {verdict}\n{extra_frontmatter}---\n\nBody.\n")
        next_(task_id, files_config)

    task_at(task_id, files_config, [])
    for verdict, extra_frontmatter in UP_TO_REVIEW:
        finish(verdict, extra_frontmatter)
    return files_config, finish


# The walk from the Reviewer's step to a report of each rating role.
TO_EACH_RATING_ROLE = {"reviewer": [], "tester": ["approved"], "security": ["approved", "pass"]}


HIGH = {"reviewer": "changes_requested", "tester": "fail", "security": "critical-findings"}


def report_a_high(task_id: str, config: dict, phase: str) -> None:
    """From the Reviewer's step, pass on to `phase`, which reports a high."""
    for verdict in TO_EACH_RATING_ROLE[phase]:
        finish_step(task_id, config, verdict)
        next_(task_id, config)
    finish_step(task_id, config, HIGH[phase])
    next_(task_id, config)
