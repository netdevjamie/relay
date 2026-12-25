"""What happens when the owner, a crash or a second command gets in the way:
nothing goes on after an abort, nothing is left running, nothing half made
is in the way of the next try."""

import os
import secrets
import shutil
import signal
import subprocess

import pytest

import agents
import audit
import db
import demo
import evidence
import registry
import settings
from tests.demo_fixtures import TASKS, Dashboard, replace_role, workspace
from tests.test_everyday_commands import start_in_background, wait_until

FIX, DESIGN = "cap-slug-length", "add-command-line"


@pytest.fixture
def made(tmp_path):
    return workspace(tmp_path, "slugify")


def slow_tests(made):
    """Relay's own run of the project's tests takes a while, and says when it has begun."""
    made.sleeps = 100_000 + secrets.randbelow(900_000)  # tells this test's sleep from another's
    folder = made.repos / "slugify"
    begun = made.root / "tests-begun"
    profile = folder / ".relay" / "profile.yaml"
    profile.write_text(f"schema_version: 1\ncommands:\n  test: touch '{begun}'; sleep {made.sleeps}\n")
    made.git(folder, "commit", "--quiet", "--all", "--message", "slow tests")
    return begun


def sleepers(made):
    return subprocess.run(["pgrep", "-f", f"^sleep {made.sleeps}$"], capture_output=True, text=True).stdout.split()


@pytest.fixture
def checking(made):
    """`relay run`, stopped in the middle of Relay's own test run."""
    begun = slow_tests(made)
    made.new_task(TASKS[FIX], "--start")
    run = start_in_background(made, "run", FIX)
    wait_until(begun.exists)
    yield made, run
    run.kill()
    run.wait()
    for left in sleepers(made):
        os.kill(int(left), signal.SIGKILL)


def test_an_abort_while_the_tests_run_is_final(made):
    """The run had read the task before the abort, and used to write it back as in progress."""
    go = made.root / "go"
    folder = made.repos / "slugify"
    (folder / ".relay" / "profile.yaml").write_text(
        f"schema_version: 1\ncommands:\n  test: touch '{made.root}/begun'; while [ ! -e '{go}' ]; do sleep 0.05; done\n")
    made.git(folder, "commit", "--quiet", "--all", "--message", "tests that wait")
    made.new_task(TASKS[FIX], "--start")
    run = start_in_background(made, "run", FIX)
    wait_until((made.root / "begun").exists)
    made.relay("abort", FIX)
    go.touch()
    said, _ = run.communicate(timeout=30)
    assert run.returncode == 1 and "was aborted while this command was working on it" in said
    status = made.status(FIX)
    assert status["task"]["status"] == "abandoned"
    assert [step["phase"] for step in status["history"]] == ["builder"]


def test_an_aborted_task_stays_closed(made):
    made.new_task(TASKS[FIX], "--start")
    made.relay("abort", FIX)
    assert "stays closed" in made.relay("override", FIX, "builder", may_fail=True)
    assert made.status(FIX)["task"]["status"] == "abandoned"


def test_stop_ends_the_tests_relay_was_running(checking):
    made, run = checking
    assert sleepers(made)
    said = made.relay("stop", FIX)
    assert "goes on from the report that is in" in said
    run.wait(timeout=10)
    wait_until(lambda: not sleepers(made))


def test_a_run_that_was_killed_is_not_called_working(checking):
    made, run = checking
    with Dashboard(made) as dashboard:
        assert dashboard.state(FIX) == "running"
        run.kill()
        run.wait()
        overview = lambda: {task["id"]: task["state"] for task in dashboard.get("/api/overview")["tasks"]}[FIX]
        wait_until(lambda: overview() != "running", seconds=5)


class TestNewAgain:
    def test_a_start_that_got_no_further_than_the_checkout_goes_on(self, made):
        made.new_task(TASKS[FIX])
        path = made.home / "worktrees" / "slugify" / FIX
        path.parent.mkdir(parents=True)
        made.git(made.repos / "slugify", "worktree", "add", "-q", "-b", FIX, str(path), "main")
        made.new_task(TASKS[FIX], "--start")  # exactly what the page sends again
        assert made.status(FIX)["task"]["status"] == "in_progress"

    def test_a_branch_name_that_is_taken_leaves_nothing_behind(self, made):
        made.git(made.repos / "slugify", "branch", FIX)
        assert "already has a branch named" in made.new_task(TASKS[FIX], "--start", may_fail=True)
        assert not (made.home / "tasks" / FIX).exists()

    def test_a_task_that_has_started_is_taken(self, made):
        made.new_task(TASKS[FIX], "--start")
        assert "already started" in made.new_task(TASKS[FIX], "--start", may_fail=True)

    def test_a_repository_with_no_commits_is_told_so(self, made):
        empty = made.root / "empty"
        empty.mkdir()
        made.git(empty, "init", "-q", "-b", "main")
        assert "no commits yet" in made.relay("init", str(empty), "--test-command", "true", "--yes")
        said = made.relay("new", "first", "--repo", "empty", "--goal", "x", "--start", may_fail=True)
        assert "no commits yet" in said and "--base" not in said
        assert not (made.home / "tasks" / "first").exists()

    def test_a_profile_nobody_committed_is_told_so(self, made):
        folder = made.repos / "slugify"
        made.git(folder, "rm", "-q", "--cached", ".relay/profile.yaml")
        made.git(folder, "commit", "-q", "-m", "without it")
        assert "Commit it, then try again" in made.new_task(TASKS[FIX], "--start", may_fail=True)


