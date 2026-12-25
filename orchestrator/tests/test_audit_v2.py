"""Ledger upgrades, change history, release gates and exported receipts."""

import concurrent.futures
import csv
import io
import json
import sqlite3
import subprocess
import sys
from pathlib import Path

import pytest

import audit_ledger
import db
from tests.ledger_fixtures import build_v0_ledger

CLI = Path(__file__).resolve().parents[1] / "relay.py"


def command(*args, **kwargs):
    return subprocess.run(args, capture_output=True, text=True, check=True, **kwargs)


@pytest.fixture
def repo(tmp_path):
    path = tmp_path / "checkout"
    command("git", "init", "-q", str(path))
    command("git", "config", "user.name", "Morgan", cwd=path)
    command("git", "config", "user.email", "morgan@example.org", cwd=path)
    commit(path, "first")
    return path


def commit(repo, message):
    command("git", "-c", "commit.gpgsign=false", "commit", "-q", "--allow-empty", "-m", message, cwd=repo)
    return audit_ledger.current_head(repo)


@pytest.fixture
def ledger(tmp_path, repo):
    from settings import configure_ledger
    configure_ledger()
    path = tmp_path / "state.db"
    conn = db.init_database(path)
    db.create_task(conn, "change", repo="widget", worktree_path=str(repo))
    yield conn
    conn.close()


@pytest.fixture
def relay(tmp_path, monkeypatch):
    home = tmp_path / "relay"
    home.mkdir()
    (home / "config.yaml").write_text("persistence_backend: sqlite\n")
    monkeypatch.setenv("RELAY_HOME", str(home))
    monkeypatch.setenv("RELAY_DB_PATH", str(tmp_path / "state.db"))

    def run(*args, success=True):
        p = subprocess.run([sys.executable, CLI, *args], text=True, capture_output=True, cwd=tmp_path)
        assert (p.returncode == 0) == success, (p.stdout, p.stderr)
        return p.stdout if success else p.stdout + p.stderr
    return run


def test_v1_upgrade_preserves_original_rows_and_backfills_only_hashes(tmp_path):
    path = tmp_path / "ledger"
    build_v0_ledger(path)
    with sqlite3.connect(path) as old:
        old.execute("PRAGMA user_version=1")
        before = old.execute("SELECT id, payload, timestamp FROM events ORDER BY id").fetchall()
    old.close()
    db.set_upgrade_policy(hold=lambda _: ["active step"])
    with pytest.raises(db.LedgerUpgradeHeld):
        db.connect_existing(path)
    with db.connect_existing(path, read_only=True) as reader:
        assert db.ledger_version(reader) == 1
    reader.close()
    assert not list(tmp_path.glob("ledger.backup-*"))
    db.set_upgrade_policy()
    conn = db.connect_existing(path)
    assert db.ledger_version(conn) == 2
    assert audit_ledger.verify(conn)["events"] == len(before)
    assert list(map(tuple, conn.execute("SELECT id, payload, timestamp FROM events ORDER BY id"))) == before
    assert conn.execute("SELECT count(*) FROM events WHERE actor IS NOT NULL OR head_sha IS NOT NULL").fetchone()[0] == 0
    for table, fields in audit_ledger.COLUMNS.items():
        info = {r[1]: r for r in conn.execute(f"PRAGMA table_info({table})")}
        indexed = {r[1] for r in conn.execute(f"PRAGMA index_list({table})")}
        for column in fields:
            assert info[column][3] == 0
            assert f"idx_{table}_{column}" in indexed
    for name in ("v_change_audit", "v_audit_exceptions", "v_human_signoffs"):
        conn.execute(f"SELECT * FROM {name}").fetchall()
        with pytest.raises(sqlite3.OperationalError, match="view"):
            conn.execute(f"DELETE FROM {name}")
    conn.close()
    backup, = tmp_path.glob("ledger.backup-v1-*")
    with sqlite3.connect(backup) as saved:
        assert db.ledger_version(saved) == 1
        assert saved.execute("SELECT id, payload, timestamp FROM events ORDER BY id").fetchall() == before
    saved.close()


