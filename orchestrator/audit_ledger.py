"""Ledger version 2, event hashes, and checkout identity."""

import hashlib
import json
import os
import re
import subprocess
from pathlib import Path

COLUMNS = {
    "tasks": {"pr_number": "INTEGER", "pr_url": "TEXT", "merge_sha": "TEXT", "merged_at": "TEXT",
              "deployed_sha": "TEXT", "deployed_at": "TEXT", "last_head_sha": "TEXT"},
    "steps": {"head_sha": "TEXT", "actor": "TEXT"},
    "events": {"head_sha": "TEXT", "actor": "TEXT", "prev_hash": "TEXT", "event_hash": "TEXT"},
}
HASH_FIELDS = ("id", "task_id", "event_type", "phase", "step", "verdict", "payload",
               "timestamp", "head_sha", "actor", "prev_hash")
FULL_SHA = re.compile(r"(?:[0-9a-f]{40}|[0-9a-f]{64})\Z")


def digest(*values):
    data = json.dumps(values, ensure_ascii=True, separators=(",", ":"), allow_nan=False)
    return hashlib.sha256(data.encode("ascii")).hexdigest()


def register(conn):
    conn.create_function("relay_event_hash", len(HASH_FIELDS), digest, deterministic=True)


def upgrade(conn):
    """Run all DDL and the historical backfill in the caller's transaction."""
    register(conn)
    for table, columns in COLUMNS.items():
        for name, kind in columns.items():
            conn.execute(f"ALTER TABLE {table} ADD COLUMN {name} {kind}")
            conn.execute(f"CREATE INDEX idx_{table}_{name} ON {table}({name}) WHERE {name} IS NOT NULL")
    previous, last_id = None, 0
    for row in conn.execute(f"SELECT {','.join(HASH_FIELDS[:-1])} FROM events ORDER BY id"):
        current = digest(*row, previous)
        conn.execute("UPDATE events SET prev_hash=?, event_hash=? WHERE id=?", (previous, current, row[0]))
        previous, last_id = current, row[0]
    conn.execute("""CREATE TABLE audit_chain_tip (
        singleton INTEGER PRIMARY KEY CHECK(singleton=1), last_id INTEGER NOT NULL, last_hash TEXT)""")
    conn.execute("INSERT INTO audit_chain_tip VALUES(1,?,?)", (last_id, previous))
    # Keep the committed tip even if an event disappears before the next append.
    fields = ",".join(HASH_FIELDS)
    conn.execute(f"""CREATE TRIGGER chain_event AFTER INSERT ON events BEGIN
        UPDATE events SET prev_hash=(SELECT last_hash FROM audit_chain_tip WHERE singleton=1) WHERE id=NEW.id;
        UPDATE events SET event_hash=relay_event_hash({fields}) WHERE id=NEW.id;
        UPDATE audit_chain_tip SET last_id=NEW.id, last_hash=(SELECT event_hash FROM events WHERE id=NEW.id)
            WHERE singleton=1;
    END""")
    for view in VIEWS:
        conn.execute(view)


VIEWS = (
    """CREATE VIEW v_human_signoffs AS
       SELECT e.id, e.task_id, t.repo, e.phase, e.step, e.timestamp, e.actor, e.head_sha,
              json_extract(CASE WHEN json_valid(e.payload) THEN e.payload END,'$.method') AS method,
              json_extract(CASE WHEN json_valid(e.payload) THEN e.payload END,'$.next_phase') AS next_phase
       FROM events e JOIN tasks t USING(task_id) WHERE e.event_type='approval'""",
    """CREATE VIEW v_change_audit AS
       SELECT t.task_id, t.repo, t.branch, t.status, t.created, t.updated, t.last_head_sha AS head_sha,
              t.pr_number, t.pr_url, t.merge_sha, t.merged_at, t.deployed_sha, t.deployed_at,
              a.id AS approval_id, a.head_sha AS approval_sha, a.actor AS approver,
              a.timestamp AS approved_at, r.id AS test_id,
              coalesce(json_extract(CASE WHEN json_valid(r.payload) THEN r.payload END,'$.commit'),r.head_sha) AS test_sha,
              json_extract(CASE WHEN json_valid(r.payload) THEN r.payload END,'$.outcome') AS test_outcome
       FROM tasks t LEFT JOIN events a ON a.id=(
           SELECT max(id) FROM events WHERE task_id=t.task_id AND event_type='approval')
       LEFT JOIN events r ON r.id=(
           SELECT max(id) FROM events WHERE task_id=t.task_id AND event_type='test_run')""",
    """CREATE VIEW v_audit_exceptions AS
       WITH reports AS (
           SELECT id, task_id, event_type, CASE WHEN json_valid(payload) THEN payload END AS body
           FROM events WHERE event_type IN ('follow_ups_logged', 'arbiter_ruled')
       ), findings AS (
           SELECT r.id, r.task_id, item.type, item.value
           FROM reports r JOIN json_each(CASE
               WHEN r.event_type='follow_ups_logged' THEN r.body
               WHEN json_extract(r.body,'$.routed')=1 AND json_type(r.body,'$.ruling')='object'
                   THEN json_extract(r.body,'$.ruling') END) sections
           JOIN json_each(CASE WHEN sections.type='array' THEN sections.value END) item
           WHERE sections.key IN ('items','pre_existing','follow_ups','known_flaws')
       )
       SELECT task_id, 'stale_approval' AS kind, approval_id AS event_id, approval_sha AS detail
         FROM v_change_audit WHERE approval_sha <> head_sha
       UNION ALL
       SELECT task_id, 'stale_tests', test_id, test_sha FROM v_change_audit WHERE test_sha <> head_sha
       UNION ALL
       SELECT task_id, 'override', id, method FROM v_human_signoffs WHERE method='override'
       UNION ALL
       SELECT task_id, 'override', id, 'migration' FROM events WHERE event_type='migration_override'
       UNION ALL
       SELECT task_id, 'open_follow_up', id,
              CASE WHEN type='object' THEN json_extract(value,'$.text') ELSE value END
         FROM findings WHERE type IN ('object','text')""",
)


