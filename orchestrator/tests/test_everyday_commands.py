"""init, new, run, resume and stop, as typed: from a repository Relay has
never seen to a finished task, and what happens when a role dies."""

import json
import subprocess
import sys
import time

import pytest

import demo
import onboarding
import registry
import settings
import task_lock
from tests.demo_fixtures import TASKS, replace_role, workspace


@pytest.fixture
def made(tmp_path):
    return workspace(tmp_path / "a home with spaces", "slugify")


def events(made, task_id, kind):
    import sqlite3
    conn = sqlite3.connect(made.home / "relay.db")
    try:
        return [json.loads(row[0]) for row in conn.execute(
            "SELECT payload FROM events WHERE task_id = ? AND event_type = ? ORDER BY id", (task_id, kind))]
    finally:
        conn.close()


def start_in_background(made, *arguments):
    return subprocess.Popen([sys.executable, str(demo.ORCHESTRATOR / "relay.py"), *arguments], env=made.env,
                            cwd=made.root, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)


def wait_until(condition, seconds=20):
    until = time.monotonic() + seconds
    while not condition():
        assert time.monotonic() < until, "it never happened"
        time.sleep(0.05)


class TestInit:
    def test_a_repository_is_ready_after_one_command(self, tmp_path):
        made = workspace(tmp_path)
        repo = tmp_path / "My Project"
        repo.mkdir()
        (repo / "test_it.py").write_text("def test_it():\n    pass\n")
        made.git(repo, "init", "--quiet", "--initial-branch", "main")
        said = made.relay("init", str(repo), "--alias", "mine", "--test-command", "true", "--yes")
        assert "mine" in said
        assert json.loads(made.relay("profile", "mine", "--json"))["valid"] is True
        assert json.loads(made.relay("list", "--json"))["tasks"] == []

    def test_a_second_init_keeps_the_owners_profile(self, made):
        profile = made.repos / "slugify" / ".relay" / "profile.yaml"
        profile.write_text(profile.read_text() + "# my own line\n")
        made.relay("init", str(made.repos / "slugify"), "--yes")
        assert "# my own line" in profile.read_text()

    def test_a_folder_that_is_no_repository_is_refused(self, made, tmp_path):
        plain = tmp_path / "plain"
        plain.mkdir()
        with pytest.raises(demo.DemoFailed, match="git"):
            made.relay("init", str(plain), "--yes")

    @pytest.mark.parametrize("files, command", [
        ({"package.json": '{"scripts": {"test": "vitest run"}}'}, "npm test"),
        ({"Cargo.toml": ""}, "cargo test"), ({"go.mod": ""}, "go test ./..."), ({"README.md": ""}, None)])
    def test_the_test_command_is_a_guess_from_the_files_or_nothing(self, tmp_path, files, command):
        for name, text in files.items():
            (tmp_path / name).write_text(text)
        guess = onboarding.guess_test_command(tmp_path)
        assert (guess and guess.command) == command


class TestRegistry:
    def test_registrations_at_once_all_stay(self, made):
        folders = []
        for number in range(6):
            repo = made.root / f"repo-{number}"
            repo.mkdir()
            made.git(repo, "init", "--quiet", "--initial-branch", "main")
            folders.append(repo)
        running = [start_in_background(made, "register", str(repo)) for repo in folders]
        assert [process.wait(timeout=60) for process in running] == [0] * 6
        for process in running:
            process.stdout.close()
        listed = (made.home / "registry.yaml").read_text()
        assert all(f"repo-{number}:" in listed for number in range(6))

    def test_a_registry_nobody_can_read_is_not_overwritten(self, tmp_path, monkeypatch):
        path = tmp_path / "registry.yaml"
        path.write_text("- not\n- a mapping\n")
        monkeypatch.setattr(settings, "REGISTRY_PATH", path)
        with pytest.raises(registry.RegistryError):
            registry.register(tmp_path, "one")
        assert path.read_text() == "- not\n- a mapping\n"


class TestNew:
    def test_a_brief_is_never_replaced(self, made):
        made.new_task(TASKS["cap-slug-length"])
        with pytest.raises(demo.DemoFailed, match="already has a brief"):
            made.new_task({**TASKS["cap-slug-length"], "goal": "Something else."})
        made.new_task(TASKS["cap-slug-length"])  # the very same request is the same brief

    @pytest.mark.parametrize("name", ["../outside", "a b", "-flag", "x.lock"])
    def test_a_name_that_is_no_task_id_is_refused(self, made, name):
        with pytest.raises(demo.DemoFailed):
            made.relay("new", "--repo", "slugify", "--goal", "x", "--", name)
        assert not (made.home / "outside").exists()

    def test_the_task_gets_a_checkout_of_its_own(self, made):
        made.new_task(TASKS["cap-slug-length"], "--start")
        task = made.status("cap-slug-length")["task"]
        assert task["branch"] == "cap-slug-length"
        assert task["worktree_path"].startswith(str(made.home))

    def test_new_start_auto_prints_next_run_hint(self, made):
        said = made.new_task(TASKS["cap-slug-length"], "--start", "--auto")
        assert "Next: relay run cap-slug-length" in said


