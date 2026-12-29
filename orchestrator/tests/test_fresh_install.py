"""A fresh install keeps its tasks in the SQLite ledger from the first task.

The installer (orchestrator/install.py, which setup.sh runs) writes
config.example.yaml to the shared RELAY_HOME/config.yaml when the install
has no config, so the example decides the backend of every new install.
An install that already has a config.yaml keeps it, and Relay's own
default stays the files backend, so upgrading never moves an existing
install to another backend.

The walk here is the quick start's, run through the real command line
(orchestrator/relay.py in a child process) with RELAY_HOME and HOME set to
a folder the test makes. Nothing under the real home folder is read or
written.
"""

import os
import sqlite3
import subprocess
import sys
from pathlib import Path

import db
import evidence
import install
import settings
from tests.git_fixtures import commit_all, git, write_profile

ORCHESTRATOR = Path(__file__).resolve().parents[1]
EXAMPLE_CONFIG = ORCHESTRATOR / "config.example.yaml"
TASK_ID = "first-task"


def test_the_example_config_keeps_tasks_in_the_sqlite_ledger(monkeypatch):
    monkeypatch.setattr(settings, "CONFIG_PATH", EXAMPLE_CONFIG)
    assert settings.load_config()["persistence_backend"] == "sqlite"


def test_an_install_whose_config_names_no_backend_stays_on_the_files_backend(tmp_path, monkeypatch):
    """Every install made from the example before it named a backend has a
    config.yaml without the key. An install never replaces that file, so
    Relay's own default is what keeps such an install on files."""
    older_config = tmp_path / "config.yaml"
    older_config.write_text("max_retries: 3\nauto_invoke: false\n")
    monkeypatch.setattr(settings, "CONFIG_PATH", older_config)
    assert settings.load_config()["persistence_backend"] == "files"


def test_new_code_on_a_home_not_moved_yet_reads_the_config_at_the_old_path(tmp_path, monkeypatch):
    """Before the first versioned install moves it, the config is
    RELAY_HOME/orchestrator/config.yaml; new code run against such a home
    must not fall back to the defaults (the files backend)."""
    legacy = tmp_path / "orchestrator" / "config.yaml"
    legacy.parent.mkdir()
    legacy.write_text("persistence_backend: sqlite\n")
    monkeypatch.setattr(settings, "CONFIG_PATH", tmp_path / "config.yaml")
    monkeypatch.setattr(settings, "LEGACY_CONFIG_PATH", legacy)
    assert settings.load_config()["persistence_backend"] == "sqlite"
    (tmp_path / "config.yaml").write_text("persistence_backend: files\n")
    assert settings.load_config()["persistence_backend"] == "files", "the shared config must win"


def fresh_install(relay_home: Path) -> None:
    """What an install leaves that the commands read: the shared config and
    the empty registry, made by the installer's own step for a home that
    has neither, and the task folder."""
    relay_home.mkdir(parents=True)
    install.make_shared_files_if_missing(ORCHESTRATOR.parent, relay_home, out=lambda line: None)
    assert (relay_home / "config.yaml").read_bytes() == EXAMPLE_CONFIG.read_bytes(), \
        "the installer no longer makes config.yaml from the example"
    assert (relay_home / "registry.yaml").read_text() == "repos: {}\n"
    (relay_home / "tasks").mkdir()


def test_an_install_never_replaces_a_config_or_registry_it_finds(tmp_path):
    (tmp_path / "config.yaml").write_text("max_retries: 3\n")
    (tmp_path / "orchestrator").mkdir()
    (tmp_path / "registry.yaml").write_text("repos: {a: /a}\n")
    install.make_shared_files_if_missing(ORCHESTRATOR.parent, tmp_path, out=lambda line: None)
    assert (tmp_path / "config.yaml").read_text() == "max_retries: 3\n"
    assert (tmp_path / "registry.yaml").read_text() == "repos: {a: /a}\n"
    (tmp_path / "config.yaml").unlink()
    (tmp_path / "orchestrator" / "config.yaml").write_text("max_retries: 4\n")
    install.make_shared_files_if_missing(ORCHESTRATOR.parent, tmp_path, out=lambda line: None)
    assert not (tmp_path / "config.yaml").exists(), "a config at the old path was shadowed by the example"