class TestInitWritesOnlyInside:
    @pytest.mark.parametrize("name", [".relay/profile.yaml", ".relay.yaml"])
    def test_a_link_to_nowhere_is_not_followed(self, made, name):
        folder, outside = made.root / "linked", made.root / "outside.yaml"
        (folder / ".relay").mkdir(parents=True)
        made.git(folder, "init", "-q")
        (folder / name).symlink_to(outside)
        said = made.relay("init", str(folder), "--test-command", "true", "--yes", may_fail=True)
        assert "link" in said and not outside.exists()

    def test_a_file_where_the_folder_goes_is_an_error_not_a_crash(self, made):
        folder = made.root / "odd"
        folder.mkdir()
        made.git(folder, "init", "-q")
        (folder / ".relay").write_text("")
        said = made.relay("init", str(folder), "--test-command", "true", "--yes", may_fail=True)
        assert "Error" in said and "Traceback" not in said

    def test_two_projects_cannot_both_have_the_name(self, tmp_path, monkeypatch):
        monkeypatch.setattr(settings, "REGISTRY_PATH", tmp_path / "registry.yaml")
        for name in "ab":
            (tmp_path / name).mkdir()
        registry.register(tmp_path / "a", "mine", may_move=False)
        with pytest.raises(registry.RegistryError, match="already the name"):
            registry.register(tmp_path / "b", "mine", may_move=False)
        assert registry.projects()["mine"] == tmp_path / "a"

    def test_a_registry_that_is_not_yaml_says_which_file(self, tmp_path, monkeypatch):
        monkeypatch.setattr(settings, "REGISTRY_PATH", tmp_path / "registry.yaml")
        settings.REGISTRY_PATH.write_text("repos: {a: : b")
        with pytest.raises(registry.RegistryError, match="registry.yaml"):
            registry.projects()


class TestTheKeptPrompt:
    @pytest.fixture(autouse=True)
    def tasks(self, tmp_path, monkeypatch):
        monkeypatch.setattr(settings, "TASKS_DIR", tmp_path / "tasks")
        (tmp_path / "tasks" / "t").mkdir(parents=True)

    def test_a_link_is_replaced_not_followed(self, tmp_path):
        agents.keep_prompt("t", 1, "first")
        mine = tmp_path / "mine.txt"
        mine.write_text("mine")
        agents.prompt_path("t", 1).unlink()
        agents.prompt_path("t", 1).symlink_to(mine)
        assert agents.kept_prompt("t", 1) is None
        agents.keep_prompt("t", 1, "second")
        assert (mine.read_text(), agents.kept_prompt("t", 1)) == ("mine", "second")
        assert [path.name for path in agents.prompt_path("t", 1).parent.iterdir()] == ["01.md"]


def test_a_role_is_not_told_it_came_from_the_dashboard(monkeypatch):
    monkeypatch.setenv("RELAY_VIA", "dashboard")
    assert "RELAY_VIA" not in agents.role_env(agents.launch_settings("builder", settings.DEFAULT_CONFIG))


@pytest.fixture
def waiting(made):
    made.new_task(TASKS[DESIGN], "--start", "--auto", may_fail=True)
    with Dashboard(made) as dashboard:
        dashboard.made = made
        yield dashboard