class TestRun:
    def test_run_goes_on_until_the_owner_is_needed_or_the_task_is_done(self, made):
        made.new_task(TASKS["cap-slug-length"], "--start")
        made.relay("run", "cap-slug-length")
        assert made.status("cap-slug-length")["task"]["status"] == "completed"
        made.new_task(TASKS["add-command-line"], "--start")
        assert "waits for your decision" in made.relay("run", "add-command-line")
        assert made.status("add-command-line")["approvals"] == []

    def test_a_role_that_leaves_no_report_is_started_once_and_not_for_ever(self, made):
        """Found in the dashboard's activity list: the role ended with exit
        code 0 and no report, and `relay run` handed it the step 60 times."""
        started = made.root / "started"
        replace_role(made, f'echo x >> "{started}"')
        made.new_task(TASKS["cap-slug-length"], "--start")
        assert "without leaving a report" in made.relay("run", "cap-slug-length", may_fail=True)
        assert started.read_text().count("x") == 1

    def test_a_resumed_step_is_the_same_step_with_the_same_prompt(self, made):
        prompts = made.root / "prompts"
        prompts.mkdir()
        replace_role(made, f'n=$(ls "{prompts}" | wc -l | tr -d " "); printf "%s" "$*" > "{prompts}/$n"')
        made.new_task(TASKS["cap-slug-length"], "--start")
        for _ in range(2):
            made.relay("resume", "cap-slug-length", "--auto", may_fail=True)
        first, second = (prompts / "0").read_text(), (prompts / "1").read_text()
        assert first == second and "cap-slug-length" in first
        status = made.status("cap-slug-length")
        assert len(status["history"]) == 1
        assert status["approvals"] == []

    def test_a_checkout_that_is_gone_is_said_with_the_way_back(self, made):
        import shutil
        made.new_task(TASKS["cap-slug-length"], "--start")
        shutil.rmtree(made.status("cap-slug-length")["task"]["worktree_path"])
        said = made.relay("run", "cap-slug-length", may_fail=True)
        assert "checkout is gone" in said and "still on branch 'cap-slug-length'" in said
        assert "worktree add" in made.relay("doctor", may_fail=True)
        command = next(line.strip() for line in said.splitlines() if "worktree add" in line)
        subprocess.run(command, shell=True, check=True, capture_output=True, env=made.env)
        made.relay("run", "cap-slug-length")
        assert made.status("cap-slug-length")["task"]["status"] == "completed"


class TestOneAtATimeAndStop:
    def test_a_second_command_on_the_same_task_is_refused_and_stop_ends_the_first(self, made):
        replace_role(made, f'echo started > "{made.root}/role"; exec sleep 60')
        made.new_task(TASKS["cap-slug-length"], "--start")
        first = start_in_background(made, "run", "cap-slug-length")
        try:
            wait_until((made.root / "role").exists)
            assert subprocess.run([sys.executable, str(demo.ORCHESTRATOR / "relay.py"), "run", "cap-slug-length"],
                                  env=made.env, capture_output=True).returncode != 0
            assert (made.root / "role").exists()
            assert "Nothing was decided" in made.relay("stop", "cap-slug-length")
            assert first.wait(timeout=20) != 0
        finally:
            first.kill()
            first.stdout.close()
        assert events(made, "cap-slug-length", "role_ended")[-1].get("stopped") is True
        status = made.status("cap-slug-length")
        assert (status["task"]["status"], len(status["history"])) == ("in_progress", 1)

    def test_there_is_nothing_to_stop(self, made):
        made.new_task(TASKS["cap-slug-length"], "--start")
        assert "Nothing to stop" in made.relay("stop", "cap-slug-length", may_fail=True)

    def test_the_lock_is_let_go_when_its_holder_ends(self, tmp_path):
        with task_lock.held(tmp_path, "a-task"):
            with pytest.raises(task_lock.TaskBusy):
                with task_lock.held(tmp_path, "a-task"):
                    pass
        with task_lock.held(tmp_path, "a-task"):
            pass


def test_the_version_is_printed(made):
    from version import VERSION
    assert made.relay("--version").strip() == f"relay {VERSION}"
