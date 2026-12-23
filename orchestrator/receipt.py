"""Export a task's PR Governance Receipt from one ledger snapshot."""

import html
import json
import re
import subprocess
import tempfile
from pathlib import Path

import audit_ledger
from printable import printable


def rows(conn, sql, task_id):
    return [dict(row) for row in conn.execute(sql, (task_id,))]


def build(conn, task_id):
    change = conn.execute("SELECT * FROM v_change_audit WHERE task_id=?", (task_id,)).fetchone()
    if change is None:
        raise ValueError(f"Unknown task: {task_id}")
    return {
        "schema_version": 1, "title": "PR Governance Receipt", "change": dict(change),
        "chain": audit_ledger.verify(conn),
        "signoffs": rows(conn, "SELECT * FROM v_human_signoffs WHERE task_id=? ORDER BY id", task_id),
        "steps": rows(conn, """SELECT step, phase, verdict, artifact_filename, content_hash, head_sha, actor
                               FROM steps WHERE task_id=? ORDER BY step""", task_id),
        "events": rows(conn, "SELECT * FROM events WHERE task_id=? ORDER BY id", task_id),
        "exceptions": rows(conn, """SELECT kind, event_id, detail FROM v_audit_exceptions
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
    lines.extend(["", "## Human sign-offs", ""])
    for signoff in data["signoffs"]:
        lines.append(f"- {words(signoff['timestamp'])}: {words(signoff['actor'])} approved "
                     f"{words(signoff['head_sha'])} ({words(signoff['method'])}).")
    if not data["signoffs"]:
        lines.append("No recorded sign-offs.")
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
