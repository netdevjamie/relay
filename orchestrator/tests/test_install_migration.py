"""The first install with versioned installs moves a home laid out the old
way (code copied straight into RELAY_HOME/orchestrator, as ./setup.sh at
faca3ed leaves it) to the versioned layout, safely while old processes and
roles run, and keeps the old code as a version to roll back to.

The old install here is install_fixtures' stand-in: its relay.py says
`in-place`, reads the config by the old path, and for `wait` holds until
told and then imports a module from its own folder.
"""

import os
import subprocess
from pathlib import Path

import pytest

import install
import install_layout
from tests.install_fixtures import (IN_PLACE_MAIN, Sandbox, fake_dependencies, hook_command,
                                    make_source, marker_lines, sha256_of, wait_for)
from tests.test_install_switch import PathWatcher


@pytest.fixture
def box(tmp_path) -> Sandbox:
    sandbox = Sandbox(tmp_path)
    sandbox.in_place_install()
    return sandbox


@pytest.fixture
def source_b(tmp_path):
    return make_source(tmp_path, "checkout-b", "B")


def ok(done) -> str:
    assert done.returncode == 0, done.stdout + done.stderr
    return done.stdout


def in_place_id(box: Sandbox) -> str:
    (found,) = [version for version in box.kept() if version.endswith("-in-place")]
    return found


def old_shared_sums(box: Sandbox) -> dict[str, str]:
    """The shared files before the move: the config still at its old path."""
    sums = box.shared_sums()
    sums["config"] = sha256_of(box.relay_home / "orchestrator" / "config.yaml")
    return sums


def test_an_in_place_install_becomes_versioned_and_keeps_its_code_as_a_version(box, source_b):
    before = old_shared_sums(box)
    output = ok(box.setup(source_b))
    pre = in_place_id(box)
    assert pre == "20261101T000000Z-in-place"
    assert f"Kept the code installed in place as version {pre}" in output
    assert f"Your config is now {box.relay_home / 'config.yaml'} (the old path links to it)." in output
    assert (box.version(pre) / "orchestrator" / "relay.py").read_text() == IN_PLACE_MAIN
    manifest = install_layout.read_manifest(box.version(pre))
    assert (manifest["layout"], manifest["ledger_version"], manifest["commit"]) == ("in-place", 1, None)
    assert box.live() != pre and box.kept() == sorted([pre, box.live()])
    after = box.shared_sums()
    after["config"] = after.pop("config.yaml")
    assert after == before, "the move changed a shared file"
    assert marker_lines(ok(box.relay("versions"))) == ["marker B"]


def test_an_in_place_relay_process_and_role_run_across_the_migration_on_the_old_code(box, source_b):
    old_run = box.start_relay("wait", str(box.signals))
    wait_for(box.signals / "old-started", old_run)
    old_role_hook = hook_command(box.agents / "designer.md")
    assert "/.relay}/hooks/" in old_role_hook
    ok(box.setup(source_b))
    report = box.relay_home / "tasks" / "some-task" / "02-architect.md"
    call = ('{"tool_name": "Write", "tool_input": {"file_path": "%s", "content": "x"}}' % report)
    guarded = subprocess.run(["bash", "-c", old_role_hook], input=call, env=box.environment(),
                             capture_output=True, text=True, timeout=60)
    assert "hook-marker in-place" in guarded.stderr and guarded.returncode == 0, guarded.stderr
    (box.signals / "old-go").touch()
    output, _ = old_run.communicate(timeout=120)
    assert marker_lines(output) == ["marker in-place"], output
    assert old_run.returncode == 0, output
    assert marker_lines(ok(box.relay("versions"))) == ["marker B"]


def test_paths_never_go_missing_or_mix_during_the_migration(box, source_b):
    paths = [box.command, box.relay_home / "relay", box.relay_home / "hooks" / "only-write-reports.sh",
             box.relay_home / "orchestrator" / "config.yaml", box.relay_home / "registry.yaml",
             box.relay_home / "relay.db", box.relay_home / "tasks", box.relay_home / "locks"]
    runs = []
    with PathWatcher(box, paths, [box.command, box.relay_home / "relay"]) as watcher:
        installing = box.start_setup(source_b)
        while installing.poll() is None:
            runs.append(box.relay("versions").returncode)
        output, _ = installing.communicate(timeout=60)
    assert installing.returncode == 0, output
    assert watcher.problems == []
    assert watcher.looks > 0 and runs and set(runs) == {0}


STOPS = list(install.MIGRATION_STEPS) + ["switch_live"]


class Stopped(BaseException):
    """Stands in for a kill right after a step."""


