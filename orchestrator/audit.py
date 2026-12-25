"""Read the change register and record sign-offs and release references."""

import argparse
import csv
import json
import sqlite3
import sys
from contextlib import closing
from datetime import datetime
from pathlib import Path
from urllib.parse import urlsplit

import audit_ledger
import db
import settings
from printable import printable

COMMANDS = ("audit", "verify-chain", "receipt", "approve", "finalize", "deploy")


def utc_since(value):
    try:
        when = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError as error:
        raise argparse.ArgumentTypeError("Use an ISO date or timestamp.") from error
    return when.isoformat()


def query(conn, args):
    select = "SELECT a.* FROM v_change_audit a"
    if args.exceptions:
        select = """SELECT a.task_id, a.repo, e.kind, e.event_id, e.detail FROM v_change_audit a
                    JOIN """ + db.AUDIT_EXCEPTIONS + " e USING(task_id)"
    filters, params = [], {}
    if args.repo:
        filters.append("a.repo=:repo")
        params["repo"] = args.repo
    if args.commit:
        filters.append("""(a.merge_sha=:sha OR a.deployed_sha=:sha OR a.head_sha=:sha OR a.test_sha=:sha
                    OR EXISTS (SELECT 1 FROM events WHERE task_id=a.task_id AND (head_sha=:sha OR
                        (event_type='test_run' AND json_extract(CASE WHEN json_valid(payload)
                            THEN payload END,'$.commit')=:sha)))
                    OR EXISTS (SELECT 1 FROM steps WHERE task_id=a.task_id AND head_sha=:sha))""")
        params["sha"] = args.commit
    if args.since:
        filters.append("""(julianday(a.updated)>=julianday(:since) OR EXISTS (
                     SELECT 1 FROM events WHERE task_id=a.task_id AND julianday(timestamp)>=julianday(:since)))""")
        params["since"] = args.since
    if filters:
        select += " WHERE " + " AND ".join(filters)
    return conn.execute(select + " ORDER BY a.task_id" + (", e.event_id, e.kind" if args.exceptions else ""), params)


def render(cursor, fmt):
    columns = [col[0] for col in cursor.description]
    if fmt == "json":
        print(json.dumps([dict(row) for row in cursor], indent=2))
    elif fmt == "csv":
        writer = csv.writer(sys.stdout)
        writer.writerow(columns)
        writer.writerows(cursor)
    else:
        rows = [columns] + [[printable(v) if v is not None else "" for v in row] for row in cursor]
        widths = [max(map(len, col)) for col in zip(*rows)]
        for row in rows:
            print("  ".join(v.ljust(w) for v, w in zip(row, widths)).rstrip())


NO_ACTOR = ("Relay does not know whose approval to record. Set git's user.name and user.email, or "
            "RELAY_ACTOR, then try again.")


def _approve(conn, task_id, seen_head=None) -> tuple[str | None, str | None, str | None]:
    """Sign off the commit the task's checkout holds. Returns (problem, head, actor)."""
    with db.transaction(conn):
        task = conn.execute("SELECT * FROM tasks WHERE task_id=?", (task_id,)).fetchone()
        if task is None:
            return f"Unknown task: {task_id}", None, None
        head, actor = audit_ledger.identity(task["worktree_path"])
        if not head:
            return "The task has no checkout with a commit to approve.", None, None
        if not actor:
            return NO_ACTOR, None, None
        db.record_approval(conn, task_id, phase=task["current_phase"], next_phase=None,
                           method="signoff", identity=(head, actor), seen_head=seen_head)
    return None, head, actor


def approve(conn, task_id, seen_head=None) -> str | None:
    """Sign off the commit the task's checkout holds. Returns why not, or None when recorded."""
    problem, _, _ = _approve(conn, task_id, seen_head=seen_head)
    return problem


