"""One command at a time may move a task.

`relay next` reads a report, runs the tests, records the outcome and starts
the next role. Two of them at once on one task would do each of those
twice. So every command that moves a task holds the task's lock for as long
as it runs, a role started by `--auto` included, and a second one is
refused before it reads or records anything.

The lock is a file under `locks/` in Relay's home. The system lets go of it
when the process ends, however it ends, so it is never left held. The file
itself is kept: removing it would let a third command lock a new file while
the second still holds the old one.

`relay note` and `relay abort` do not take it. The owner can always leave a
note or stop a task, whatever is running.
"""

import fcntl
from contextlib import contextmanager
from pathlib import Path

# The commands that read a task's state and then move it.
MOVING_COMMANDS = ("start", "next", "run", "resume", "override", "send-back", "decide", "resize")


class TaskBusy(Exception):
    """Another relay command is moving this task."""


def lock_path(relay_home: Path, task_id: str) -> Path:
    return Path(relay_home) / "locks" / f"{task_id}.run.lock"


@contextmanager
def held(relay_home: Path, task_id: str):
    """Hold the task's lock for the body, or raise TaskBusy at once. The
    caller has already checked that `task_id` is safe as a file name."""
    path = lock_path(relay_home, task_id)
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "a") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise TaskBusy(task_id) from None
        yield
