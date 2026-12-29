"""A Relay home of its own with real repositories, a real ledger and the
demo's scripted roles, driven only through the `relay` command. Tests of
the dashboard and the everyday commands use it, so what they check is what
a person gets."""

import json
import subprocess
import sys
import time
import urllib.error
import urllib.request

import demo
import settings
from demo_scenarios import ALL_TASKS

TASKS = {task["id"]: task for task in ALL_TASKS}


def workspace(root, *projects: str) -> demo.Workspace:
    made = demo.Workspace(root.resolve())
    # As a person at a terminal: the demo names itself as an agent session, and these tests play the owner.
    made.env.pop("RELAY_SESSION")
    made.env["RELAY_ACTOR"] = "Test Owner"
    made.prepare()
    for name in projects:
        made.add_project(name)
    return made


def use_test_command(made: demo.Workspace, name: str, command: str) -> None:
    """Commit another test command for a project, already accepted. For one
    that waits or never ends, which Relay could not run once to prove it."""
    folder = made.repos / name
    (folder / ".relay" / "profile.yaml").write_text(
        f"schema_version: 1\ncommands:\n  test: {json.dumps(command)}\n")
    made.git(folder, "commit", "--quiet", "--all", "--message", "another test command")
    path = made.home / "registry.yaml"
    listed = settings.load_yaml(path.read_text())
    listed["test_setups"][name].update(command=command, test_report=None)
    path.write_text(settings.dump_yaml(listed))


def replace_role(made: demo.Workspace, shell: str) -> None:
    """Put another stand-in in place of Claude Code."""
    (made.root / "bin" / "claude").write_text(f"#!/bin/sh\n{shell}\n")


class Dashboard:
    """`relay dashboard` in a process of its own, and a client for it."""

    def __init__(self, made: demo.Workspace, *flags: str):
        self.process = subprocess.Popen(
            [sys.executable, str(demo.ORCHESTRATOR / "relay.py"), "dashboard", "--no-open", "--port", "0", *flags],
            env=made.env, cwd=made.root, stdout=subprocess.PIPE, text=True)
        self.address = self.process.stdout.readline().split(": ", 1)[1].strip()
        self.origin, _, self.key = self.address.partition("/#key=")

    def __enter__(self):
        return self

    def __exit__(self, *problem):
        self.process.terminate()
        self.process.wait(timeout=20)
        self.process.stdout.close()

    def request(self, path: str, body=None, headers: dict | None = None, method: str | None = None):
        """(status, headers, text)"""
        sent = {"X-Relay-Key": self.key, **({"Content-Type": "application/json"} if body is not None else {}),
                **(headers or {})}
        data = None if body is None else body if isinstance(body, bytes) else json.dumps(body).encode()
        request = urllib.request.Request(self.origin + path, data=data, method=method,
                                         headers={name: value for name, value in sent.items() if value is not None})
        try:
            with urllib.request.urlopen(request, timeout=60) as answer:
                return answer.status, answer.headers, answer.read().decode()
        except urllib.error.HTTPError as refused:
            return refused.code, refused.headers, refused.read().decode()

    def get(self, path: str) -> dict:
        status, _, text = self.request(path)
        assert status == 200, text
        return json.loads(text)

    def post(self, path: str, body: dict) -> dict:
        status, _, text = self.request(path, body)
        assert status == 200, text
        return json.loads(text)

    def task(self, task_id: str) -> dict:
        return self.get(f"/api/tasks/{task_id}")

    def state(self, task_id: str) -> str:
        return next(task["state"] for task in self.get("/api/overview")["tasks"] if task["id"] == task_id)

    def wait_for(self, task_id: str, *states: str, seconds: float = 40) -> str:
        until = time.monotonic() + seconds
        while (state := self.state(task_id)) not in states:
            assert time.monotonic() < until, f"{task_id} is still {state}"
            time.sleep(0.2)
        return state