def test_checkout_actor_events_and_exceptions(ledger, repo, monkeypatch):
    monkeypatch.delenv("RELAY_ACTOR", raising=False)
    old = audit_ledger.current_head(repo)
    db.record_dispatch(ledger, "change", phase="reviewer", step=1, artifact_filename="01-review.md", created_at=db._now())
    db.record_verdict(ledger, "change", phase="reviewer", step=1, verdict="approved")
    db.record_approval(ledger, "change", phase="reviewer", next_phase="tester", method="override")
    db.record_test_run(ledger, "change", phase="tester", step=2, run={"commit": old, "outcome": "passed"})
    assert tuple(ledger.execute("SELECT head_sha, actor FROM steps").fetchone()) == (old, "Morgan <morgan@example.org>")
    identities = ledger.execute("SELECT DISTINCT head_sha,actor FROM events WHERE event_type IN "
                                "('verdict_recorded','approval','test_run')").fetchall()
    assert list(map(tuple, identities)) == [(old, "Morgan <morgan@example.org>")]
    new = commit(repo, "second")
    monkeypatch.setenv("RELAY_ACTOR", "Release manager")
    db.record_deploy_decision(ledger, "change", step=3, previous=False, decided=True)
    assert tuple(ledger.execute("SELECT head_sha, actor FROM events WHERE event_type='deploy_decided'").fetchone()) == (
        new, "Release manager")
    db.record_follow_ups(ledger, "change", phase="reviewer", step=1, report="01-review.md",
                         items=[{"text": "Update the index"}])
    assert {r[0] for r in ledger.execute("SELECT kind FROM v_audit_exceptions")} == {
        "stale_approval", "stale_tests", "override", "open_follow_up"}
    assert tuple(ledger.execute("SELECT head_sha, approval_sha, test_sha FROM v_change_audit").fetchone()) == (new, old, old)
    assert ledger.execute("SELECT actor FROM v_human_signoffs").fetchone()[0] == "Morgan <morgan@example.org>"
    assert audit_ledger.verify(ledger)["events"] == 6


@pytest.mark.parametrize("edit", [
    "UPDATE events SET actor='another owner' WHERE id=2",
    "UPDATE events SET payload='edited' WHERE id=1",
    "UPDATE events SET prev_hash=NULL WHERE id=2",
    "UPDATE events SET event_hash=NULL WHERE id=2",
    "DELETE FROM events WHERE id=1",
    "DELETE FROM events WHERE id=2",
])
def test_chain_detects_changed_or_missing_events(ledger, relay, edit):
    db.record_event(ledger, "change", "note", {"entry": "two"})
    assert "Verified 2 events" in relay("verify-chain")
    with ledger:
        ledger.execute(edit)
    assert "Error:" in relay("verify-chain", success=False)
    assert "Error:" in relay("receipt", "change", success=False)


def test_concurrent_append_and_rollback(ledger, tmp_path):
    def write(i):
        conn = db.connect_existing(tmp_path / "state.db")
        try:
            db.record_event(conn, "change", "note", {"entry": i})
        finally:
            conn.close()

    with concurrent.futures.ThreadPoolExecutor(max_workers=4) as pool:
        list(pool.map(write, range(12)))
    with pytest.raises(RuntimeError), db.transaction(ledger):
        db.record_event(ledger, "change", "rolled_back", {})
        raise RuntimeError()
    assert audit_ledger.verify(ledger)["events"] == 13


def test_audit_filters_and_formats(ledger, relay, repo):
    old = audit_ledger.current_head(repo)
    relay("approve", "change")
    commit(repo, "next")
    db.record_deploy_decision(ledger, "change", step=1, previous=False, decided=True)
    assert "change" in relay("audit")
    args = ("audit", "--repo", "widget", "--commit", old, "--since", "2020-01-01", "--exceptions")
    assert json.loads(relay(*args, "--format", "json"))[0]["kind"] == "stale_approval"
    assert list(csv.DictReader(io.StringIO(relay(*args, "--format", "csv"))))[0]["task_id"] == "change"
    for flag, value in (("--since", "2099-01-01"), ("--repo", "other"), ("--commit", "0" * 40)):
        assert json.loads(relay("audit", flag, value, "--format", "json")) == []
    assert "ISO date" in relay("audit", "--since", "later", success=False)