def relay(home: Path, relay_home: Path, cwd: Path, *arguments: str) -> subprocess.CompletedProcess:
    environment = {"HOME": str(home), "RELAY_HOME": str(relay_home), "PATH": os.environ["PATH"],
                   "PYTHONDONTWRITEBYTECODE": "1"}
    return subprocess.run([sys.executable, str(ORCHESTRATOR / "relay.py"), *arguments],
                          cwd=cwd, env=environment, capture_output=True, text=True, timeout=120)


def sample_repo(path: Path) -> Path:
    """A repo on `main` whose one unittest test passes."""
    path.mkdir()
    git(path, "init", "-q", "-b", "main")
    write_profile(path, "python3 -m unittest -q")
    (path / "test_sample.py").write_text(
        "import unittest\n\n\nclass Sample(unittest.TestCase):\n"
        "    def test_it_runs(self):\n        self.assertTrue(True)\n")
    commit_all(path, "Sample app")
    return path


def events_in(ledger: Path) -> list[dict]:
    connection = sqlite3.connect(str(ledger))
    connection.row_factory = sqlite3.Row
    try:
        return db.get_events(connection, TASK_ID)
    finally:
        connection.close()


def test_a_fresh_install_records_events_and_runs_the_tests_on_its_first_task(tmp_path):
    home = tmp_path / "home"
    home.mkdir()
    relay_home = home / "Projects" / ".relay"
    fresh_install(relay_home)
    repo = sample_repo(home / "sample")

    def run(*arguments: str) -> str:
        done = relay(home, relay_home, repo, *arguments)
        assert done.returncode == 0, f"relay {' '.join(arguments)}:\n{done.stdout}{done.stderr}"
        return done.stdout

    run("recover", "--init")
    ledger = relay_home / "relay.db"
    assert ledger.exists(), "relay recover --init made no ledger on a fresh install"

    run("register", str(repo), "--alias", "sample")
    commit_all(repo, "Register")
    assert "tests set up: python3 -m unittest -q (1 test passed on" in run("profile", "sample", "--accept").lower()
    git(repo, "switch", "-q", "-c", TASK_ID)
    task_folder = relay_home / "tasks" / TASK_ID
    task_folder.mkdir()
    (task_folder / "brief.md").write_text(
        "---\nsize: fix\nrisky: no\ndeploy: no\n---\n# Task Brief: a first task\n")
    run("start", TASK_ID, "--repo", "sample")
    assert db.EVENT_TASK_CREATED in [event["event_type"] for event in events_in(ledger)]

    (task_folder / "01-builder.md").write_text(
        f"---\ntask_id: {TASK_ID}\nphase: builder\nstep: 1\nverdict: ready-for-review\n---\n\nBuilt.\n")
    run("next", TASK_ID)
    test_runs = [event for event in events_in(ledger) if event["event_type"] == db.EVENT_TEST_RUN]
    assert [run["payload"]["outcome"] for run in test_runs] == [evidence.OUTCOME_PASSED]


def test_setup_passes_over_a_python_that_is_too_old(tmp_path):
    """macOS comes with a python3 that is 3.9: setup takes a newer one beside it, or says so."""
    def stand_in(name, body):
        (tmp_path / name).write_text(f"#!/bin/sh\n{body}\n")
        (tmp_path / name).chmod(0o755)

    def setup():
        done = subprocess.run(["/bin/bash", str(ORCHESTRATOR.parent / "setup.sh")], capture_output=True, text=True,
                              env={"HOME": str(tmp_path), "PATH": f"{tmp_path}:/nowhere"})
        return done.returncode, done.stdout

    stand_in("dirname", 'exec /usr/bin/dirname "$@"')
    stand_in("python3", 'case "$*" in *--version*) echo Python 3.9.6;; *) exit 1;; esac')
    code, said = setup()
    assert code == 1 and "3.11 or newer" in said and "Python 3.9.6" in said
    stand_in("python3.12", 'case "$*" in *install.py*) echo installing with 3.12;; esac')
    assert setup() == (0, "installing with 3.12\n")
