"""`relay demo`: see what Relay does, in a throwaway project.

The engine is the real one, run as you would run it: every step below is a
`relay` command in a child process, with a home, a repository and a ledger
of its own in a temporary folder. Only Claude Code is replaced, by a script
(demo_role.py) that says so in every report. Nothing leaves this machine,
and your own Relay, projects and settings are not read or changed.
"""

import argparse
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from audit_ledger import AGENT_SESSION_VARIABLES
from demo_scenarios import ALL_TASKS, CAP_SLUGS, COMMAND_LINE, PROJECTS

ORCHESTRATOR = Path(__file__).resolve().parent
RUN_BY = "Relay's demo script"


class DemoFailed(Exception):
    """The demo did not go as it should. That is a fault worth reporting."""


class Workspace:
    """The demo's own home, repositories and environment."""

    def __init__(self, root: Path):
        self.root = root
        self.home = root / "relay-home"
        self.repos = root / "projects"
        self.env = self._environment()

    def _environment(self) -> dict[str, str]:
        kept = {name: value for name, value in os.environ.items()
                if not name.startswith(("GIT_", "RELAY_", "CLAUDE"))}
        return {**kept, "RELAY_HOME": str(self.home), "PATH": f"{self.root / 'bin'}{os.pathsep}{kept.get('PATH', '')}",
                # Decisions the demo makes are recorded as the demo's, never as a person's.
                "RELAY_SESSION": RUN_BY, "RELAY_ACTOR": RUN_BY,
                "GIT_CONFIG_GLOBAL": os.devnull, "GIT_CONFIG_NOSYSTEM": "1",
                "GIT_AUTHOR_NAME": "Relay demo", "GIT_AUTHOR_EMAIL": "demo@example.invalid",
                "GIT_COMMITTER_NAME": "Relay demo", "GIT_COMMITTER_EMAIL": "demo@example.invalid",
                "PYTHONDONTWRITEBYTECODE": "1"}

    def prepare(self) -> None:
        self.home.mkdir(parents=True)
        config = (ORCHESTRATOR / "config.example.yaml").read_text()
        (self.home / "config.yaml").write_text(config + "\nkeep_awake_seconds: 0\n")
        programs = self.root / "bin"
        programs.mkdir()
        # The demo's tests run on Relay's own Python, whatever python3 is here.
        for name, runs in (("claude", f'"{sys.executable}" "{ORCHESTRATOR / "demo_role.py"}"'),
                           ("python3", f'"{sys.executable}"')):
            (programs / name).write_text(f'#!/bin/sh\nexec {runs} "$@"\n')
            (programs / name).chmod(0o755)

    def relay(self, *arguments: str, may_fail: bool = False, cwd: Path | None = None,
              env: dict[str, str] | None = None) -> str:
        done = subprocess.run([sys.executable, str(ORCHESTRATOR / "relay.py"), *arguments], env=env or self.env,
                              cwd=cwd or self.root, capture_output=True, text=True)
        if done.returncode and not may_fail:
            raise DemoFailed(f"relay {' '.join(arguments)} ended with {done.returncode}:\n"
                             f"{done.stdout}{done.stderr}")
        return done.stdout + (done.stderr if done.returncode else "")

    def git(self, repo: Path, *arguments: str) -> None:
        subprocess.run(["git", "-C", str(repo), *arguments], env=self.env, check=True, capture_output=True)

    def add_project(self, name: str) -> None:
        repo = self.repos / name
        repo.mkdir(parents=True)
        for file_name, text in PROJECTS[name].items():
            (repo / file_name).write_text(text)
        (repo / ".gitignore").write_text("__pycache__/\n")
        self.git(repo, "init", "--quiet", "--initial-branch", "main")
        self.relay("init", str(repo), "--yes")
        self.git(repo, "add", "--all")
        self.git(repo, "commit", "--quiet", "--message", f"Start {name}")
        self.accept_tests(name)

    def accept_tests(self, name: str) -> None:
        """Only an owner accepts a project's test command, never an agent's
        session. This project and this home are the demo's own, so it does."""
        owner = {variable: value for variable, value in self.env.items()
                 if variable not in ("RELAY_SESSION", *(marker for marker, _ in AGENT_SESSION_VARIABLES))}
        self.relay("profile", name, "--accept", env=owner)

    def new_task(self, task: dict, *flags: str, may_fail: bool = False) -> str:
        criteria = [part for line in task["criteria"] for part in ("--criterion", line)]
        return self.relay("new", task["id"], "--repo", task["repo"], "--goal", task["goal"], "--size", task["size"],
                          "--risky", task["risky"], "--deploy", task.get("deploy", "no"), *criteria, *flags,
                          may_fail=may_fail)

    def status(self, task_id: str) -> dict:
        return json.loads(self.relay("status", task_id, "--json"))