def test_stale_release_requires_new_approval(ledger, relay, repo):
    old = audit_ledger.current_head(repo)
    relay("approve", "change")
    new = commit(repo, "after sign-off")
    finalize = ("finalize", "change", "--pr-number", "28", "--pr-url", "https://example.org/pull/28", "--merge-sha", new)
    deploy = ("deploy", "change", "--deployed-sha", new)
    for args in (finalize, deploy):
        error = relay(*args, success=False)
        assert old in error and new in error
    assert tuple(ledger.execute("SELECT merge_sha, deployed_sha FROM tasks").fetchone()) == (None, None)
    assert ledger.execute("SELECT kind FROM v_audit_exceptions").fetchone()[0] == "stale_approval"
    assert ledger.execute("SELECT count(*) FROM events WHERE event_type='release_refused'").fetchone()[0] == 1
    relay("approve", "change")
    relay(*finalize)
    relay(*finalize)
    relay(*deploy)
    relay(*deploy)
    row = ledger.execute("SELECT * FROM v_change_audit").fetchone()
    assert (row["pr_number"], row["merge_sha"], row["deployed_sha"]) == (28, new, new)
    assert row["merged_at"] and row["deployed_at"]
    assert ledger.execute("SELECT count(*) FROM events WHERE event_type IN ('pr_merged','deployed')").fetchone()[0] == 2


def test_signed_receipt_and_note_use_the_same_json(ledger, relay, repo, tmp_path):
    relay("approve", "change")
    key = tmp_path / "signing_key"
    command("ssh-keygen", "-q", "-t", "ed25519", "-N", "", "-f", str(key))
    dest = tmp_path / "export"
    relay("receipt", "change", "--output-dir", str(dest), "--sign", str(key), "--attach-git-note")
    source = (dest / "receipt.json").read_text()
    data = json.loads(source)
    assert data["change"]["task_id"] == "change"
    assert data["chain"]["events"] == 2
    assert "Morgan" in (dest / "receipt.md").read_text()
    allowed = tmp_path / "allowed"
    allowed.write_text("owner " + key.with_suffix(".pub").read_text())
    command("ssh-keygen", "-Y", "verify", "-f", str(allowed), "-I", "owner", "-n", "relay-receipt",
            "-s", str(dest / "receipt.json.sig"), input=source)
    note = json.loads(command("git", "notes", "--ref=refs/notes/relay", "show", "HEAD", cwd=repo).stdout)
    assert note["receipt_json"] == source and note["signature"] == (dest / "receipt.json.sig").read_text()
    assert "already exists" in relay("receipt", "change", "--output-dir", str(dest), success=False)
    assert "Unknown task" in relay("receipt", "other", success=False)

@pytest.mark.parametrize("phase", ["ops", "done"])
def test_override_cannot_replace_a_stale_approval(ledger, relay, repo, phase):
    relay("approve", "change")
    new = commit(repo, "after approval")
    assert new in relay("override", "change", phase, success=False)
    assert ledger.execute("SELECT status FROM tasks").fetchone()[0] == "in_progress"
    assert ledger.execute("SELECT count(*) FROM v_human_signoffs").fetchone()[0] == 1


def finalize_args(sha):
    return ("finalize", "change", "--pr-number", "7", "--pr-url", "https://example.org/pull/7", "--merge-sha", sha)


@pytest.mark.parametrize("variable, tool", [("CLAUDECODE", "Claude Code"), ("CODEX_THREAD_ID", "Codex"),
                                            ("CODEX_SANDBOX", "Codex"), ("RELAY_SESSION", "Other tool")])
def test_an_agents_override_is_not_a_sign_off(ledger, relay, repo, tmp_path, monkeypatch, variable, tool):
    head = audit_ledger.current_head(repo)
    monkeypatch.setenv(variable, tool)
    db.record_approval(ledger, "change", phase="reviewer", next_phase="tester", method="override")
    assert "relay approve change" in relay(*finalize_args(head), success=False)
    relay("receipt", "change", "--output-dir", str(tmp_path / "before"))
    before = (tmp_path / "before" / "receipt.md").read_text()
    assert "None recorded." in before
    assert f"{tool} moved the task to tester at {head}." in before

    relay("approve", "change")
    relay(*finalize_args(head))
    relay("receipt", "change", "--output-dir", str(tmp_path / "after"))
    assert f"(signoff), recorded in a {tool} session." in (tmp_path / "after" / "receipt.md").read_text()


