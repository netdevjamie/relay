"""`relay resume` starts the open step's role again. `relay run` goes on
from wherever the task stands until it needs the owner.

A role can end without a report: the terminal closed, the machine
restarted, Claude Code stopped. The step is still open and nothing was
decided, so the same role is handed the same prompt. That is not an
approval and not a new step, and it is recorded as neither.
"""

import os
import signal
import time
from pathlib import Path

import agents
import awake
import base_trust
import commands
import db
import doctor
import read_api
import running
import settings
from read_api import GATE_CLOSED, GATE_WAITING_ON_AGENT, GATE_WAITING_ON_OWNER, TaskNotFound, read_latest_step
from run_state import load_run_state
from settings import _CLI_CMD, _resolve_repo_path, _sqlite_enabled, _task_cwd, get_db_connection

# Routing has its own limits on rounds. This one only means a fault in Relay
# can never start roles for ever.
MOST_STEPS_IN_ONE_RUN = 60
MOST_SECONDS_TO_STOP = 30


def _refusal(task_id: str, state: dict | None, step: dict | None) -> str | None:
    """Why the open step cannot be started again, or None when it can."""
    if not state:
        return f"No run state for {task_id}. Start it with '{_CLI_CMD} start'."
    if state.get("status") in ("completed", "abandoned"):
        return f"Task {task_id} is {state['status']}. There is nothing to resume."
    if state.get("status") == "blocked":
        return (f"Task {task_id} is stopped and waits for your decision. "
                f"See the choices with '{_CLI_CMD} card {task_id}'.")
    if step is None:
        return f"Task {task_id} has no step yet."
    if step["verdict"] is not None:
        return (f"Step {step['step']} ({step['phase']}) already has its report. "
                f"Run '{_CLI_CMD} next {task_id}'.")
    checkout = _task_cwd(state)
    if checkout and not Path(checkout).is_dir():
        restore = doctor.restore_checkout(_resolve_repo_path(state.get("repo")), checkout, state.get("branch"))
        end = f"end the task with '{_CLI_CMD} abort {task_id}'."
        if restore is None:
            return (f"The task's checkout is gone: {checkout}\n"
                    f"  Its branch '{state.get('branch')}' is not in the repository either. Its reports are kept; {end}")
        return (f"The task's checkout is gone: {checkout}\n"
                f"  Its committed work is still on branch '{state.get('branch')}'. Put the checkout back with\n"
                f"    {restore}\n  or {end}")
    return None


def cmd_resume(task_id: str, config: dict, auto: bool) -> int:
    """Hand the open step to its role again, with the prompt it was given.
    Returns the exit code."""
    state = load_run_state(task_id, config)
    step = read_latest_step(task_id, state, config) if state else None
    refusal = _refusal(task_id, state, step)
    if refusal:
        print(f"Not resumed: {refusal}")
        return 1
    base_refusal = base_trust.check_before_step(task_id, state, config)
    if base_refusal is not None:
        return base_refusal
    phase, number = step["phase"], step["step"]
    prompt = agents.kept_prompt(task_id, number)
    if prompt is None:
        print(f"Not resumed: the prompt of step {number} was not kept (it was handed out by an "
              f"older Relay, or the file is gone).")
        print(f"  '{_CLI_CMD} override {task_id} {phase}' hands {phase} a new step instead.")
        return 1
    if _sqlite_enabled(config):
        db.record_step_resumed(get_db_connection(), task_id, phase=phase, step=number, auto=auto)
    print(f"Resuming step {number} ({phase}) of {task_id}. Same step, same prompt.")
    return agents.invoke_agent(phase, task_id, prompt, config, auto, cwd=_task_cwd(state), step=number)


