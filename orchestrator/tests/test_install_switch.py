"""An install never disturbs what is already running.

Each test installs copies of the checkout with ./setup.sh into a throwaway
home (install_fixtures). Version A is installed first, then B. A and B
differ in a module loaded only after Relay's own entry point returns, so
a process prints the marker of the code it started on, and in their write
guard's first line.
"""

import json
import os
import sqlite3
import subprocess
import threading
from pathlib import Path

import pytest

import install
import install_layout
from tests.install_fixtures import (Sandbox, fake_dependencies, hook_command, make_source,
                                    marker_lines, wait_for)
from tests.test_running import Holder

TASK = "a-task"


@pytest.fixture
def box(tmp_path) -> Sandbox:
    sandbox = Sandbox(tmp_path)
    sandbox.write_config()
    return sandbox


@pytest.fixture
def source_a(tmp_path):
    return make_source(tmp_path, "checkout-a", "A")


@pytest.fixture
def source_b(tmp_path):
    return make_source(tmp_path, "checkout-b", "B")


def ok(done: subprocess.CompletedProcess) -> str:
    assert done.returncode == 0, done.stdout + done.stderr
    return done.stdout


def agents_bytes(box: Sandbox) -> dict[str, bytes]:
    return {path.name: path.read_bytes() for path in sorted(box.agents.iterdir())}


def test_an_install_makes_one_live_link_to_one_version(box, source_a, source_b):
    version_a = box.installed(source_a)
    assert os.readlink(box.current) == f"versions/{version_a}"
    assert install_layout.read_manifest(box.version(version_a))["id"] == version_a
    assert os.readlink(box.relay_home / "relay") == "current/relay"
    assert os.readlink(box.command) == str(box.relay_home / "relay")
    version_b = box.installed(source_b)
    assert os.readlink(box.current) == f"versions/{version_b}"
    for program in (box.command, box.relay_home / "relay"):
        assert marker_lines(ok(box.relay("versions", program=program))) == ["marker B"]
    assert box.kept() == sorted([version_a, version_b])


def test_versions_names_the_live_version_its_commit_the_kept_ones_and_what_uses_them(box, source_a, tmp_path):
    for arguments in (("init", "-q"), ("add", "-A"), ("commit", "-q", "-m", "A")):
        subprocess.run(["git", "-c", "user.name=T", "-c", "user.email=t@example.com", *arguments],
                       cwd=source_a, check=True, capture_output=True, env=box.environment())
    commit = subprocess.run(["git", "rev-parse", "HEAD"], cwd=source_a, capture_output=True,
                            text=True, check=True, env=box.environment()).stdout.strip()
    version_a = box.installed(source_a)
    assert version_a.endswith(f"-{commit[:12]}")
    (source_a / "orchestrator" / "late_marker.py").write_text('MARKER = "A2"\n')
    version_dirty = box.installed(source_a)
    assert version_dirty.endswith(f"-{commit[:12]}-dirty")
    holder = Holder(box.relay_home, tmp_path / "holder", version=version_a)
    shown = ok(box.relay("versions"))
    holder.release()
    assert f"Live: {version_dirty} (commit {commit[:12]}, uncommitted changes, installed " in shown
    assert f"  {version_a} (commit {commit[:12]}, installed " in shown
    assert f"in use by relay next (process {holder.process.pid}) on {version_a}" in shown
    assert f"Role files in {box.agents}: match {version_dirty}" in shown


def start_a_task(box: Sandbox, auto: bool):
    ok(box.relay("recover", "--init"))
    box.write_brief(TASK)
    arguments = ("start", TASK) + (("--auto",) if auto else ())
    return box.start_relay(*arguments) if auto else box.relay(*arguments)


def test_an_auto_role_running_across_an_install_finishes_on_its_own_version(box, source_a, source_b):
    ok(box.setup(source_a))
    role_run = start_a_task(box, auto=True)
    wait_for(box.signals / "claude-started", role_run)
    ok(box.setup(source_b))
    (box.signals / "claude-go").touch()
    output, _ = role_run.communicate(timeout=120)
    assert marker_lines(output) == ["marker A"], output
    assert role_run.returncode == 0, output
    assert marker_lines(box.relay("list").stdout) == ["marker B"]


def test_a_manual_step_dispatched_before_an_install_is_routed_by_the_new_version(box, source_a, source_b):
    box.installed(source_a)
    started = start_a_task(box, auto=False)
    assert "Artifact: 01-designer.md" in ok(started)
    box.installed(source_b)
    (box.relay_home / "tasks" / TASK / "01-designer.md").write_text(
        f"---\ntask_id: {TASK}\nphase: designer\nstep: 1\ndate: 2026-11-21\n"
        "verdict: ready-for-architect\n---\n\n# Brief\n")
    routed = box.relay("next", TASK)
    assert marker_lines(routed.stdout) == ["marker B"], routed.stdout + routed.stderr
    assert routed.returncode == 0, routed.stdout + routed.stderr
    ledger = sqlite3.connect(f"file:{box.relay_home / 'relay.db'}?mode=ro", uri=True)
    try:
        verdict = ledger.execute("SELECT verdict FROM steps WHERE task_id = ? AND step = 1", (TASK,)).fetchone()
    finally:
        ledger.close()
    assert verdict == ("ready-for-architect",)


