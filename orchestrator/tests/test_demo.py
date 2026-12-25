"""`relay demo` keeps its promises: a real failure is caught, the design
gate is left alone, and nothing outside its own folder is touched."""

import os
import subprocess
import sys
from pathlib import Path

import demo
from demo_scenarios import ALL_TASKS, PROJECTS, SCRIPTS


def test_the_demo_runs_with_nothing_but_git_and_python(tmp_path):
    """No Claude Code, no Relay home and no credentials: a new computer.
    Its temporary folder has a space in its name, as some do."""
    home, temporary = tmp_path / "home", tmp_path / "a temp folder"
    home.mkdir()
    temporary.mkdir()
    env = {"PATH": "/usr/bin:/bin:/usr/sbin:/sbin", "HOME": str(home), "TMPDIR": str(temporary),
           "RELAY_HOME": str(home / "relay"), "PYTHONDONTWRITEBYTECODE": "1"}
    done = subprocess.run([sys.executable, str(demo.ORCHESTRATOR / "relay.py"), "demo"], env=env, cwd=tmp_path,
                          capture_output=True, text=True, timeout=120)
    assert done.returncode == 0, done.stdout + done.stderr
    assert "FAILED. Back to the Builder." in done.stdout
    assert ": PASSED" in done.stdout
    assert "0 approvals recorded" in done.stdout
    assert "Verified" in done.stdout
    assert list(home.iterdir()) == [], "the demo wrote in the home folder"
    assert list(temporary.iterdir()) == [], "the demo left files behind"


def test_every_scripted_role_says_it_is_a_script(tmp_path):
    import demo_role
    script = {"verdict": "approved", "title": "A title", "summary": "A summary."}
    text = demo_role.report(script, task="a-task", phase="reviewer", step="3")
    assert demo_role.SAID_BY_THE_DEMO in text


def test_the_scripts_fit_the_tasks():
    ids = [task["id"] for task in ALL_TASKS]
    assert len(set(ids)) == len(ids)
    assert set(SCRIPTS) == set(ids)
    assert {task["repo"] for task in ALL_TASKS} == set(PROJECTS)


def test_the_demo_takes_nothing_of_the_owners_environment(monkeypatch, tmp_path):
    for name in ("RELAY_HOME", "RELAY_DB_PATH", "GIT_DIR", "CLAUDE_CONFIG_DIR"):
        monkeypatch.setenv(name, "/the/owners/own")
    env = demo.Workspace(Path(tmp_path)).env
    assert "/the/owners/own" not in env.values()
    assert env["GIT_CONFIG_GLOBAL"] == os.devnull