def verify(conn):
    previous = None
    count = last_id = 0
    for row in conn.execute(f"SELECT {','.join(HASH_FIELDS)}, event_hash FROM events ORDER BY id"):
        if row[-2] != previous or row[-1] != digest(*row[:-1]):
            raise ValueError(f"Event {row[0]} does not match the chain.")
        previous, last_id = row[-1], row[0]
        count += 1
    tip = conn.execute("SELECT last_id, last_hash FROM audit_chain_tip WHERE singleton=1").fetchone()
    if tip is None or tuple(tip) != (last_id, previous):
        raise ValueError("The last event does not match the recorded chain tip.")
    return {"events": count, "last_event_id": last_id, "event_hash": previous}


def git_environment():
    # Git hooks can export paths to a different checkout.
    return {k: v for k, v in os.environ.items() if k not in (
        "GIT_DIR", "GIT_WORK_TREE", "GIT_COMMON_DIR", "GIT_INDEX_FILE", "GIT_OBJECT_DIRECTORY",
        "GIT_ALTERNATE_OBJECT_DIRECTORIES", "GIT_NAMESPACE", "GIT_CEILING_DIRECTORIES")}


def git_value(path, *args):
    if not path:
        return None
    try:
        result = subprocess.run(["git", *args], cwd=path, env=git_environment(), capture_output=True,
                                text=True, errors="replace", timeout=5)
    except (OSError, subprocess.TimeoutExpired):
        return None
    if result.returncode:
        return None
    return result.stdout.strip() or None


def current_head(path):
    if not path or not (Path(path) / ".git").exists():
        return None
    head = git_value(path, "rev-parse", "--verify", "HEAD")
    return head if head and FULL_SHA.fullmatch(head) else None


# What each tool sets in the shells it opens. RELAY_SESSION names any other tool.
AGENT_SESSION_VARIABLES = (("CLAUDECODE", "Claude Code"), ("CODEX_THREAD_ID", "Codex"), ("CODEX_SANDBOX", "Codex"))


def agent_session(env=None):
    """The agent tool whose shell this command runs in, or None for a plain terminal. Self-reported, like the actor."""
    env = os.environ if env is None else env
    named = env.get("RELAY_SESSION", "").strip()
    if named:
        return named
    return next((tool for variable, tool in AGENT_SESSION_VARIABLES if env.get(variable)), None)


def identity(path):
    actor = os.environ.get("RELAY_ACTOR", "").strip()
    if not actor:
        config = ("config",) if path else ("config", "--global")
        name = git_value(path or Path.home(), *config, "--get", "user.name")
        email = git_value(path or Path.home(), *config, "--get", "user.email")
        actor = f"{name} <{email}>" if name and email else name or email
    return current_head(path), actor or None


def capture(conn, task_id):
    row = conn.execute("SELECT worktree_path FROM tasks WHERE task_id=?", (task_id,)).fetchone()
    head, actor = identity(row[0] if row else None)
    if head:
        conn.execute("UPDATE tasks SET last_head_sha=? WHERE task_id=?", (head, task_id))
    return head, actor