def test_a_role_started_before_an_install_calls_its_own_versions_hook(box, source_a, source_b):
    ok(box.setup(source_a))
    command_a = hook_command(box.agents / "designer.md")
    ok(box.setup(source_b))
    report = box.relay_home / "tasks" / "t" / "01-designer.md"
    report.parent.mkdir(parents=True, exist_ok=True)
    call = json.dumps({"tool_name": "Write", "tool_input": {"file_path": str(report), "content": "x"}})
    guarded = subprocess.run(["bash", "-c", command_a], input=call, env=box.environment(),
                             capture_output=True, text=True, timeout=60)
    assert "hook-marker A" in guarded.stderr and "hook-marker B" not in guarded.stderr
    assert guarded.returncode == 0, guarded.stderr
    version_a, version_b = box.kept()
    assert f"/versions/{version_a}/hooks/" in command_a
    assert f"/versions/{version_b}/hooks/" in hook_command(box.agents / "designer.md")


class PathWatcher:
    """Looks at every path a running process or role can reach, over and
    over, until stopped. Every look must find the path, and a wrapper must
    resolve into one complete version whose own id is its folder's."""

    def __init__(self, box: Sandbox, paths: list[Path], wrappers: list[Path]):
        self.box, self.paths, self.wrappers = box, paths, wrappers
        self.problems, self.looks = [], 0
        self.stopped = threading.Event()
        self.thread = threading.Thread(target=self._watch)

    def _watch(self):
        while not self.stopped.is_set():
            for path in self.paths:
                if not path.exists():
                    self.problems.append(f"{path} was missing")
            for wrapper in self.wrappers:
                self._check_wrapper(wrapper)
            self.looks += 1

    def _check_wrapper(self, wrapper: Path):
        real = Path(os.path.realpath(wrapper))
        if real == self.box.relay_home.resolve() / "relay":
            return  # resolution stopped at the old layout's own wrapper file, before the switch
        folder = real.parent
        manifest = install_layout.read_manifest(folder)
        if real.name != "relay" or folder.parent != (self.box.relay_home / "versions").resolve() \
                or manifest is None or manifest["id"] != folder.name:
            self.problems.append(f"{wrapper} resolved to {real}, not a complete version")

    def __enter__(self):
        self.thread.start()
        return self

    def __exit__(self, *exc):
        self.stopped.set()
        self.thread.join(timeout=60)


def watched_paths(box: Sandbox, hook: Path) -> list[Path]:
    return [box.command, box.relay_home / "relay", hook, box.relay_home / "config.yaml",
            box.relay_home / "registry.yaml", box.relay_home / "relay.db", box.relay_home / "tasks",
            box.relay_home / "locks"]


def test_every_shared_and_live_path_resolves_and_never_mixes_versions_during_an_install(box, source_a, source_b):
    version_a = box.installed(source_a)
    ok(box.relay("recover", "--init"))
    hook_a = box.version(version_a) / "hooks" / "only-write-reports.sh"
    commands_run = []
    with PathWatcher(box, watched_paths(box, hook_a), [box.command, box.relay_home / "relay"]) as watcher:
        installing = box.start_setup(source_b)
        while installing.poll() is None:
            commands_run.append(box.relay("versions").returncode)
        output, _ = installing.communicate(timeout=60)
    assert installing.returncode == 0, output
    assert watcher.problems == []
    assert watcher.looks > 0 and commands_run and set(commands_run) == {0}


def test_the_switch_is_one_rename_of_the_live_link(box, source_a, source_b, monkeypatch):
    monkeypatch.setattr(install, "make_dependencies", fake_dependencies)
    install.install(source_a, box.relay_home, box.home, out=lambda line: None)
    real_replace, real_unlink, real_symlink = os.replace, os.unlink, os.symlink
    touched = []

    def note(kind, real):
        def wrapped(*arguments, **keywords):
            target = arguments[1] if kind in ("replace", "symlink") else arguments[0]
            if Path(target) == box.current:
                touched.append(kind)
            return real(*arguments, **keywords)
        return wrapped

    monkeypatch.setattr(os, "replace", note("replace", real_replace))
    monkeypatch.setattr(os, "unlink", note("unlink", real_unlink))
    monkeypatch.setattr(os, "symlink", note("symlink", real_symlink))
    assert install.install(source_b, box.relay_home, box.home, out=lambda line: None) == 0
    assert touched == ["replace"], "the live link was changed by more than one rename"


def test_a_failed_dependency_install_leaves_the_live_version_and_role_files_alone(box, source_a, source_b):
    version_a = box.installed(source_a)
    role_files = agents_bytes(box)
    failed = box.setup(source_b, STAND_IN_UV_FAIL="1")
    assert box.live() == version_a and agents_bytes(box) == role_files
    assert failed.returncode == 1
    assert f"Nothing went live: {version_a} is still live." in failed.stdout
    assert [entry.name for entry in (box.relay_home / "versions").iterdir()
            if entry.name != "switches.log"] == [version_a]
    assert marker_lines(box.relay("versions").stdout) == ["marker A"]


