"""Tests for `relay doctor` (orchestrator/doctor.py): what each check says
about a sound install, and about each way one breaks."""

import hashlib
import json
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import db
import doctor
import install_layout
import relay
import settings
from doctor import Severity

VERSION = "20260101T000000Z-0123456789ab"


@pytest.fixture
def home(tmp_path, monkeypatch):
    """A sound install in a temporary folder: a live version, its role
    files, one registered repository and an empty ledger."""
    relay_home = tmp_path / "relay-home"
    version = install_layout.version_dir(relay_home, VERSION)
    shipped = version / install_layout.CLAUDE_AGENTS
    shipped.mkdir(parents=True)
    (shipped / "Builder.md").write_text("Build it.\n")
    (version / install_layout.MANIFEST).write_text(json.dumps({"id": VERSION}))
    (relay_home / install_layout.CURRENT).symlink_to(f"{install_layout.VERSIONS}/{VERSION}")

    owner = tmp_path / "owner"
    install_layout.agents_folder(owner).mkdir(parents=True)
    shutil.copy(shipped / "Builder.md", install_layout.agents_folder(owner))
    monkeypatch.setattr(Path, "home", lambda: owner)

    repo = tmp_path / "repo"
    subprocess.run(["git", "init", "-q", str(repo)], check=True)
    (relay_home / "registry.yaml").write_text(
        f"repos:\n  app: {repo}\ntest_setups:\n  app:\n    path: {repo}\n    no_tests_on_purpose: '2026-01-02'\n")
    (relay_home / "config.yaml").write_text("persistence_backend: sqlite\n")

    monkeypatch.setattr(settings, "RELAY_HOME", relay_home)
    monkeypatch.setattr(settings, "CONFIG_PATH", relay_home / "config.yaml")
    monkeypatch.setattr(settings, "LEGACY_CONFIG_PATH", relay_home / "no-legacy-config")
    monkeypatch.setattr(settings, "REGISTRY_PATH", relay_home / "registry.yaml")
    monkeypatch.setattr(settings, "_db_connection", None)
    monkeypatch.setattr(shutil, "which", lambda name: f"/bin/{name}")
    settings.configure_ledger()
    db.init_database(install_layout.ledger_path(relay_home)).close()
    yield relay_home
    if settings._db_connection is not None:
        settings._db_connection.close()


def add_task(relay_home: Path, task_id: str, worktree: Path, status: str = "in_progress") -> None:
    conn = db.connect_existing(install_layout.ledger_path(relay_home))
    with conn:
        db.create_task(conn, task_id, repo="app")
        conn.execute("UPDATE tasks SET worktree_path = ?, status = ? WHERE task_id = ?",
                     (str(worktree), status, task_id))
    conn.close()


def only(findings: list) -> doctor.Finding:
    [finding] = findings
    return finding


def test_a_sound_install_passes_every_check_and_nothing_is_written(home, capsys):
    ledger = install_layout.ledger_path(home)
    before = hashlib.sha256(ledger.read_bytes()).hexdigest()
    assert doctor.run_doctor() == 0
    printed = capsys.readouterr().out
    assert [line.split()[0] for line in printed.splitlines()[:7]] == ["OK"] * 7, printed
    assert printed.endswith("0 errors, 0 warnings.\n")
    assert hashlib.sha256(ledger.read_bytes()).hexdigest() == before


def test_a_python_that_cannot_read_xml_is_an_error(monkeypatch):
    import xml.etree.ElementTree as ElementTree

    def no_expat(text):
        raise ImportError("No module named expat")
    monkeypatch.setattr(ElementTree, "fromstring", no_expat)
    finding = only(doctor.check_python())
    assert finding.severity is Severity.ERROR and "cannot read XML" in finding.message


def test_a_python_too_old_is_an_error(monkeypatch):
    monkeypatch.setattr(sys, "version_info", (3, 9, 6))
    finding = only(doctor.check_python())
    assert finding.severity is Severity.ERROR and "3.9.6" in finding.message


@pytest.mark.parametrize("missing, severity", [("git", Severity.ERROR), ("claude", Severity.WARN)])
def test_a_missing_program_is_named(monkeypatch, missing, severity):
    monkeypatch.setattr(shutil, "which", lambda name: None if name == missing else f"/bin/{name}")
    finding = only(doctor.check_programs())
    assert finding.severity is severity and finding.message.startswith(missing)


@pytest.mark.parametrize("text", ["roles: [", "persistence_backend: postgres\n", "just words\n"])
def test_a_config_that_cannot_be_used_is_an_error(home, text):
    settings.CONFIG_PATH.write_text(text)
    assert only(doctor.check_config()).severity is Severity.ERROR


