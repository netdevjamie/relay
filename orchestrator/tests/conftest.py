"""Shared test set-up.

No test may keep the real machine awake or read when it last slept: both
would make the suite depend on the laptop it runs on. Tests of awake.py
itself replace these again with what they need.

No test may read or write the real install either. RELAY_HOME is set to a
new temporary folder here, before any test module imports settings (which
reads it once), so `relay.main()` run in-process, and every child process
that inherits the environment, works on that folder.

The ledger upgrade policy settings.configure_ledger() hands db.py is put
back to db's default after each test, so a hold one test set up never
holds another test's upgrade.
"""

import atexit
import os
import shutil
import sys
import tempfile
from pathlib import Path

import pytest

_TEST_RELAY_HOME = tempfile.mkdtemp(prefix="relay-test-home-")
os.environ["RELAY_HOME"] = _TEST_RELAY_HOME
os.environ["RELAY_KEEP_AWAKE"] = "0"  # the relay commands tests start in processes of their own
atexit.register(shutil.rmtree, _TEST_RELAY_HOME, ignore_errors=True)

# The suite may itself run inside an agent's session. What a command records of that must not depend on it.
for _variable in ("RELAY_SESSION", "CLAUDECODE", "CODEX_THREAD_ID", "CODEX_SANDBOX"):
    os.environ.pop(_variable, None)

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import awake
import db


@pytest.fixture(autouse=True)
def no_real_keep_awake(monkeypatch):
    held = []
    monkeypatch.setattr(awake, "hold", lambda task_dir, seconds: held.append((task_dir, seconds)) or False)
    monkeypatch.setattr(awake, "sleeps_between", lambda started, finished: [])
    return held


@pytest.fixture(autouse=True)
def no_upgrade_policy_left_behind():
    yield
    db.set_upgrade_policy()