def cmd_stop(task_id: str, config: dict) -> int:
    """End the role Relay is running for this task. The step stays open and
    nothing is decided: `relay run` hands the same step out again."""
    state = load_run_state(task_id, config)
    if not state:
        raise TaskNotFound(f"No run state for {task_id}.")
    found = [process for process in running.alive_processes(settings.RELAY_HOME)
             if process.task == task_id and process.pid != os.getpid()]
    if not found:
        print(f"Nothing to stop: no relay command is running a role for {task_id}. "
              f"A role in a terminal of its own is stopped there.")
        return 1
    for process in found:
        # Relay's own handler for this signal ends the role and all it started (agents.py).
        os.kill(process.pid, signal.SIGTERM)
    until = time.monotonic() + MOST_SECONDS_TO_STOP
    while any(process.pid in {alive.pid for alive in running.alive_processes(settings.RELAY_HOME)}
              for process in found):
        if time.monotonic() > until:
            print(f"Asked to stop, but still running after {MOST_SECONDS_TO_STOP} seconds: "
                  f"process {', '.join(str(process.pid) for process in found)}.")
            return 1
        time.sleep(0.1)
    step = read_latest_step(task_id, load_run_state(task_id, config), config)
    if step and step["verdict"] is not None:
        print(f"Stopped while Relay was checking the work. Nothing was decided. "
              f"'{_CLI_CMD} run {task_id}' goes on from the report that is in.")
        awake.release(settings.TASKS_DIR / task_id)
        return 0
    awake.release(settings.TASKS_DIR / task_id)
    if step and _sqlite_enabled(config):
        db.record_role_ended(get_db_connection(), task_id, phase=step["phase"], step=step["step"],
                             exit_code=-signal.SIGTERM, ran_seconds=0, stopped=True)
    if (load_run_state(task_id, config) or {}).get("status") != "in_progress":
        print("Stopped. The task is not open, so there is nothing to go on with.")
        return 0
    print(f"Stopped. Nothing was decided. '{_CLI_CMD} run {task_id}' hands out the same step again.")
    return 0


def _step_without_a_report(task_id: str, config: dict) -> dict | None:
    """The open step, when the role it was handed to is done and left no
    verdict Relay can read. None when there is none."""
    state = load_run_state(task_id, config)
    if not state or state.get("status") != "in_progress":
        return None
    step = read_latest_step(task_id, state, config)
    return step if step and step["verdict"] is None else None


_YOUR_DECISION = ("\nStopped: {task} waits for your decision. "
                  "See it with '{cli} card {task}', or in '{cli} dashboard'.")


def _waits_for_the_owner(task_id: str, config: dict) -> bool:
    state = load_run_state(task_id, config)
    step = read_latest_step(task_id, state, config)
    return bool(step and step["recorded"]
                and read_api.read_gate(task_id, state, step, config)["state"] == GATE_WAITING_ON_OWNER)


def cmd_run(task_id: str, config: dict) -> int:
    """Start each role in turn until the task needs the owner, closes, or a
    role fails. Every step goes through `relay next` or `relay resume`, so
    the checks and the records are theirs. Returns the exit code."""
    for _ in range(MOST_STEPS_IN_ONE_RUN):
        state = load_run_state(task_id, config)
        if not state:
            raise TaskNotFound(f"No run state for {task_id}.")
        step = read_latest_step(task_id, state, config)
        gate = read_api.read_gate(task_id, state, step, config)
        if gate["state"] == GATE_CLOSED:
            print(f"\n{gate['reason']}")
            return 0
        if gate["state"] == GATE_WAITING_ON_AGENT:
            code = cmd_resume(task_id, config, auto=True)
        elif gate["state"] == GATE_WAITING_ON_OWNER and (step is None or step["recorded"]
                                                         or state.get("status") == "blocked"):
            print(_YOUR_DECISION.format(task=task_id, cli=_CLI_CMD))
            return 0
        else:
            code = commands.cmd_next(task_id, True, config)
        left_open = _step_without_a_report(task_id, config)
        if not code and left_open:
            # Handing it out again could go on for ever, and each time costs a role.
            print(f"\nStopped: {left_open['phase']} ended without leaving a report (step {left_open['step']}). "
                  f"Nothing was decided. '{_CLI_CMD} run {task_id}' hands it the same step again.")
            return 1
        if code and _waits_for_the_owner(task_id, config):
            print(_YOUR_DECISION.format(task=task_id, cli=_CLI_CMD))
            return 0
        if code:
            print(f"\nStopped: the last step did not finish.")
            return code
    print(f"\nStopped after {MOST_STEPS_IN_ONE_RUN} steps in one run. '{_CLI_CMD} run {task_id}' goes on.")
    return 1