@pytest.mark.parametrize("change", ["edited", "removed"])
def test_a_role_file_that_is_not_the_live_versions_is_an_error(home, change):
    installed = install_layout.agents_folder(Path.home()) / "Builder.md"
    installed.write_text("Something else.\n") if change == "edited" else installed.unlink()
    finding = only(doctor.check_install())
    assert finding.severity is Severity.ERROR and "Builder.md" in finding.message


def test_a_live_version_without_its_manifest_is_an_error(home):
    (install_layout.version_dir(home, VERSION) / install_layout.MANIFEST).unlink()
    assert only(doctor.check_install()).severity is Severity.ERROR


def test_a_home_with_no_live_version_is_a_warning(home):
    (home / install_layout.CURRENT).unlink()
    assert only(doctor.check_install()).severity is Severity.WARN


def test_a_registered_folder_that_is_gone_is_named(home, tmp_path):
    settings.REGISTRY_PATH.write_text(f"repos:\n  app: {tmp_path / 'repo'}\n  moved: {tmp_path / 'nowhere'}\n")
    finding = only(doctor.check_registry())
    assert finding.severity is Severity.WARN
    assert "moved" in finding.message and "app (" not in finding.message


def test_a_registry_that_is_not_yaml_is_an_error(home):
    settings.REGISTRY_PATH.write_text("repos: [")
    assert only(doctor.check_registry()).severity is Severity.ERROR


def test_a_missing_ledger_is_an_error_and_is_not_made(home):
    ledger = install_layout.ledger_path(home)
    ledger.unlink()
    finding = only(doctor.check_ledger())
    assert finding.severity is Severity.ERROR and "recover --init" in finding.fix
    assert not ledger.exists()


def test_an_event_removed_from_the_ledger_is_an_error(home, tmp_path):
    add_task(home, "one", tmp_path)
    conn = db.connect_existing(install_layout.ledger_path(home))
    db.record_event(conn, "one", "note", {"text": "first"})
    db.record_event(conn, "one", "note", {"text": "second"})
    for (name,) in conn.execute("SELECT name FROM sqlite_master WHERE type='trigger'").fetchall():
        conn.execute(f'DROP TRIGGER "{name}"')
    conn.execute("DELETE FROM events WHERE id = (SELECT min(id) FROM events)")
    conn.commit()
    conn.close()
    finding = only(doctor.check_ledger())
    assert finding.severity is Severity.ERROR and "chain" in finding.message


def test_only_an_open_task_whose_checkout_is_gone_is_named(home, tmp_path):
    add_task(home, "still-there", tmp_path)
    add_task(home, "lost", tmp_path / "gone")
    add_task(home, "finished", tmp_path / "gone-too", status="completed")
    warning, summary = doctor.check_ledger()
    assert (warning.severity, summary.severity) == (Severity.WARN, Severity.OK)
    assert "lost" in warning.message and "still-there" not in warning.message and "finished" not in warning.message
    assert "relay abort lost" in warning.fix


def test_a_check_that_breaks_is_an_error_and_the_rest_still_run(capsys):
    def breaks():
        raise RuntimeError("not foreseen")
    assert doctor.run_doctor((("first", breaks), ("second", lambda: doctor.ok("fine")))) == 1
    printed = capsys.readouterr().out
    assert "ERROR  first: the check itself failed: RuntimeError: not foreseen" in printed
    assert "OK     second: fine" in printed


def test_a_warning_alone_does_not_fail_the_command():
    assert doctor.run_doctor((("one", lambda: doctor.warn("look at this")),)) == 0


def test_the_command_runs_when_the_config_cannot_be_read(home, monkeypatch, capsys):
    settings.CONFIG_PATH.write_text("roles: [")
    monkeypatch.setattr(sys, "argv", ["relay", "doctor"])
    with pytest.raises(SystemExit) as ended:
        relay.main()
    assert ended.value.code == 1
    assert "ERROR  config:" in capsys.readouterr().out


def test_a_new_install_has_no_ledger_and_that_is_fine(home, monkeypatch, tmp_path):
    (home / "relay.db").unlink()
    settings.REGISTRY_PATH.write_text("repos: {}\n")
    monkeypatch.setattr(settings, "TASKS_DIR", tmp_path / "tasks")
    monkeypatch.setattr(settings, "_db_connection", None)
    assert only(doctor.check_ledger()).severity is Severity.OK
    (tmp_path / "tasks" / "a-task").mkdir(parents=True)
    assert only(doctor.check_ledger()).severity is Severity.ERROR