def test_an_agents_later_override_does_not_replace_the_sign_off(ledger, relay, repo, monkeypatch):
    approved = audit_ledger.current_head(repo)
    relay("approve", "change")
    new = commit(repo, "after approval")
    monkeypatch.setenv("CLAUDECODE", "1")
    db.record_approval(ledger, "change", phase="reviewer", next_phase="tester", method="override")
    refusal = relay(*finalize_args(new), success=False)
    assert approved in refusal and new in refusal


def test_an_override_in_a_plain_terminal_still_counts(ledger, relay, repo):
    db.record_approval(ledger, "change", phase="reviewer", next_phase="done", method="override")
    relay(*finalize_args(audit_ledger.current_head(repo)))


def test_automatic_close_checks_live_head(ledger, relay, repo, tmp_path):
    relay("approve", "change")
    new = commit(repo, "before close")
    folder = tmp_path / "relay" / "tasks" / "change"
    folder.mkdir(parents=True)
    report = "01-ops.md"
    (folder / report).write_text("---\nphase: ops\nstep: 1\nverdict: deployed\n---\n")
    db.record_dispatch(ledger, "change", phase="ops", step=1, artifact_filename=report, created_at=db._now())
    with ledger:
        ledger.execute("UPDATE tasks SET current_phase='ops'")
    assert new in relay("next", "change", success=False)
    assert ledger.execute("SELECT status FROM tasks").fetchone()[0] == "in_progress"


def test_audit_commands_do_not_upgrade_v1(tmp_path, relay):
    path = tmp_path / "state.db"
    build_v0_ledger(path)
    with sqlite3.connect(path) as conn:
        conn.execute("PRAGMA user_version=1")
    conn.close()
    for args in [("audit",), ("verify-chain",), ("receipt", "old")]:
        assert "requires ledger version 2" in relay(*args, success=False)
    with sqlite3.connect(path) as conn:
        assert db.ledger_version(conn) == 1
    conn.close()
    assert not list(tmp_path.glob("*.backup-*"))


def test_stale_test_uses_the_tested_commit_if_head_moves_during_the_run(ledger, repo):
    tested = audit_ledger.current_head(repo)
    observed = commit(repo, "during test")
    db.record_test_run(ledger, "change", phase="tester", step=2, run={"commit": tested, "outcome": "failed"})
    row = ledger.execute("SELECT head_sha, test_sha FROM v_change_audit").fetchone()
    assert tuple(row) == (observed, tested)
    assert ledger.execute("SELECT kind FROM v_audit_exceptions").fetchone()[0] == "stale_tests"


def test_missing_checkout_refuses_release_and_keeps_last_approval(ledger, relay, repo):
    approved = audit_ledger.current_head(repo)
    relay("approve", "change")
    repo.rename(repo.with_name("moved-checkout"))
    assert "required" in relay("deploy", "change", "--deployed-sha", approved, success=False)
    assert "checkout is gone" in relay("override", "change", "done", success=False)
    row = ledger.execute("SELECT approval_sha, deployed_sha FROM v_change_audit").fetchone()
    assert tuple(row) == (approved, None)


def test_bad_signing_key_leaves_no_partial_receipt(ledger, relay, tmp_path):
    output = tmp_path / "signed"
    error = relay("receipt", "change", "--output-dir", str(output), "--sign", str(tmp_path / "missing"),
                  success=False)
    assert "could not sign" in error
    assert not output.exists()


def test_legacy_payloads_do_not_break_the_views(ledger):
    with ledger:
        ledger.execute("INSERT INTO events(task_id,event_type,payload,timestamp) VALUES "
                       "('change','test_run','old entry','2020-01-01'),"
                       "('change','approval','old entry','2020-01-01'),"
                       "('change','follow_ups_logged','old entry','2020-01-01')")
    assert ledger.execute("SELECT method FROM v_human_signoffs").fetchone()[0] is None
    assert ledger.execute("SELECT test_sha FROM v_change_audit").fetchone()[0] is None
    assert list(ledger.execute("SELECT * FROM v_audit_exceptions")) == []
    assert audit_ledger.verify(ledger)["events"] == 4


def test_chain_remembers_a_removed_tail_across_another_append(ledger):
    db.record_event(ledger, "change", "note", {"entry": "removed"})
    with ledger:
        ledger.execute("DELETE FROM events WHERE id=2")
    db.record_event(ledger, "change", "note", {"entry": "later"})
    with pytest.raises(ValueError, match="Event 3"):
        audit_ledger.verify(ledger)
