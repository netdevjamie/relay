"""Starting a role and waiting for it: each in a process group of its own
with a time limit, several side by side, all stopped on an interrupt.

Relay's own agents.run_role is not used because it takes no environment
and runs one role at a time; the stopping is done the same way (TERM, a
grace period, then KILL for the whole group).
"""

import json
import os
import shutil
import signal
import subprocess
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from pathlib import Path

from prompt_evals import checks, dispatch, workspace as workspaces
from prompt_evals.cases import Case
from prompt_evals.checks import Ended, RunResult

import agents
import report_reader


def _signal_group(group: int, signal_number: int) -> None:
    try:
        os.killpg(group, signal_number)
    except (ProcessLookupError, PermissionError):
        pass  # every process in the group has already gone


class LiveRoles:
    """The roles running now, so an interrupt can stop every one, and the
    count of runs started. Once stopping, no new role is started."""

    def __init__(self):
        self._lock = threading.Lock()
        self._running: set[subprocess.Popen] = set()
        self._workspaces = 0
        self.started = 0
        self.stopping = False

    def next_workspace_number(self) -> int:
        with self._lock:
            self._workspaces += 1
            return self._workspaces

    def run(self, command: list[str], cwd: Path, environment: dict, output_path: Path,
            timeout_seconds: int) -> Ended | None:
        """Run one role to its end or its time limit. None when an
        interrupt came first, so the run was not made or was cut short."""
        with self._lock:
            if self.stopping:
                return None
            self.started += 1
            try:
                with open(output_path, "wb") as output:
                    role = subprocess.Popen(command, cwd=cwd, env=environment, start_new_session=True,
                                            stdin=subprocess.DEVNULL, stdout=output,
                                            stderr=subprocess.STDOUT)
            except OSError:
                return Ended(None)
            self._running.add(role)
        try:
            ended = self._wait(role, timeout_seconds)
        finally:
            # Nothing a role started outlives its run, however it ended.
            _signal_group(role.pid, signal.SIGKILL)
            with self._lock:
                self._running.discard(role)
        return None if self.stopping else ended

    def _wait(self, role: subprocess.Popen, timeout_seconds: int) -> Ended:
        try:
            return Ended(role.wait(timeout=timeout_seconds))
        except subprocess.TimeoutExpired:
            _stop_groups([role])
            return Ended(None, timed_out=True)

    def stop_all(self) -> None:
        with self._lock:
            self.stopping = True
            running = list(self._running)
        _stop_groups(running)


def _stop_groups(roles: list[subprocess.Popen]) -> None:
    """Stop each role's whole process group: TERM, one grace period for
    all of them, then KILL whatever is left, so a child that ignores TERM
    still goes."""
    for role in roles:
        _signal_group(role.pid, signal.SIGTERM)
    deadline = time.monotonic() + agents.STOP_GRACE_SECONDS
    for role in roles:
        try:
            role.wait(timeout=max(0, deadline - time.monotonic()))
        except subprocess.TimeoutExpired:
            pass
    for role in roles:
        _signal_group(role.pid, signal.SIGKILL)
        role.wait()


@dataclass(frozen=True)
class RunSettings:
    """What every run of one invocation shares."""
    role_definition: dict
    model: str | None
    effort: str | None
    timeout_seconds: int
    reports_dir: Path
    work_root: Path


def kept_path(reports_dir: Path, case: Case, number: int, suffix: str) -> Path:
    return reports_dir / f"{case.name}-run-{number}{suffix}"


def run_one(case: Case, number: int, run_settings: RunSettings, live: LiveRoles) -> RunResult | None:
    """One run of one case, start to finish: the workspace, the role, the
    checks. The report, the prompt and what claude printed are kept in the
    reports folder; the workspace is removed. None when an interrupt came
    before the run ended."""
    if live.stopping:
        return None
    workspace = workspaces.build(case, run_settings.work_root, live.next_workspace_number())
    try:
        prompt = dispatch.prompt_for(workspace)
        kept_path(run_settings.reports_dir, case, number, ".prompt.txt").write_text(prompt, encoding="utf-8")
        definition = {dispatch.EVAL_AGENT_NAMES[case.role]: run_settings.role_definition}
        workspace.role_json.write_text(json.dumps(definition), encoding="utf-8")
        command = dispatch.command_for(case.role, prompt, workspace.role_json, run_settings.model,
                                       run_settings.effort, run_settings.timeout_seconds)
        ended = live.run(command, workspace.repo, dispatch.environment_for(workspace),
                         kept_path(run_settings.reports_dir, case, number, ".output.txt"),
                         run_settings.timeout_seconds)
        if ended is None:
            return None
        _keep_the_report(workspace.report_path, kept_path(run_settings.reports_dir, case, number, ".md"))
        return checks.judge(case, number, ended, workspace.report_path, run_settings.timeout_seconds)
    finally:
        workspace.remove()


def _keep_the_report(written: Path, kept: Path) -> None:
    """Copy the report the role wrote, when it is a regular file of a
    size Relay would read."""
    if written.is_symlink() or not written.is_file():
        return
    if written.stat().st_size <= report_reader.MAX_REPORT_BYTES:
        shutil.copyfile(written, kept)


def run_all(jobs: int, selected: list[Case], runs_per_case: int, run, case_finished,
            live: LiveRoles) -> bool:
    """Run every case `runs_per_case` times, `jobs` at a time, in case
    then run order. `run(case, number)` makes one run; `case_finished(case,
    results)` is called for each case in name order, once all of its runs
    and every case before it have ended. On an interrupt every live role
    is stopped, the cases whose runs all ended are still handed on, and
    True is returned. An error from a run stops every live role too, and
    is then raised."""
    handed_on = set()

    def hand_on_if_finished(case: Case, futures: list) -> None:
        results = [future.result() if future.done() and not future.cancelled() else None
                   for future in futures]
        if case.name not in handed_on and all(result is not None for result in results):
            handed_on.add(case.name)
            case_finished(case, results)

    interrupted = False
    with ThreadPoolExecutor(max_workers=jobs) as pool:
        futures = {case.name: [pool.submit(run, case, number)
                               for number in range(1, runs_per_case + 1)]
                   for case in selected}
        try:
            for case in selected:
                for future in futures[case.name]:
                    future.result()
                hand_on_if_finished(case, futures[case.name])
        except BaseException as stopped_by:
            _stop_everything(live, [future for listed in futures.values() for future in listed])
            if not isinstance(stopped_by, KeyboardInterrupt):
                raise
            interrupted = True
    for case in selected:
        hand_on_if_finished(case, futures[case.name])
    return interrupted or live.stopping


def _stop_everything(live: LiveRoles, futures: list) -> None:
    """Stop the live roles and drop the runs not yet started, with a
    second Ctrl-C ignored so it cannot leave a role running."""
    on_main_thread = threading.current_thread() is threading.main_thread()
    previous = signal.signal(signal.SIGINT, signal.SIG_IGN) if on_main_thread else None
    try:
        for future in futures:
            future.cancel()
        live.stop_all()
    finally:
        if on_main_thread:
            signal.signal(signal.SIGINT, previous)
