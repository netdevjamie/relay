"""`relay rollback`: one switch of the live link back to a kept version,
and that version's role files put back. Nothing is copied and the ledger
is never touched; a version that cannot read the ledger is refused.
"""

import os
import sqlite3
from pathlib import Path

import pytest

import install
from tests.install_fixtures import Sandbox, make_source, marker_lines, wait_for

TASK = "a-task"


@pytest.fixture
def box(tmp_path) -> Sandbox:
    sandbox = Sandbox(tmp_path)
    sandbox.write_config()
    return sandbox


def ok(done) -> str:
    assert done.returncode == 0, done.stdout + done.stderr
    return done.stdout


def files_and_inodes(folder: Path) -> dict[str, int]:
    return {str(path.relative_to(folder)): path.lstat().st_ino for path in sorted(folder.rglob("*"))}


def test_rollback_switches_back_with_one_rename_and_copies_nothing(box, tmp_path, monkeypatch):
    version_a = box.installed(make_source(tmp_path, "a", "A"))
    version_b = box.installed(make_source(tmp_path, "b", "B"))
    versions_before = files_and_inodes(box.relay_home / "versions")
    shared_before = box.shared_sums()
    real_replace, touched = os.replace, []

    def watching_replace(source, target, *arguments, **keywords):
        if Path(target) == box.current:
            touched.append(target)
        return real_replace(source, target, *arguments, **keywords)

    monkeypatch.setattr(os, "replace", watching_replace)
    lines = []
    assert install.roll_back(box.relay_home, box.home, None, out=lines.append) == 0
    monkeypatch.setattr(os, "replace", real_replace)
    assert len(touched) == 1
    assert box.live() == version_a
    assert f"Live: {version_b} -> {version_a}. Role files in {box.agents} are {version_a}'s." in lines
    assert lines[-1] == install.NEW_SESSION_NOTE
    assert files_and_inodes(box.relay_home / "versions") == versions_before
    assert box.shared_sums() == shared_before
    assert marker_lines(box.relay("versions").stdout) == ["marker A"]


def test_rollback_to_a_named_kept_version(box, tmp_path):
    version_a = box.installed(make_source(tmp_path, "a", "A"))
    box.installed(make_source(tmp_path, "b", "B"))
    box.installed(make_source(tmp_path, "c", "C"))
    ok(box.relay("rollback", version_a))
    assert box.live() == version_a
    assert marker_lines(box.relay("versions").stdout) == ["marker A"]


def test_rollback_to_the_live_version_reapplies_its_role_files(box, tmp_path):
    version_a = box.installed(make_source(tmp_path, "a", "A"))
    as_installed = (box.agents / "builder.md").read_bytes()
    (box.agents / "builder.md").write_text("changed by hand\n")
    assert "do not match the live version" in box.relay("versions").stdout
    shown = ok(box.relay("rollback", version_a))
    assert f"{version_a} is already live." in shown
    assert (box.agents / "builder.md").read_bytes() == as_installed
    assert box.live() == version_a


def test_a_process_on_the_version_rolled_away_from_finishes_on_it(box, tmp_path):
    box.installed(make_source(tmp_path, "a", "A"))
    box.installed(make_source(tmp_path, "b", "B"))
    ok(box.relay("recover", "--init"))
    box.write_brief(TASK)
    role_run = box.start_relay("start", TASK, "--auto")
    wait_for(box.signals / "claude-started", role_run)
    rolled = box.relay("rollback")
    (box.signals / "claude-go").touch()
    output, _ = role_run.communicate(timeout=120)
    assert rolled.returncode == 0, rolled.stdout + rolled.stderr
    assert marker_lines(output) == ["marker B"], output
    assert marker_lines(box.relay("list").stdout) == ["marker A"]


def test_rollback_puts_back_that_versions_role_files_and_leaves_other_agents(box, tmp_path):
    source_a = make_source(tmp_path, "a", "A")
    (source_a / "agents" / "arbiter.md").unlink()
    version_a = box.installed(source_a)
    (box.agents / "mine.md").write_text("an agent that is not Relay's\n")
    source_b = make_source(tmp_path, "b", "B")
    (source_b / "agents" / "scout.md").write_text("---\nname: Scout\n---\nB only.\n")
    box.installed(source_b)
    assert (box.agents / "arbiter.md").exists()
    (box.agents / "scout.md").write_text("---\nname: Scout\n---\nChanged by hand.\n")
    shown = ok(box.relay("rollback"))
    shipped_by_a = {path.name: path.read_bytes() for path in (box.version(version_a) / "claude-agents").iterdir()}
    for name, content in shipped_by_a.items():
        assert (box.agents / name).read_bytes() == content
    assert not (box.agents / "arbiter.md").exists(), "a role file only B ships stayed after the rollback"
    assert (box.agents / "mine.md").read_text() == "an agent that is not Relay's\n"
    assert (box.agents / "scout.md").read_text().endswith("Changed by hand.\n")
    assert f"Left {box.agents / 'scout.md'} alone" in shown


