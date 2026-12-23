"""Shared builders for tests that need a ledger from before ledger
versions: the old schema, a ledger written with it, and a reader of a
ledger's version.

Every ledger is built at the path the test gives, in its temp folder.
"""

import json
import sqlite3
from pathlib import Path

import db

TESTS = Path(__file__).resolve().parent
V0_SCHEMA = (TESTS / "fixtures" / "ledger_v0_schema.sql").read_text()


def _event(connection, event_type: str, payload: dict | None = None, *, phase=None, step=None,
           verdict=None, at="2026-10-01T00:00:00Z") -> None:
    connection.execute(
        "INSERT INTO events (task_id, event_type, phase, step, verdict, payload, timestamp) "
        "VALUES ('old', ?, ?, ?, ?, ?, ?)",
        (event_type, phase, step, verdict, json.dumps(payload) if payload else None, at))


def build_v0_ledger(path: Path) -> None:
    """A ledger as Relay wrote it before ledger versions: user_version 0,
    WAL mode, one task with steps, retries, an override, a send-back, a
    save, and one of each legacy and migration-only event type."""
    connection = sqlite3.connect(str(path))
    connection.execute("PRAGMA journal_mode = WAL")
    connection.executescript(V0_SCHEMA)
    with connection:
        connection.execute(
            "INSERT INTO tasks VALUES ('old', 'relay', '2026-10-01T00:00:00Z', "
            "'2026-10-02T00:00:00Z', 'in_progress', 'builder', 5, 1, '/w', 'b', 'origin/main', 1)")
        for step, phase, verdict, name in [(1, "architect", "ready-for-builder", "01-architect.md"),
                                           (2, "builder", "ready-for-review", "02-builder.md"),
                                           (3, "reviewer", "changes_requested", "03-reviewer.md"),
                                           (4, "builder", None, "04-builder-fix-1.md")]:
            connection.execute("INSERT INTO steps VALUES ('old', ?, ?, ?, ?, NULL, ?)",
                               (step, phase, verdict, name, "2026-10-01T00:00:00Z"))
        _event(connection, db.EVENT_TASK_CREATED, phase="architect")
        _event(connection, db.EVENT_STATE_SAVED, {"status": ["in_progress", "in_progress"],
                                                  "current_phase": ["architect", "architect"]},
               phase="architect")
        _event(connection, db.EVENT_RETRY, phase="builder")
        _event(connection, db.EVENT_RETRY, phase="reviewer")
        _event(connection, db.EVENT_APPROVAL, {"next_phase": "builder", "method": "override",
                                               "note": None, "stopped_phase": "reviewer"},
               phase="reviewer")
        _event(connection, db.EVENT_SENT_BACK, {"to_phase": "builder", "note": "Fix it."},
               phase="reviewer", verdict="changes_requested")
        _event(connection, db.EVENT_RETRY, phase="builder")
        for legacy in sorted(db.LEGACY_EVENT_TYPES | db.MIGRATION_EVENT_TYPES):
            _event(connection, legacy, {"from": "an older Relay"}, step=2)
    assert connection.execute("PRAGMA user_version").fetchone()[0] == 0
    connection.close()


def version_of(path: Path) -> int:
    probe = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
    try:
        return probe.execute("PRAGMA user_version").fetchone()[0]
    finally:
        probe.close()
