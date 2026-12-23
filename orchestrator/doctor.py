"""Relay doctor: install and task health diagnostic.

Scaffold only. Real checks (install validity, registry, agents, tasks, lock
state) land in subsequent commits. This module exists so `relay doctor` is
a real, wired-up command surface that future passes can fill in.
"""
from __future__ import annotations

from datetime import datetime


HEADER = "relay doctor"


def run_doctor() -> int:
    """Print the doctor header and return an exit code.

    Returns:
        0 if no errors. The scaffold always returns 0 because no checks run.
        Future versions will return 1 when any ERROR-severity check fails.
    """
    timestamp = datetime.now().strftime("%Y-%m-%d %H:%M")
    print(f"{HEADER} ({timestamp})")
    print()
    print("No checks implemented yet. This is a scaffold.")
    print(
        "Future versions will check: install health, registry validity, "
        "agent files, task state, and lock state."
    )
    return 0