def test_a_killed_install_never_goes_live_and_the_next_install_removes_it(box, source_a, source_b):
    version_a = box.installed(source_a)
    role_files = agents_bytes(box)
    installing = box.start_setup(source_b, STAND_IN_UV_WAIT=str(box.signals))
    wait_for(box.signals / "uv-started", installing)
    box.kill(installing)
    assert box.live() == version_a and agents_bytes(box) == role_files
    (unfinished,) = [entry.name for entry in (box.relay_home / "versions").iterdir()
                     if entry.name not in (version_a, "switches.log")]
    assert not (box.version(unfinished) / "VERSION.json").exists()
    assert marker_lines(box.relay("versions").stdout) == ["marker A"]
    again = box.setup(source_b)
    assert f"Removed {unfinished}, left unfinished by an install that did not finish." in ok(again)
    # The new install may reuse the name within the same second; every
    # folder left is a complete version either way.
    assert box.kept() == sorted([version_a, box.live()])
    assert sorted(entry.name for entry in (box.relay_home / "versions").iterdir()
                  if entry.name != "switches.log") == box.kept()


def test_a_second_install_while_one_runs_is_refused(box, source_a, source_b):
    first = box.start_setup(source_a, STAND_IN_UV_WAIT=str(box.signals))
    wait_for(box.signals / "uv-started", first)
    second = box.setup(source_b)
    assert second.returncode == 1
    assert f"Another install or rollback is under way (process {first.pid}); nothing was changed." \
        in second.stdout
    (box.signals / "uv-go").touch()
    output, _ = first.communicate(timeout=300)
    assert first.returncode == 0, output
    assert box.kept() == [box.live()]
    assert marker_lines(box.relay("versions").stdout) == ["marker A"]


def test_an_install_and_a_rollback_never_copy_or_change_the_shared_files(box, source_a, source_b):
    box.installed(source_a)
    ok(box.relay("recover", "--init"))
    (box.relay_home / "tasks" / "some-task").mkdir(parents=True)
    (box.relay_home / "tasks" / "some-task" / "01-designer.md").write_text("a report\n")
    (box.relay_home / "locks" / "some-task.lock").write_text("")
    writer = sqlite3.connect(str(box.relay_home / "relay.db"))  # keeps -wal and -shm in place
    try:
        writer.execute("INSERT INTO tasks(task_id, created, updated, status, current_phase) "
                       "VALUES ('example', 'now', 'now', 'in_progress', 'tester')")
        writer.commit()
        before = box.shared_sums()
        assert {"relay.db", "relay.db-wal", "relay.db-shm", "registry.yaml", "config.yaml"} <= set(before)
        box.installed(source_b)
        assert box.shared_sums() == before, "an install changed a shared file"
        ok(box.relay("rollback"))
        # The rollback reads the ledger's version (shared_sums says why
        # -shm is left out).
        before.pop("relay.db-shm")
        assert box.shared_sums(with_shm=False) == before, "a rollback changed a shared file"
    finally:
        writer.close()
    shared_names = {"relay.db", "relay.db-wal", "relay.db-shm", "registry.yaml", "config.yaml", "tasks", "locks"}
    assert [path for path in (box.relay_home / "versions").rglob("*") if path.name in shared_names] == []


def test_role_files_are_replaced_whole_and_no_reader_sees_a_partial_file(box, source_a, source_b):
    box.installed(source_a)
    as_a = agents_bytes(box)
    for role in (source_b / "agents").glob("*.md"):
        role.write_text(role.read_text() + "\nVersion B's role text.\n" * 200)
    seen, stray_names = {}, set()
    stopped = threading.Event()

    def read_over_and_over():
        while not stopped.is_set():
            for path in box.agents.glob("*.md"):
                try:
                    seen.setdefault(path.name, set()).add(path.read_bytes())
                except FileNotFoundError:
                    stray_names.add(path.name)
            stray_names.update(path.name for path in box.agents.iterdir() if "relay-tmp" in path.name
                               and path.name.endswith(".md"))

    reader = threading.Thread(target=read_over_and_over)
    reader.start()
    try:
        box.installed(source_b)
    finally:
        stopped.set()
        reader.join(timeout=60)
    as_b = agents_bytes(box)
    assert as_b != as_a
    for name, contents in seen.items():
        assert contents <= {as_a[name], as_b[name]}, f"a reader saw part of {name}"
    assert stray_names == set()


def test_the_install_ends_with_the_new_session_note(box, source_a):
    output = ok(box.setup(source_a))
    assert output.strip().splitlines()[-1] == install.NEW_SESSION_NOTE
    assert install.NEW_SESSION_NOTE == ("A Claude Code session opened before this install may give the "
                                        "next role the old or the new role text. Dispatch the next role "
                                        "from a new session.")