# ---------------------------------------------------------------------------
# The walk-through
# ---------------------------------------------------------------------------

def _say(text: str = "") -> None:
    print(text, flush=True)


def _expect(condition: bool, what: str) -> None:
    if not condition:
        raise DemoFailed(f"expected {what}")


def _step_line(step: dict, runs: dict) -> str:
    words = f"  {step['step']}. {step['phase'].capitalize():<9} says {step['verdict']}"
    run = runs.get(step["step"])
    if not run:
        return words
    passed = run["outcome"] == "passed"
    return (f"{words}\n     Relay     ran the tests at {run['commit'][:7]}: {run['outcome'].upper()}"
            + ("" if passed else ". Back to the Builder."))


def walk_through(demo: Workspace) -> None:
    _say("Relay runs the work through separate roles, runs your tests itself, and stops for you.")
    _say("In this demo a script plays the roles. No AI model, no network, nothing of yours is touched.\n")
    demo.add_project("slugify")

    task = CAP_SLUGS["id"]
    _say(f"1. A small task: {CAP_SLUGS['goal']}")
    _say(f"   $ relay new {task} --repo slugify --size fix --goal ... --start --auto")
    _say(f"   $ relay run {task}\n")
    demo.new_task(CAP_SLUGS, "--start", "--auto")
    demo.relay("run", task)
    status = demo.status(task)
    runs = {run["step"]: run for run in status["test_runs"]}
    for step in status["history"]:
        _say(_step_line(step, runs))
    outcomes = [run["outcome"] for run in status["test_runs"]]
    _expect(outcomes == ["failed", "passed"], f"a failed run and then a passing one, not {outcomes}")
    _expect(status["task"]["status"] == "completed", "the task to be completed")
    _expect(runs[1]["commit"] != runs[2]["commit"], "the second run at a new commit")
    _say("\n   The Builder said its tests passed. Relay ran them, saw they did not, and sent it back.\n")

    receipt = demo.root / "receipt"
    demo.relay("receipt", task, "--output-dir", str(receipt))
    chain = json.loads((receipt / "receipt.json").read_text())["chain"]
    _say("2. A receipt of what happened")
    _say(f"   $ relay receipt {task}")
    _say(f"   receipt.json and receipt.md: {len(status['history'])} steps, {len(outcomes)} test runs, "
         f"{chain['events']} recorded events")

    gate_task = COMMAND_LINE["id"]
    _say(f"\n3. A task with a decision in it: {COMMAND_LINE['goal']}")
    demo.new_task(COMMAND_LINE, "--start", "--auto")
    demo.relay("run", gate_task)
    waiting = demo.status(gate_task)
    _expect(waiting["gate"]["state"] == "waiting_on_owner", "the second task to wait for the owner")
    _expect(not waiting["approvals"], "no approval to be recorded")
    _say(f"   $ relay card {gate_task}")
    for line in demo.relay("card", gate_task).splitlines():
        if line.strip("`"):
            _say(f"   | {line}")
    _say("\n   It stays here until someone decides. The demo decides nothing: 0 approvals recorded.")
    verified = demo.relay("verify-chain").strip()
    _say(f"\n4. The record holds together\n   $ relay verify-chain\n   {verified}")