@pytest.mark.parametrize("stop_after", STOPS)
def test_a_migration_stopped_after_each_step_leaves_relay_working_and_a_rerun_completes(
        box, tmp_path, monkeypatch, stop_after):
    monkeypatch.setattr(install, "make_dependencies", fake_dependencies)
    owner = install if hasattr(install, stop_after) else install_layout
    real_step = getattr(owner, stop_after)

    def step_then_stop(*arguments, **keywords):
        real_step(*arguments, **keywords)
        raise Stopped(stop_after)

    monkeypatch.setattr(owner, stop_after, step_then_stop)
    source = make_source(tmp_path, "checkout")
    with pytest.raises(Stopped):
        install.install(source, box.relay_home, box.home, out=lambda line: None)
    monkeypatch.setattr(owner, stop_after, real_step)
    kept_in_place = [version for version in box.kept() if version.endswith("-in-place")]

    assert box.relay("versions").returncode == 0, "relay stopped working after " + stop_after
    assert (box.relay_home / "orchestrator" / "config.yaml").read_text().startswith("persistence_backend")
    assert install.install(source, box.relay_home, box.home, out=lambda line: None) == 0
    assert [version for version in box.kept() if version.endswith("-in-place")] == kept_in_place, (
        "the rerun did not finish the move with the in-place version the stopped run made")
    assert not box.live().endswith("-in-place")
    assert (box.relay_home / "orchestrator" / "config.yaml").is_symlink()
    assert ok(box.relay("versions")).startswith(f"This command ran on {box.live()}")


def test_a_killed_migration_leaves_the_old_relay_working(box, source_b):
    installing = box.start_setup(source_b, STAND_IN_UV_WAIT=str(box.signals))
    wait_for(box.signals / "uv-started", installing)
    box.kill(installing)
    assert not os.path.lexists(box.current)
    assert ok(box.relay("anything")).startswith("in-place")
    ok(box.setup(source_b))
    assert len([version for version in box.kept() if version.endswith("-in-place")]) == 1
    assert marker_lines(ok(box.relay("versions"))) == ["marker B"]


def test_rollback_to_the_in_place_version_runs_its_code(box, source_b):
    ok(box.setup(source_b))
    ledger = box.make_ledger(version=1)  # the in-place version can read this ledger
    shown = ok(box.relay("rollback"))
    pre = in_place_id(box)
    assert box.live() == pre and f"-> {pre}." in shown
    assert ledger.exists()
    assert ok(box.relay("anything")).startswith("in-place")
    assert ok(box.relay("rollback", box.kept()[-1], program=box.version(box.kept()[-1]) / "relay"))


def test_the_config_moves_once_and_the_old_path_still_reads_the_same_bytes(box, source_b, tmp_path):
    old_bytes = (box.relay_home / "orchestrator" / "config.yaml").read_bytes()
    ok(box.setup(source_b))
    shared, legacy = box.relay_home / "config.yaml", box.relay_home / "orchestrator" / "config.yaml"
    assert shared.is_file() and not shared.is_symlink() and shared.read_bytes() == old_bytes
    assert legacy.is_symlink() and os.readlink(legacy) == "../config.yaml" and legacy.read_bytes() == old_bytes
    again = ok(box.setup(make_source(tmp_path, "checkout-c", "C")))
    assert "Your config is now" not in again
    assert shared.read_bytes() == old_bytes and legacy.read_bytes() == old_bytes


def test_two_different_config_files_stop_the_migration_before_anything_goes_live(box, source_b):
    (box.relay_home / "config.yaml").write_text("max_retries: 5\n")
    role_files = {path.name: path.read_bytes() for path in box.agents.iterdir()}
    stopped = box.setup(source_b)
    assert stopped.returncode == 1
    assert "Two config files" in stopped.stdout and "Nothing went live: the in-place install is still live." \
        in stopped.stdout
    assert not os.path.lexists(box.current)
    assert {path.name: path.read_bytes() for path in box.agents.iterdir()} == role_files
    assert ok(box.relay("anything")).startswith("in-place")
    assert (box.relay_home / "config.yaml").read_text() == "max_retries: 5\n"


def test_the_in_place_leftovers_go_with_the_in_place_version_only_when_no_old_process_runs(box, tmp_path, monkeypatch):
    monkeypatch.setattr(install, "make_dependencies", fake_dependencies)
    old_code = box.relay_home / "orchestrator"
    old_run = subprocess.Popen([str(old_code / ".venv" / "bin" / "python3"), str(old_code / "relay.py"), "wait",
                                str(box.signals)], env=box.environment(), stdout=subprocess.PIPE,
                               stderr=subprocess.STDOUT, text=True)
    wait_for(box.signals / "old-started", old_run)
    source = make_source(tmp_path, "checkout")
    lines = []
    for _ in range(3):
        assert install.install(source, box.relay_home, box.home, out=lines.append) == 0
    pre = in_place_id(box)
    assert any(line.startswith(f"Kept {pre} and the old code at the top of") for line in lines)
    assert (old_code / "relay.py").exists() and (box.relay_home / "hooks").exists()
    (box.signals / "old-go").touch()
    old_run.communicate(timeout=120)
    lines = []
    assert install.install(source, box.relay_home, box.home, out=lines.append) == 0
    assert f"Removed {pre}." in lines
    assert list(old_code.glob("*.py")) == [] and not (old_code / ".venv").exists()
    for folder in ("agents", "hooks", "templates"):
        assert not (box.relay_home / folder).exists()
    assert (old_code / "config.yaml").is_symlink() and (old_code / "config.yaml").read_text().startswith(
        "persistence_backend")
    for shared in ("relay.db", "registry.yaml", "config.yaml", "tasks", "locks"):
        assert (box.relay_home / shared).exists()
