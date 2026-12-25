"""Export a task's PR Governance Receipt from one ledger snapshot."""

import html
import json
import re
import subprocess
import tempfile
from pathlib import Path

import audit_ledger
import db
from printable import printable


def rows(conn, sql, task_id):
    return [dict(row) for row in conn.execute(sql, (task_id,))]


def approvals(conn, task_id):
    """Every recorded approval, each naming the agent tool whose session recorded it, if one did."""
    found = rows(conn, "SELECT * FROM v_human_signoffs WHERE task_id=? ORDER BY id", task_id)
    for approval in found:
        payload = conn.execute("SELECT payload FROM events WHERE id=?", (approval["id"],)).fetchone()[0]
        try:
            details = json.loads(payload or "{}")
        except (ValueError, RecursionError):
            details = {}
        approval["agent_session"] = details.get("agent_session") if isinstance(details, dict) else None
    return found


def is_agent_move(approval):
    return approval["method"] == "override" and approval["agent_session"] is not None


def approval_line(approval):
    session = approval["agent_session"]
    return (f"- {words(approval['timestamp'])}: {words(approval['actor'])} approved "
            f"{words(approval['head_sha'])} ({words(approval['method'])})"
            + (f", recorded in a {words(session)} session." if session else "."))


def build(conn, task_id):
    change = conn.execute("SELECT * FROM v_change_audit WHERE task_id=?", (task_id,)).fetchone()
    if change is None:
        raise ValueError(f"Unknown task: {task_id}")
    return {
        "schema_version": 1, "title": "PR Governance Receipt", "change": dict(change),
        "chain": audit_ledger.verify(conn),
        "signoffs": approvals(conn, task_id),
        "steps": rows(conn, """SELECT step, phase, verdict, artifact_filename, content_hash, head_sha, actor
                               FROM steps WHERE task_id=? ORDER BY step""", task_id),
        "events": rows(conn, "SELECT * FROM events WHERE task_id=? ORDER BY id", task_id),
        "exceptions": rows(conn, f"""SELECT kind, event_id, detail FROM {db.AUDIT_EXCEPTIONS}
                                    WHERE task_id=? ORDER BY event_id, kind, detail""", task_id),
    }


def words(value):
    if value is None:
        return "unknown"
    text = html.escape(printable(value, 2048), quote=False)
    return re.sub(r"([\\`*_{}\[\]()#+.!|])", r"\\\1", text)


def markdown(data):
    change = data["change"]
    lines = ["# PR Governance Receipt", "", f"Task: {words(change['task_id'])}", ""]
    for field in ("repo", "pr_number", "pr_url", "merge_sha", "merged_at", "deployed_sha",
                  "deployed_at", "head_sha", "test_sha", "test_outcome"):
        lines.append(f"- {field}: {words(change[field])}")
    lines.extend(["", "## Recorded approvals", "",
                  "The names are what the command was given. Relay did not verify who ran it.", ""])
    signoffs = [a for a in data["signoffs"] if not is_agent_move(a)]
    moves = [a for a in data["signoffs"] if is_agent_move(a)]
    lines.extend(map(approval_line, signoffs))
    if not signoffs:
        lines.append("None recorded.")
    if moves:
        lines.extend(["", "## Moved on by an agent session", "",
                      "Each line is an override run in an agent's session. None of them counts as an approval.", ""])
        lines.extend(f"- {words(a['timestamp'])}: {words(a['agent_session'])} moved the task to "
                     f"{words(a['next_phase'])} at {words(a['head_sha'])}." for a in moves)
    lines.extend(["", "## Exceptions", ""])
    for item in data["exceptions"]:
        lines.append(f"- Event {item['event_id']}: {item['kind']}, {words(item['detail'])}")
    if not data["exceptions"]:
        lines.append("No recorded exceptions.")
    chain = data["chain"]
    lines.extend(["", f"Ledger through event {chain['last_event_id']}: {chain['event_hash']}", ""])
    return "\n".join(lines)


def export(conn, args):
    data = build(conn, args.task_id)
    # Keep the default filename independent of historical task IDs that contain paths.
    dest = args.output_dir or Path("relay-receipt")
    if dest.exists() or dest.is_symlink():
        raise ValueError(f"Output already exists: {dest}")
    target = data["change"]["merge_sha"] or data["change"]["head_sha"]
    worktree = conn.execute("SELECT worktree_path FROM tasks WHERE task_id=?", (args.task_id,)).fetchone()[0]
    if args.attach_git_note and (not target or not audit_ledger.FULL_SHA.fullmatch(target) or not worktree):
        raise ValueError("Attaching a note requires a recorded commit and task checkout.")
    with tempfile.TemporaryDirectory(dir=dest.parent) as scratch:
        bundle = Path(scratch) / "receipt"
        bundle.mkdir(mode=0o700)
        encoded = json.dumps(data, ensure_ascii=True, indent=2, sort_keys=True) + "\n"
        document = bundle / "receipt.json"
        document.write_bytes(encoded.encode("ascii"))
        (bundle / "receipt.md").write_text(markdown(data), encoding="utf-8")
        if args.sign:
            result = subprocess.run(["ssh-keygen", "-Y", "sign", "-f", str(args.sign.resolve()),
                                     "-n", "relay-receipt", str(document)], capture_output=True)
            if result.returncode:
                raise ValueError("ssh-keygen could not sign the receipt.")
        # Reserve the destination before publishing. Never replace another export.
        dest.mkdir(mode=0o700)
        try:
            bundle.replace(dest)
        except OSError:
            dest.rmdir()
            raise
    if args.attach_git_note:
        note = encoded
        if args.sign:
            signature = (dest / "receipt.json.sig").read_text(encoding="ascii")
            note = json.dumps({"receipt_json": encoded, "signature": signature}, indent=2)
        result = subprocess.run(["git", "notes", "--ref=refs/notes/relay", "add", "-F", "-", target],
                                cwd=worktree, env=audit_ledger.git_environment(), input=note, capture_output=True, text=True)
        if result.returncode:
            raise ValueError(f"Receipt saved in {dest}. Git could not add the note at {target}.")
    print(f"Receipt saved in {dest}.")
