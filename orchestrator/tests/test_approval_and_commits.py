"""An approval of a brief is not an approval of code, and an approval of code that has gone
out of date is a stop you can see and answer."""

import shutil
import subprocess
from types import SimpleNamespace

import pytest

import dashboard_server
import read_api
from tests.demo_fixtures import TASKS, Dashboard, workspace


@pytest.fixture
def feature(tmp_path):
    """A feature at the Designer's gate, in a home of its own."""
    made = workspace(tmp_path, "slugify")
    made.new_task(TASKS["add-command-line"], "--start", "--auto", may_fail=True)
    assert made.status("add-command-line")["gate"]["kind"] == "approval"
    return made, "add-command-line"


def commit(made, task, text):
    folder = made.status(task)["task"]["worktree_path"]
    made.git(folder, "commit", "-q", "--allow-empty", "-m", text)


def test_a_feature_runs_to_the_end_after_its_brief_is_approved(feature):
    made, task = feature
    made.relay("override", task, "builder")
    said = made.relay("run", task, may_fail=True)
    assert made.status(task)["task"]["status"] == "completed", said


def test_an_approval_of_older_code_is_a_gate_every_view_shows(feature):
    made, task = feature
    made.relay("override", task, "builder")
    made.relay("approve", task)
    said = made.relay("run", task)          # exit 0: a stop for the owner, not a failure
    assert "waits for your decision" in said
    status = made.status(task)
    assert (status["gate"]["state"], status["gate"]["kind"]) == ("waiting_on_owner", "approval_outdated")
    assert status["gate"]["approve_command"].endswith(f"approve {task}")
    assert "New commits since your approval" in made.relay("waiting")
    assert "approve-commit" in made.relay("card", task)
    made.relay(*card_command(made, task, "approve-commit"))
    after = made.status(task)
    assert after["task"]["status"] == "completed"
    assert after["approvals"][-1]["method"] == "signoff"


def test_finalize_still_wants_a_sign_off_of_the_final_commit(feature):
    made, task = feature
    made.relay("override", task, "builder")
    made.relay("run", task)
    sha = "a" * 40
    said = made.relay("finalize", task, "--pr-number", "1", "--pr-url", "https://example.org/pull/1",
                      "--merge-sha", sha, may_fail=True)
    assert f"relay approve {task}" in said


def test_approving_with_no_name_says_how_to_give_one(feature, monkeypatch):
    made, task = feature
    made.env.pop("RELAY_ACTOR")
    made.env.update(GIT_CONFIG_GLOBAL="/dev/null", GIT_CONFIG_SYSTEM="/dev/null")
    folder = made.status(task)["task"]["worktree_path"]
    for key in ("user.name", "user.email"):
        subprocess.run(["git", "-C", folder, "config", "--unset-all", key])
    assert "RELAY_ACTOR" in made.relay("approve", task, may_fail=True)


def card_command(made, task, choice):
    """The command the card gives, as a person would copy it."""
    line = next(line for line in made.relay("card", task).splitlines() if f"decide {task} <choice>" in line)
    return line.replace("<choice>", choice).split()[1:]


def outdated(made, task):
    made.relay("override", task, "builder")
    made.relay("approve", task)
    made.relay("run", task)
    assert made.status(task)["gate"]["kind"] == "approval_outdated"


def test_the_card_approves_only_the_commit_it_showed(feature):
    made, task = feature
    outdated(made, task)
    command = card_command(made, task, "approve-commit")
    commit(made, task, "one more")
    assert "something changed since you looked" in made.relay(*command, may_fail=True)
    bare = command[:command.index("--seen")]
    assert "needs the --seen" in made.relay(*bare, may_fail=True)
    assert made.status(task)["task"]["status"] == "in_progress"
    made.relay(*card_command(made, task, "approve-commit"))
    assert made.status(task)["task"]["status"] == "completed"


def test_an_approval_refused_leaves_no_note(feature):
    made, task = feature
    outdated(made, task)
    actor = made.env.pop("RELAY_ACTOR")
    made.env.update(GIT_CONFIG_GLOBAL="/dev/null", GIT_CONFIG_SYSTEM="/dev/null")
    folder = made.status(task)["task"]["worktree_path"]
    for key in ("user.name", "user.email"):
        subprocess.run(["git", "-C", folder, "config", "--unset-all", key])
    command = [*card_command(made, task, "approve-commit"), "--note", "Looks right."]
    assert "Not approved" in made.relay(*command, may_fail=True)
    assert made.status(task)["owner_notes"] == []
    made.env["RELAY_ACTOR"] = actor
    made.relay(*command)
    assert len(made.status(task)["owner_notes"]) == 1


def test_asking_for_work_again_is_not_a_sign_off(feature):
    made, task = feature
    made.relay("override", task, "builder")
    made.relay("override", task, "builder")     # start the Builder again, before any code
    made.relay("run", task)
    assert made.status(task)["task"]["status"] == "completed"
    assert "stale_approval" not in made.relay("audit", "--exceptions")


def test_a_checkout_that_is_gone_is_not_called_new_commits(feature):
    made, task = feature
    outdated(made, task)
    shutil.rmtree(made.status(task)["task"]["worktree_path"])
    for command in ("card", "waiting"):
        said = " ".join(made.relay(command, task).split() if command == "card" else made.relay(command).split())
        assert "checkout folder is gone" in said and "New commits" not in said


def test_the_arbiters_way_to_close_opens_once_the_new_code_is_approved(tmp_path):
    """The Arbiter's question stays, with a way to settle an outdated approval beside its answers."""
    made = workspace(tmp_path, "harbor-api")
    task = "reset-sign-in-limit"
    made.new_task(TASKS[task], "--start")
    made.relay("approve", task)
    made.relay("run", task, may_fail=True)
    assert made.status(task)["gate"]["kind"] == "arbiter_escalation"
    assert made.status(task)["gate"]["outdated_approval"]
    closing = next(choice["name"] for choice in made.status(task)["gate"]["arbiter"]["choices"] if choice["phase"] == "done")
    refused = made.relay(*card_command(made, task, closing), may_fail=True)
    assert "Approval is for" in refused
    made.relay(*card_command(made, task, "approve-commit"))
    status = made.status(task)
    assert status["gate"]["kind"] == "arbiter_escalation" and "outdated_approval" not in status["gate"]
    made.relay(*card_command(made, task, closing))
    assert made.status(task)["task"]["status"] == "completed"
    assert "stale_approval" not in made.relay("audit", "--exceptions")


def test_the_overview_notices_a_commit(feature):
    """A commit after a sign-off changes nothing in Relay's own files."""
    made, task = feature
    outdated(made, task)
    made.relay("approve", task)
    with Dashboard(made) as dashboard:
        assert dashboard.state(task) == "report_in"
        commit(made, task, "by hand")
        assert dashboard.state(task) == "needs_you"


def test_a_move_on_that_would_close_waits_for_the_new_code():
    decision = SimpleNamespace(outcome="needs_human", next_phase="done", gate_kind="arbiter_needs_owner")
    assert read_api.reaches_a_release(decision)


def test_approve_prints_commit_and_unverified_note(feature):
    made, task = feature
    said = made.relay("approve", task)
    head = made.status(task)["approvals"][-1]["commit"][:12]
    assert f"Approved {task} at {head}" in said
    assert "unverified" in said