class TestWhatWasSeen:
    def decide(self, dashboard, gate, choice="approve"):
        return dashboard.post(f"/api/tasks/{DESIGN}/decide",
                              {"choice": choice, "step": gate["step"], "gate": gate["kind"], "seen": gate["seen"]})

    def test_a_report_that_is_a_pipe_does_not_hang_the_page(self, waiting):
        report = next((waiting.made.home / "tasks" / DESIGN).glob("01-*.md"))
        report.unlink()
        os.mkfifo(report)
        waiting.task(DESIGN)
        assert waiting.get("/api/overview")["tasks"]

    @pytest.mark.parametrize("change", ["another report", "uncommitted", "commit"])
    def test_anything_the_page_showed_counts(self, waiting, change):
        gate = waiting.task(DESIGN)["gate"]
        folder = waiting.made.status(DESIGN)["task"]["worktree_path"]
        if change == "another report":
            brief = waiting.made.home / "tasks" / DESIGN / "brief.md"
            brief.write_text(brief.read_text() + "\nOne more thing.\n")
        elif change == "uncommitted":
            (demo.Path(folder) / "new.txt").write_text("x")
        else:
            waiting.made.git(folder, "commit", "-q", "--allow-empty", "-m", "new")
        answer = self.decide(waiting, gate)
        assert not answer["ok"] and "something changed since you looked" in answer["output"]
        assert waiting.made.status(DESIGN)["approvals"] == []


def test_an_approval_is_only_of_the_commit_that_was_seen(made, monkeypatch):
    """A commit that lands between the check of what was seen and the record."""
    monkeypatch.setenv("RELAY_ACTOR", "Test Owner")   # a build machine has no Git identity
    made.new_task(TASKS[DESIGN], "--start", "--auto", may_fail=True)
    folder = made.status(DESIGN)["task"]["worktree_path"]
    conn = db.connect(made.home / "relay.db")
    try:
        with pytest.raises(db.CheckoutMoved):
            db.record_approval(conn, DESIGN, phase="designer", next_phase="builder", method="override",
                               seen_head="0" * 40)
        with pytest.raises(db.CheckoutMoved):
            audit.approve(conn, DESIGN, "0" * 40)
    finally:
        conn.close()
    assert made.status(DESIGN)["approvals"] == [] and folder


@pytest.mark.parametrize("body", [
    {"id": "x", "project": "slugify", "goal": "a\ud800b", "size": "fix", "risky": "no", "deploy": "no"},
    {"id": "x", "project": "slugify", "goal": "a", "criteria": ["b\0c"], "size": "fix", "risky": "no", "deploy": "no"}])
def test_text_no_command_can_take_is_answered(waiting, body):
    assert waiting.request("/api/tasks", body)[0] == 400


def test_a_huge_change_is_not_read_whole(waiting):
    import dashboard_view
    folder = waiting.made.status(DESIGN)["task"]["worktree_path"]
    (demo.Path(folder) / "big.txt").write_text("0123456789\n" * 700_000)
    waiting.made.git(folder, "add", "big.txt")
    waiting.made.git(folder, "commit", "-q", "-m", "big")
    shown = waiting.get(f"/api/tasks/{DESIGN}/changes?file=big.txt")
    assert shown["cut"] and len(shown["patch"]) == dashboard_view.MOST_PATCH_BYTES


def test_a_role_that_ended_without_a_report_is_told_apart_from_one_at_work(made):
    replace_role(made, "exit 0")
    made.new_task(TASKS[FIX], "--start", "--auto", may_fail=True)
    assert "ended without leaving a report" in " ".join(made.relay("card", FIX).split())
    waiting = " ".join(made.relay("waiting").split())
    assert "Not moving" in waiting and f"relay run {FIX}" in waiting
    shutil.rmtree(made.home / "worktrees" / "slugify" / FIX)
    assert "checkout folder is gone" in " ".join(made.relay("card", FIX).split())


def test_a_mistake_in_a_command_gets_a_short_answer(made):
    said = made.relay("statsu", "x", may_fail=True)
    assert "did you mean 'status'" in said and len(said.splitlines()) <= 3
    assert "Error: No run state for nosuch" in made.relay("status", "nosuch", may_fail=True)


@pytest.mark.parametrize("text", ["roles: [", "just words"])
def test_a_broken_config_is_named_by_every_command(made, text):
    (made.home / "config.yaml").write_text(text)
    for command in (["list"], ["card", FIX], ["new", "x", "--repo", "slugify"], ["dashboard", "--no-open"]):
        said = made.relay(*command, may_fail=True)
        assert "config.yaml" in said and "Traceback" not in said, command
    said = made.relay("doctor", may_fail=True)
    assert "config.yaml" in said and "Traceback" not in said


def test_a_group_macos_will_not_signal_is_over(monkeypatch):
    """macOS answers "not permitted" for a group whose processes have all ended and are not collected yet."""
    def refused(group, number):
        raise PermissionError(1, "Operation not permitted")
    ended = subprocess.Popen(["true"], start_new_session=True)
    monkeypatch.setattr(os, "killpg", refused)
    monkeypatch.setattr(evidence, "TERM_GRACE_SECONDS", 0.2)
    agents._signal_group(ended.pid, signal.SIGTERM)
    evidence._stop_group(ended)
    assert ended.returncode == 0