def record_release(conn, args):
    task_id = args.task_id
    if args.command == "approve":
        problem, head, actor = _approve(conn, task_id)
        if problem:
            raise ValueError(problem)
        print(f"Approved {task_id} at {head[:12]} (recorded as {actor}; unverified).")
        return
    with db.transaction(conn):
        task = conn.execute("SELECT * FROM tasks WHERE task_id=?", (task_id,)).fetchone()
        if task is None:
            raise ValueError(f"Unknown task: {task_id}")
        head, actor = audit_ledger.identity(task["worktree_path"])
        if not head:
            raise ValueError("A checkout with a commit is required.")
        if not actor:
            raise ValueError(NO_ACTOR)
        refusal = db.release_refusal(conn, task_id, required=True, identity=(head, actor))
        if refusal:
            return refusal
        when = db._now()
        if args.command == "finalize":
            url = urlsplit(args.pr_url)
            if (args.pr_number < 1 or url.scheme != "https" or not url.hostname or url.username or
                    url.password or url.query or url.fragment):
                raise ValueError("Provide a positive PR number and an HTTPS PR URL without credentials.")
            fields = {"pr_number": args.pr_number, "pr_url": args.pr_url, "merge_sha": args.merge_sha}
            date_field = "merged_at"
        else:
            if args.deployed_sha not in (task["merge_sha"], head):
                raise ValueError("The deployed commit must match the merge or the approved commit.")
            fields = {"deployed_sha": args.deployed_sha}
            date_field = "deployed_at"
        if task[date_field]:
            if all(task[k] == v for k, v in fields.items()):
                return
            raise ValueError("This task already has a different release record.")
        fields[date_field] = when
        conn.execute("UPDATE tasks SET " + ", ".join(f"{k}=?" for k in fields) + " WHERE task_id=?",
                     (*fields.values(), task_id))
        conn.execute("INSERT INTO events(task_id,event_type,head_sha,actor,payload,timestamp) VALUES(?,?,?,?,?,?)",
                     (task_id, "pr_merged" if args.command == "finalize" else "deployed", head, actor,
                      json.dumps(fields), when))


def commit_sha(value):
    if not audit_ledger.FULL_SHA.fullmatch(value):
        raise argparse.ArgumentTypeError("Use a full lowercase Git object ID.")
    return value


def run(argv):
    parser = argparse.ArgumentParser(prog="relay " + argv[0])
    command = argv[0]
    if command in ("approve", "finalize", "deploy", "receipt"):
        parser.add_argument("task_id")
    if command == "audit":
        parser.add_argument("--commit", type=commit_sha)
        parser.add_argument("--repo")
        parser.add_argument("--since", type=utc_since)
        parser.add_argument("--exceptions", action="store_true")
        parser.add_argument("--format", choices=("table", "json", "csv"), default="table")
    elif command == "receipt":
        parser.add_argument("--output-dir", type=Path)
        parser.add_argument("--sign", metavar="KEY", type=Path)
        parser.add_argument("--attach-git-note", action="store_true")
    elif command == "finalize":
        parser.add_argument("--pr-number", required=True, type=int)
        parser.add_argument("--pr-url", required=True)
        parser.add_argument("--merge-sha", required=True, type=commit_sha)
    elif command == "deploy":
        parser.add_argument("--deployed-sha", required=True, type=commit_sha)
    args = parser.parse_args(argv[1:])
    args.command = command
    writing = command in ("approve", "finalize", "deploy")
    try:
        if not settings._sqlite_enabled(settings.load_config()):
            raise ValueError("This command requires the SQLite ledger.")
        settings.configure_ledger()
        with closing(db.connect_existing(settings._db_path(), read_only=not writing)) as conn:
            if db.ledger_version(conn) < 2:
                raise ValueError("Audit data requires ledger version 2. Run relay list to upgrade.")
            if writing:
                refusal = record_release(conn, args)
                if refusal:
                    print(f"Error: {refusal}", file=sys.stderr)
                    return 1
            else:
                conn.execute("BEGIN")
                if command == "audit":
                    render(query(conn, args), args.format)
                elif command == "verify-chain":
                    result = audit_ledger.verify(conn)
                    print(f"Verified {result['events']} events. Last hash: {result['event_hash'] or 'empty'}")
                else:
                    import receipt
                    receipt.export(conn, args)
    except (ValueError, OSError, sqlite3.Error, db.DatabaseUnavailable) as error:
        print(f"Error: {printable(error, 1000)}", file=sys.stderr)
        return 1
    return 0
