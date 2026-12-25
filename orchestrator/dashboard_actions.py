"""What the dashboard may change, and how.

It changes nothing itself. Each action here checks what the page sent and
then runs the same `relay` command a person would type, in a child process.
So the engine's checks, locks and records are the only ones there are, and
anything the dashboard can do can be done without it.

A decision carries the step, the gate and a fingerprint of the evidence the
page showed. `relay decide` refuses it when any of them has moved on.
"""

import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
from datetime import datetime
from pathlib import Path

import board_view
import running
import settings
from printable import printable

RELAY = Path(__file__).resolve().parent / "relay.py"
COMMAND_SECONDS = 900  # `decide` can run the project's tests, which have their own limit
START_SECONDS = 1.0    # how long a detached run is watched for a refusal
MOST_OUTPUT = 20_000
MOST_TEXT = 20_000
LOGS = "logs"


class BadRequest(Exception):
    """What the page sent cannot be acted on. Nothing was run."""


# ---------------------------------------------------------------------------
# Checking what was sent
# ---------------------------------------------------------------------------

def _text(body: dict, name: str, *, required: bool = False, most: int = MOST_TEXT) -> str:
    value = body.get(name)
    if value is None or value == "":
        if required:
            raise BadRequest(f"{name} is missing")
        return ""
    if not isinstance(value, str) or len(value) > most or "\0" in value:
        raise BadRequest(f"{name} must be text of at most {most} characters")
    return value


def _word(body: dict, name: str, allowed: tuple | re.Pattern, *, required: bool = True) -> str:
    value = _text(body, name, required=required, most=200)
    fits = allowed.fullmatch(value) if isinstance(allowed, re.Pattern) else value in allowed
    if value and not fits:
        raise BadRequest(f"{name} is not one Relay knows")
    return value


def task_id_of(value: str) -> str:
    if not board_view.TASK_ID.fullmatch(value) or len(value) > 200:
        raise BadRequest("that is not a task id")
    return value


# ---------------------------------------------------------------------------
# Running relay
# ---------------------------------------------------------------------------

def _environment() -> dict[str, str]:
    """The dashboard's own environment, agent session and all: a dashboard
    an agent started records what it does as that agent's."""
    return {**os.environ, "RELAY_VIA": "dashboard", "PYTHONUNBUFFERED": "1"}


def _answer(code: int, output: str) -> dict:
    return {"ok": code == 0, "exit_code": code, "output": _plain(output)[-MOST_OUTPUT:]}


def _plain(text: str) -> str:
    return "".join(character for character in text if character in "\n\t" or character.isprintable())


def _relay(*arguments: str) -> dict:
    try:
        done = subprocess.run([sys.executable, str(RELAY), *arguments], env=_environment(), cwd=settings.RELAY_HOME,
                              stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                              text=True, errors="replace", timeout=COMMAND_SECONDS)
    except subprocess.TimeoutExpired as slow:
        output = slow.stdout.decode("utf-8", "replace") if isinstance(slow.stdout, bytes) else slow.stdout or ""
        return _answer(1, output + "\nThis took longer than 15 minutes and was stopped.")
    return _answer(done.returncode, done.stdout)


def _with_note(note: str, *arguments: str) -> dict:
    """The note goes by file, so it never shows in the process list."""
    if not note.strip():
        return _relay(*arguments)
    descriptor, path = tempfile.mkstemp(prefix="relay-note-")  # mkstemp makes it readable by this user only
    try:
        with os.fdopen(descriptor, "w") as file:
            file.write(note)
        return _relay(*arguments, "--note-file", path)
    finally:
        Path(path).unlink(missing_ok=True)


