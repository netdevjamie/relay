"""After an install, the live version and the two before it are kept. An
older one is removed unless a live process or a step handed out on it in
the last two hours still uses it; then a later install removes it once it
is free. Ledger backups and the shared files are never touched.

The installs here run in-process, with the dependency step replaced by a
venv whose python is the test interpreter, and a clock the test moves on
a minute per install, so each version's switch has a time of its own.
"""

import sqlite3
from datetime import datetime, timedelta, timezone

import pytest

import install
import install_layout
from tests.install_fixtures import Sandbox, fake_dependencies, make_source
from tests.test_running import Holder


class Clock:
    def __init__(self):
        self.now = datetime.now(timezone.utc) - timedelta(minutes=30)

    def __call__(self) -> datetime:
        return self.now

    def tick(self) -> None:
        self.now += timedelta(minutes=1)


@pytest.fixture
def box(tmp_path, monkeypatch) -> Sandbox:
    monkeypatch.setattr(install, "make_dependencies", fake_dependencies)
    sandbox = Sandbox(tmp_path)
    sandbox.write_config()
    return sandbox


@pytest.fixture
def source(tmp_path):
    return make_source(tmp_path, "checkout")


def install_once(box: Sandbox, source, clock: Clock) -> tuple[str, list[str]]:
    clock.tick()
    lines = []
    assert install.install(source, box.relay_home, box.home, out=lines.append, clock=clock) == 0, lines
    return box.live(), lines


def test_at_most_three_versions_are_kept(box, source):
    clock = Clock()
    installed = [install_once(box, source, clock)[0] for _ in range(5)]
    assert box.kept() == installed[-3:]
    assert box.live() == installed[-1]


def test_retention_skips_the_live_version_and_one_in_use_and_removes_it_once_free(box, source, tmp_path):
    clock = Clock()
    oldest = install_once(box, source, clock)[0]
    holder = Holder(box.relay_home, tmp_path / "holder", version=oldest)
    install_once(box, source, clock)
    install_once(box, source, clock)
    _, lines = install_once(box, source, clock)
    assert oldest in box.kept()
    assert f"Kept {oldest}: in use by relay next (process {holder.process.pid}) on {oldest}." in lines
    holder.release()
    _, lines = install_once(box, source, clock)
    assert oldest not in box.kept() and f"Removed {oldest}." in lines


def hand_out_step(box: Sandbox, created_at: datetime, report: str = "04-reviewer.md") -> None:
    connection = sqlite3.connect(str(box.relay_home / "relay.db"))
    with connection:
        connection.execute("INSERT INTO tasks (task_id,repo,created,updated,status,current_phase,next_step,deploy_intent,worktree_path,branch,base,schema_version) VALUES ('t', NULL, 'x', 'x', 'in_progress', 'reviewer', 5, 0, "
                           "NULL, NULL, NULL, 1)")
        connection.execute("INSERT INTO steps (task_id,step,phase,verdict,artifact_filename,content_hash,created_at) VALUES ('t', 4, 'reviewer', NULL, ?, NULL, ?)",
                           (report, install_layout.utc_text(created_at)))
    connection.close()


def test_a_step_handed_out_on_an_old_version_keeps_it_until_its_report_is_written(box, source):
    clock = Clock()
    box.make_ledger()
    oldest = install_once(box, source, clock)[0]
    hand_out_step(box, clock.now + timedelta(seconds=30))
    install_once(box, source, clock)
    install_once(box, source, clock)
    _, lines = install_once(box, source, clock)
    assert oldest in box.kept()
    assert any(line.startswith(f"Kept {oldest}: in use by task t, step 4 (reviewer)") for line in lines)
    (box.relay_home / "tasks" / "t").mkdir(parents=True)
    (box.relay_home / "tasks" / "t" / "04-reviewer.md").write_text("done\n")
    _, lines = install_once(box, source, clock)
    assert oldest not in box.kept()


def test_retention_removes_nothing_when_it_cannot_tell_what_is_in_use(box, source):
    clock = Clock()
    box.make_ledger()
    installed = [install_once(box, source, clock)[0] for _ in range(3)]
    hand_out_step(box, clock.now)
    (box.relay_home / "versions" / "switches.log").unlink()
    _, lines = install_once(box, source, clock)
    assert set(installed) <= set(box.kept())
    assert any(line.startswith("Removed no old version: Relay cannot tell which version task t") for line in lines)


def test_retention_never_touches_ledger_backups_or_shared_files(box, source):
    clock = Clock()
    box.make_ledger()
    backup = box.relay_home / "relay.db.backup-v0-20261101T000000Z"
    backup.write_bytes(b"a backup")
    (box.relay_home / "locks").mkdir(parents=True, exist_ok=True)
    install_once(box, source, clock)
    before = box.shared_sums(with_shm=False)
    for _ in range(4):
        install_once(box, source, clock)
    assert len(box.kept()) == 3
    assert backup.read_bytes() == b"a backup"
    after = box.shared_sums(with_shm=False)
    # A read on some SQLite builds creates an empty WAL beside a closed ledger.
    # Compare every byte if the WAL contained data or the read left any behind.
    wal = box.relay_home / "relay.db-wal"
    if "relay.db-wal" not in before and wal.exists() and wal.stat().st_size == 0:
        after.pop("relay.db-wal")
    assert after == before


def test_a_removal_cut_short_is_finished_by_the_next_install(box, source, monkeypatch):
    clock = Clock()
    installed = [install_once(box, source, clock)[0] for _ in range(3)]
    real_rmtree = install.shutil.rmtree

    def cut_short(path, *arguments, **keywords):
        if path.name.startswith(".removing-"):
            raise KeyboardInterrupt
        return real_rmtree(path, *arguments, **keywords)

    monkeypatch.setattr(install.shutil, "rmtree", cut_short)
    with pytest.raises(KeyboardInterrupt):
        install_once(box, source, clock)
    monkeypatch.setattr(install.shutil, "rmtree", real_rmtree)
    assert installed[0] not in box.kept()
    assert (box.relay_home / "versions" / f".removing-{installed[0]}").exists()
    install_once(box, source, clock)
    assert not (box.relay_home / "versions" / f".removing-{installed[0]}").exists()