# ---------------------------------------------------------------------------
# A populated workspace for the dashboard
# ---------------------------------------------------------------------------

def _play(demo: Workspace, task: dict) -> None:
    """Take one task as far as its script goes."""
    if task.get("live"):
        demo.new_task(task, "--start")
        return
    # A role that ends with no report, and tests that keep failing, end these commands with 1.
    demo.new_task(task, "--start", "--auto", may_fail=True)
    demo.relay("run", task["id"], may_fail=True)
    for then in task.get("then", ()):
        if then == "abort":
            demo.relay("abort", task["id"])
            continue
        gate, step = (lambda status: (status["gate"], status["latest_step"]))(demo.status(task["id"]))
        demo.relay("decide", task["id"], then, "--step", str(step["step"]), "--gate", gate["kind"])
        demo.relay("run", task["id"], may_fail=True)


def fill(demo: Workspace) -> None:
    """Four projects and eleven tasks, each played to where its script ends."""
    for name in PROJECTS:
        demo.add_project(name)
    by_repo = [[task for task in ALL_TASKS if task["repo"] == name] for name in PROJECTS]

    def play_all(tasks: list[dict]) -> None:
        for task in tasks:
            _play(demo, task)
    with ThreadPoolExecutor(max_workers=len(PROJECTS)) as pool:
        for finished in [pool.submit(play_all, tasks) for tasks in by_repo]:
            finished.result()


def start_live_roles(demo: Workspace) -> list[subprocess.Popen]:
    """Start the tasks that should be seen running. The caller stops them."""
    return [subprocess.Popen([sys.executable, str(ORCHESTRATOR / "relay.py"), "run", task["id"]], env=demo.env,
                             cwd=demo.root, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            for task in ALL_TASKS if task.get("live")]


def show_dashboard(demo: Workspace, port: int, no_open: bool) -> int:
    _say("Setting up four made-up projects and playing eleven tasks through Relay...")
    fill(demo)
    live = start_live_roles(demo)
    try:
        arguments = ["dashboard", "--port", str(port)] + (["--no-open"] if no_open else [])
        return subprocess.run([sys.executable, str(ORCHESTRATOR / "relay.py"), *arguments],
                              env={**demo.env, "RELAY_DEMO": "1"}, cwd=demo.root).returncode
    except KeyboardInterrupt:
        return 0
    finally:
        for role in live:
            role.terminate()
        for role in live:
            role.wait(timeout=30)


# ---------------------------------------------------------------------------
# The command
# ---------------------------------------------------------------------------

def run_demo(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(prog="relay demo", description="See Relay work in a throwaway project. "
                                     "No AI model, no network, no account.")
    parser.add_argument("--dashboard", action="store_true", help="fill several made-up projects and open the dashboard on them")
    parser.add_argument("--port", type=int, default=0, help="with --dashboard: the port to use (default: a free one)")
    parser.add_argument("--no-open", action="store_true", help="with --dashboard: print the address, do not open a browser")
    parser.add_argument("--keep", action="store_true", help="keep the demo's folder and say where it is")
    args = parser.parse_args(argv)
    if shutil.which("git") is None:
        print("The demo needs git, and git is not on PATH.")
        return 1
    started = time.monotonic()
    root = Path(tempfile.mkdtemp(prefix="relay-demo-")).resolve()
    demo = Workspace(root)
    try:
        demo.prepare()
        if args.dashboard:
            return show_dashboard(demo, args.port, args.no_open)
        walk_through(demo)
        _say(f"\nDone in {time.monotonic() - started:.0f} seconds.")
        _say("\nNext\n  relay demo --dashboard     the same engine with more projects, in your browser"
             "\n  relay init                 set up a project of your own")
        return 0
    except (DemoFailed, subprocess.CalledProcessError) as problem:
        print(f"\nThe demo did not finish: {problem}\nThis is a fault in Relay or its setup. `relay doctor` may say more.")
        return 1
    finally:
        if args.keep:
            print(f"\nThe demo's files are in {root}")
        else:
            shutil.rmtree(root, ignore_errors=True)
