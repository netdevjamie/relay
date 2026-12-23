"""Holds a process record (running.py) until told to let go.

Usage: running_record_worker.py <relay home> <version> <signals folder>
Touches <signals>/held once the record is made, then waits for
<signals>/release and exits."""

import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import running  # noqa: E402

relay_home, version, signals = Path(sys.argv[1]), sys.argv[2], Path(sys.argv[3])
with running.this_process_recorded(relay_home, version, ["next"]):
    (signals / "held").touch()
    deadline = time.time() + 120
    while not (signals / "release").exists() and time.time() < deadline:
        time.sleep(0.02)