def test_rollback_to_a_version_that_cannot_read_the_ledger_is_refused_and_names_the_backup(box, tmp_path):
    version_a = box.installed(make_source(tmp_path, "a", "A"))
    source_b = make_source(tmp_path, "b", "B")
    db_module = source_b / "orchestrator" / "db.py"
    stamp = "LEDGER_VERSION = _UPGRADES[-1].to_version"
    text = db_module.read_text()
    assert stamp in text
    db_module.write_text(text.replace(stamp, "_UPGRADES.append(Upgrade(3, _baseline, True))\n" + stamp))
    version_b = box.installed(source_b)
    ledger = box.make_ledger(version=3)
    for name in ("relay.db.backup-v0-20261101T000000Z", "relay.db.backup-v1-20261110T000000Z",
                 "relay.db.backup-v1-20261111T000000Z", "relay.db.backup-v2-20261120T000000Z"):
        (box.relay_home / name).write_bytes(b"a backup")
    ledger_before = ledger.read_bytes()
    refused = box.relay("rollback", version_a)
    assert refused.returncode == 1
    assert (f"{version_a} reads ledger versions up to 2 and the ledger is at 3. Nothing was changed. "
            f"The newest backup it could read is {box.relay_home / 'relay.db.backup-v2-20261120T000000Z'}") \
        in refused.stdout
    assert box.live() == version_b and ledger.read_bytes() == ledger_before


def test_rollback_checks_the_configured_ledger_and_its_backups(box, tmp_path):
    older = box.installed(make_source(tmp_path, "a", "A"))
    current = box.installed(make_source(tmp_path, "b", "B"))
    box.make_ledger(version=1)
    alternate = tmp_path / "custom.db"
    with sqlite3.connect(alternate) as connection:
        connection.execute("PRAGMA user_version = 3")
    connection.close()
    backup = tmp_path / "custom.db.backup-v1-20261222T120000Z"
    backup.touch()
    (box.relay_home / "relay.db.backup-v1-20261222T130000Z").touch()

    result = box.relay("rollback", older, RELAY_DB_PATH=str(alternate))
    assert result.returncode == 1
    assert "the ledger is at 3" in result.stdout and str(backup) in result.stdout
    assert box.live() == current


@pytest.mark.parametrize("target, refusal", [
    ("20200101T000000Z-gone", "20200101T000000Z-gone is not kept (kept: "),
    ("../../escape", "That is not a version id"),
    ("", "That is not a version id"),
    ("20200101T000000Z-" + "a" * 500, "That is not a version id"),
    ("20200101T000000Z-x\nRelay: forged", "That is not a version id"),
])
def test_rollback_to_a_version_no_longer_kept_is_refused(box, tmp_path, target, refusal):
    version_a = box.installed(make_source(tmp_path, "a", "A"))
    refused = box.relay("rollback", target)
    assert refused.returncode == 1 and refusal in refused.stdout
    assert "Nothing was changed." in refused.stdout and "forged" not in refused.stdout
    assert box.live() == version_a


def test_rollback_runs_from_an_older_versions_wrapper_when_the_live_one_cannot_start(box, tmp_path):
    version_a = box.installed(make_source(tmp_path, "a", "A"))
    version_b = box.installed(make_source(tmp_path, "b", "B"))
    broken = box.version(version_b) / "orchestrator" / "relay_main.py"
    broken.chmod(0o644)
    broken.write_text("raise SystemExit('version B cannot start')\n")
    assert box.relay("versions").returncode != 0
    ok(box.relay("rollback", version_a, program=box.version(version_a) / "relay"))
    assert box.live() == version_a
    assert marker_lines(ok(box.relay("versions"))) == ["marker A"]


def test_rollback_on_a_home_that_is_not_versioned_is_refused(tmp_path):
    lines = []
    assert install.roll_back(tmp_path, tmp_path, None, out=lines.append) == 1
    assert "not versioned yet" in lines[0]