def start_run(task_id: str) -> dict:
    """`relay run` on its own, so it goes on when the dashboard is closed.
    Watched for a moment: a refusal comes at once and is shown."""
    if shutil.which("claude") is None:
        return _answer(1, "Claude Code (`claude`) is not on this dashboard's PATH, so no role can be started. "
                          "Install it, then start the dashboard again.")
    # The task's lock refuses a second run in any case. On a busy machine that refusal can come
    # after the watch below has ended, so a run already under way is looked for first.
    if any(process.task == task_id for process in running.alive_processes(settings.RELAY_HOME)):
        return _answer(1, f"Not run: another relay command is working on {task_id}. Try again when it has finished.")
    folder = settings.RELAY_HOME / LOGS
    folder.mkdir(mode=0o700, exist_ok=True)
    log = folder / f"run-{task_id}-{datetime.now():%Y%m%d-%H%M%S-%f}.log"
    descriptor = os.open(log, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
    with os.fdopen(descriptor, "wb") as output:
        run = subprocess.Popen([sys.executable, str(RELAY), "run", task_id], env=_environment(),
                               cwd=settings.RELAY_HOME, stdin=subprocess.DEVNULL, stdout=output,
                               stderr=subprocess.STDOUT, start_new_session=True)
    until = time.monotonic() + START_SECONDS
    while time.monotonic() < until and run.poll() is None:
        time.sleep(0.05)
    if run.returncode is None:
        _reap_later(run)
    if run.returncode:
        return _answer(run.returncode, log.read_text(errors="replace"))
    return _answer(0, f"Running. Its output goes to {log}")


def _reap_later(run: subprocess.Popen) -> None:
    """Collect the child's exit when it comes, so it does not stay a zombie
    for as long as the dashboard is open."""
    import threading
    threading.Thread(target=run.wait, daemon=True).start()


# ---------------------------------------------------------------------------
# The actions
# ---------------------------------------------------------------------------

_SEEN = re.compile(r"[0-9a-f]{16}")
_WORD = re.compile(r"[a-z0-9][a-z0-9_-]{0,59}")  # never starts with "-", so never a flag
_YES_NO = ("yes", "no")


def decide(task_id: str, body: dict) -> dict:
    """One choice at the gate the page showed. With `go_on`, the next role
    is started when the decision is recorded."""
    choice = _word(body, "choice", _WORD)
    step = body.get("step")
    if not isinstance(step, int) or isinstance(step, bool) or step < 1:
        raise BadRequest("step must be a number")
    arguments = ["decide", task_id, choice, "--step", str(step), "--gate", _word(body, "gate", _WORD),
                 "--seen", _word(body, "seen", _SEEN)]
    phase = _word(body, "phase", (*settings.PIPELINE_ORDER, "done"), required=False)
    if phase:
        arguments += ["--to", phase]
    answer = _with_note(_text(body, "note"), *arguments)
    if answer["ok"] and body.get("go_on") is True:
        started = start_run(task_id)
        answer["started"] = started["ok"]
        if not started["ok"]:
            answer["output"] += "\n\nThe decision is recorded, but the next role was not started:\n" + started["output"]
    return answer


def note(task_id: str, body: dict) -> dict:
    return _with_note(_text(body, "note", required=True), "note", task_id)


def run(task_id: str, body: dict) -> dict:
    return start_run(task_id)


def stop(task_id: str, body: dict) -> dict:
    return _relay("stop", task_id)


def abort(task_id: str, body: dict) -> dict:
    """For a task that waits on nobody. One at a gate is aborted there, as a choice."""
    if body.get("confirm") != task_id:
        raise BadRequest("aborting needs the task's id as confirmation")
    return _relay("abort", task_id)


def new_task(body: dict) -> dict:
    task_id = task_id_of(_text(body, "id", required=True, most=200))
    criteria = body.get("criteria") or []
    if not isinstance(criteria, list) or len(criteria) > 50 or not all(isinstance(line, str) for line in criteria):
        raise BadRequest("criteria must be a list of lines")
    arguments = ["new", task_id, f"--repo={_word(body, 'project', board_view.TASK_ID)}",
                 f"--goal={_text(body, 'goal', required=True)}", f"--size={_word(body, 'size', settings_sizes())}",
                 f"--risky={_word(body, 'risky', _YES_NO)}", f"--deploy={_word(body, 'deploy', _YES_NO)}"]
    title = _text(body, "title", most=200)
    if title:
        arguments.append(f"--title={title}")
    arguments += [f"--criterion={line}" for line in criteria if line.strip()]
    if body.get("start") is not True:
        return {**_relay(*arguments), "task": task_id}
    answer = _relay(*arguments, "--start")
    if answer["ok"]:
        started = start_run(task_id)
        if not started["ok"]:
            answer["output"] += "\n\nThe task is started, but no role was launched:\n" + started["output"]
    return {**answer, "task": task_id}


def settings_sizes() -> tuple[str, ...]:
    return ("fix", "feature", "project")


def add_project(body: dict) -> dict:
    """`relay init` on a folder the owner typed."""
    folder = Path(_text(body, "path", required=True, most=4000)).expanduser()
    if not folder.is_absolute() or not folder.is_dir():
        raise BadRequest(f"{printable(str(folder), 300)} is not a folder on this computer. Give its full path.")
    arguments = ["init", str(folder), "--yes"]
    alias = _word(body, "alias", board_view.TASK_ID, required=False)
    if alias:
        arguments.append(f"--alias={alias}")
    command = _text(body, "test_command", most=1000)
    if command:
        arguments.append(f"--test-command={command}")
    return _relay(*arguments)


ON_A_TASK = {"decide": decide, "note": note, "run": run, "stop": stop, "abort": abort}
ELSEWHERE = {"/api/tasks": new_task, "/api/projects": add_project}
