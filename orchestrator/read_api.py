"""The JSON read model: one description of a task, its latest step and its
gate, for every front end. Read-only by construction.
"""

import codecs
import json
from pathlib import Path

import agents
import parallel_gates
import practices
import timing
import arbiter
import arbiter_record
import db
import finding_origin
import project_profile
import registry
import repo_tests
import risk_record
import settings
import sizing
from settings import (
    ARBITER, VALID_VERDICTS, _CLI_CMD, _resolve_repo_path, _sqlite_enabled, get_db_connection,
)
from run_state import _is_agent_artifact, frontmatter_in, load_run_state
from routing import (
    GATE_APPROVAL, GATE_ARBITER_NEEDS_OWNER, GATE_ARBITER_UNREADABLE, GATE_BLOCKED,
    GATE_APPROVAL_OUTDATED, GATE_DEPLOY_APPROVAL, GATE_RETRY_LIMIT, GATE_RISK_UNANSWERED, ROUTE_ADVANCE, ROUTE_COMPLETE,
    ROUTE_COMPLETE_SKIPPING_OPS, ROUTE_RETRY_LIMIT, SEND_BACK_GATE_KINDS, VERDICTS_RELAY_TESTS,
    _deploy_flag, decide_routing, fix_round_summary,
)
from recorded_runs import is_test_command_confirmed, latest_test_run, read_test_runs
from owner_notes import read_owner_notes


# ---------------------------------------------------------------------------
# Read API (JSON)
# ---------------------------------------------------------------------------
# One read model for every front end (Claude Code pane, iTerm2 badges,
# `relay card`): `relay status|list|gate-check --json`. Front ends show what
# these return and compute nothing themselves.
#
# Nothing in this section writes: not to the ledger, not to task folders.
# In particular it never syncs a waiting artifact's verdict into the ledger
# (that is `relay next`'s job); it reports the verdict with recorded=false.
#
# The shapes are a contract (docs/json-api.md, tests/test_read_api.py).
# Adding a key is fine; renaming or removing one, or changing what a value
# means, is a new schema_version. What each version changed is in the
# version table in docs/json-api.md.

JSON_SCHEMA_VERSION = 5

GATE_READY = "ready"                        # `relay next` will move on without the owner
GATE_WAITING_ON_AGENT = "waiting_on_agent"  # the current step has no verdict yet
GATE_WAITING_ON_OWNER = "waiting_on_owner"  # `relay next` would stop for the owner
GATE_CLOSED = "closed"                      # completed or abandoned
# The gate kind of a task blocked because a role ran past its time limit.
# Not routing's: a stopped step never reaches routing.
GATE_TIME_LIMIT = "time_limit"

ERROR_BAD_REQUEST = "bad_request"
ERROR_FORBIDDEN = "forbidden"
ERROR_NOT_FOUND = "not_found"
ERROR_TASK_NOT_FOUND = "task_not_found"
ERROR_LEDGER_UNAVAILABLE = "ledger_unavailable"
ERROR_INTERNAL = "internal_error"
ERROR_REPO_NOT_FOUND = "repo_not_found"


FRONTMATTER_READ_BYTES = 64 * 1024

# What reading a task's events raises when one payload is not JSON
# (ValueError), is nested too deep (RecursionError), or is JSON but not the
# object a reader expects (TypeError, AttributeError). Only a hand-edited
# ledger holds such a row.
_EVENTS_UNREADABLE = (ValueError, RecursionError, TypeError, AttributeError)


class TaskNotFound(LookupError):
    """No task with this id in the ledger (or, on the files backend, on disk)."""


def _frontmatter_or_empty(path: Path) -> dict:
    """An artifact's frontmatter, or {} when it is missing or unreadable.
    Readers must not crash on a half-written artifact, and must not open
    anything but a regular file: opening a named pipe waits for good.

    Only the first FRONTMATTER_READ_BYTES of the file are read. This runs
    for every task on every list, so a huge file in a task folder
    must not cost a huge read. Frontmatter that does not close
    within that much reads as none."""
    if not path.is_file():
        return {}
    try:
        with open(path, "rb") as artifact:
            head = artifact.read(FRONTMATTER_READ_BYTES)
        # final=False: a character cut in two by the cap is not an error.
        text = codecs.getincrementaldecoder("utf-8")().decode(head, final=False)
        # Line ends as Path.read_text() gives them, which this read replaced.
        # frontmatter_in gives {} for frontmatter that is not read.
        return frontmatter_in(text.replace("\r\n", "\n").replace("\r", "\n"))
    except (OSError, UnicodeDecodeError):
        return {}


def _artifact_for_step(task_id: str, step: int) -> str | None:
    """Files backend: the name of the artifact written for a step, if any."""
    task_dir = settings.TASKS_DIR / task_id
    if not task_dir.exists():
        return None
    names = sorted(f.name for f in task_dir.iterdir()
                   if _is_agent_artifact(f) and f.name.startswith(f"{step:02d}-"))
    return names[-1] if names else None


def _step_started(state: dict, step) -> str | None:
    """When a step was dispatched: the timestamp of its history entry."""
    for entry in state.get("history") or []:
        if isinstance(entry, dict) and entry.get("step") == step:
            return _timestamp_or_none(entry.get("timestamp"))
    return None


def _step_artifacts(task_id: str, state: dict, config: dict) -> dict:
    """The file name recorded for each of the task's steps, by step number.
    A name is recorded when the step is dispatched, so the file itself may
    not exist yet."""
    if _sqlite_enabled(config):
        return db.get_step_artifacts(get_db_connection(), task_id)
    steps = [entry.get("step") for entry in state.get("history") or [] if isinstance(entry, dict)]
    return {step: _artifact_for_step(task_id, step) for step in steps if isinstance(step, int)}


def read_latest_step(task_id: str, state: dict, config: dict) -> dict | None:
    """The task's newest step and its verdict, without writing anything.

    `recorded` is False when the verdict is so far only in the artifact file:
    the agent has finished, and `relay next` has not picked it up yet."""
    if _sqlite_enabled(config):
        # No task_dir argument: that is what makes get_latest_step sync
        # the verdict into the ledger, and a reader must not write.
        row = db.get_latest_step(get_db_connection(), task_id)
        if row is None:
            return None
        step, phase, recorded_verdict = row["step"], row["phase"], row["verdict"]
        artifact = row["artifact_filename"]
    else:
        entries = [entry for entry in state.get("history") or [] if isinstance(entry, dict)]
        if not entries:
            return None
        step, phase = entries[-1].get("step"), entries[-1].get("phase")
        recorded_verdict = entries[-1].get("verdict")
        artifact = _artifact_for_step(task_id, step) if isinstance(step, int) else None

    verdict = recorded_verdict
    if verdict is None and artifact:
        waiting = _frontmatter_or_empty(settings.TASKS_DIR / task_id / artifact).get("verdict")
        if waiting in VALID_VERDICTS.get(phase, []):
            verdict = waiting
    return {
        "step": step,
        "phase": phase,
        "verdict": verdict,
        "recorded": recorded_verdict is not None,
        "started": _step_started(state, step),
        "artifact": artifact,
        "artifact_path": str(settings.TASKS_DIR / task_id / artifact) if artifact else None,
    }


def _gate(state_name: str, reason: str, *, kind: str | None = None,
          next_phase: str | None = None, approve_command: str | None = None,
          send_back_command: str | None = None, send_back_recommended: bool = False,
          fix_rounds: dict | None = None, time_limit: dict | None = None,
          arbiter_ruling: dict | None = None, review_loops: int | None = None,
          reroute: dict | None = None) -> dict:
    """`fix_rounds` says how many fix rounds have run, at a fix_rounds gate
    left standing from before the Arbiter (routing.fix_round_summary);
    `time_limit` describes the stop, where a role's time limit stopped it;
    `arbiter_ruling` is the Arbiter's ruling (every string the Arbiter's
    words), at a gate its step stopped at; `review_loops` is how many ran on
    this plan, where the retry limit stopped a route the Arbiter would have
    taken; `reroute` is the report routed on its introduced findings alone
    (finding_origin.Reroute.as_record; each logged text the role's words).
    Each is there only at its own gate: every other gate reads exactly as it
    did before them."""
    gate = {"state": state_name, "kind": kind, "next_phase": next_phase,
            "reason": reason, "approve_command": approve_command,
            "send_back_command": send_back_command,
            "send_back_recommended": send_back_recommended}
    if fix_rounds:
        gate["fix_rounds"] = fix_rounds
    if time_limit:
        gate["time_limit"] = time_limit
    if arbiter_ruling:
        gate["arbiter"] = arbiter_ruling
    if review_loops is not None:
        gate["review_loops"] = review_loops
    if reroute:
        gate["reroute"] = reroute
    return gate


def _records_for_step(task_id: str, state: dict, latest_step: dict, config: dict) -> dict:
    """What Relay recorded about the latest step that routing reads, as
    `relay next` gathers it: the plan's deploy flag, Relay's test run (for
    an Arbiter step, the run at the report it ruled on), the Arbiter's
    ruling (as Relay recorded it, else its report), the task's newest run, its loop counts, and whether the verdict
    was already recorded by an earlier `relay next`."""
    planned_deploy, arbiter_report = None, None
    # As in cmd_next: the Architect's plan must say whether the task deploys.
    if latest_step["phase"] == "architect" and latest_step["artifact_path"]:
        planned_deploy = _deploy_flag(
            _frontmatter_or_empty(Path(latest_step["artifact_path"])).get("deploy"))
    run_step = latest_step["step"]
    if latest_step["phase"] == ARBITER:
        trigger = arbiter.trigger_of(state.get("history"), latest_step["step"])
        run_step = trigger.step if trigger else None
        # As in cmd_next: the ruling Relay recorded, once it has acted on one.
        arbiter_report = arbiter_record.recorded_report(task_id, latest_step["step"], config)
        if arbiter_report is None and latest_step["artifact_path"]:
            arbiter_report = _frontmatter_or_empty(Path(latest_step["artifact_path"]))
    test_run = latest_test_run(task_id, config, run_step) if run_step is not None else None
    test_runs = read_test_runs(task_id, config)
    # As in cmd_next: what a judging role's report says of the sizing.
    judgment = (risk_record.judgment_for_step(
        task_id, state, latest_step["phase"], latest_step["step"],
        _frontmatter_or_empty(Path(latest_step["artifact_path"])) if latest_step["artifact_path"] else {},
        config) if latest_step["phase"] in sizing.JUDGING_ROLES else None)
    # As in cmd_next: whether the verdict rests only on findings already on
    # the base, read from the recorded reroute once `relay next` has run.
    reroute, origins_not_read = finding_origin.reroute_for_step(
        task_id, latest_step["phase"], latest_step["step"], latest_step["verdict"],
        latest_step["artifact"], latest_step["recorded"], config)
    return {"planned_deploy": planned_deploy, "test_run": test_run, "judgment": judgment,
            "reroute": reroute, "origins_not_read": origins_not_read,
            "test_command_confirmed": is_test_command_confirmed(task_id, config, test_run),
            "arbiter_report": arbiter_report,
            "latest_task_test_run": test_runs[-1] if test_runs else None,
            "loop_counts": arbiter.loop_counts(state.get("history"), test_runs, VERDICTS_RELAY_TESTS),
            "already_routed": latest_step["recorded"],
            # As in cmd_next: a Security pass from beside the Reviewer that still stands.
            "security_stands_at": (parallel_gates.stands_at(task_id, state, config)
                                   if latest_step["phase"] in ("tester", ARBITER) else None),
            "security_report_waiting": (
                latest_step["phase"] == "reviewer" and parallel_gates.waiting_report(
                    task_id, state, latest_step["step"], config) is not None)}


def _decided(state: dict, latest_step: dict, records: dict, config: dict) -> dict:
    reroute = records["reroute"]
    verdict = reroute.routed_as if reroute else latest_step["verdict"]
    decision = decide_routing(state, latest_step["phase"], verdict, config,
                              planned_deploy=records["planned_deploy"],
                              test_run=records["test_run"],
                              test_command_confirmed=records["test_command_confirmed"],
                              sizing=sizing.read_sizing(state["task_id"], config),
                              arbiter_report=records["arbiter_report"],
                              latest_task_test_run=records["latest_task_test_run"],
                              loop_counts=records["loop_counts"],
                              already_routed=records["already_routed"],
                              judgment=records["judgment"], reroute=reroute,
                              origins_not_read=records["origins_not_read"],
                              security_stands_at=records["security_stands_at"],
                              security_report_waiting=records["security_report_waiting"])
    return {"decision": decision, "test_run": records["test_run"], "latest_step": latest_step,
            "loop_counts": records["loop_counts"]}


def _paused_gate() -> dict:
    return _gate(GATE_WAITING_ON_OWNER, kind=GATE_BLOCKED,
                 reason="Task is paused; the owner decides how to continue.")


def _time_limit_stop_of(task_id: str, latest_step: dict, config: dict) -> dict | None:
    """The time-limit stop recorded for the latest step, if there is one
    and it can be read."""
    try:
        stops = agents.read_time_limit_stops(task_id, config)
    except _EVENTS_UNREADABLE:
        return None
    return next((stop for stop in reversed(stops) if stop["step"] == latest_step["step"]), None)


def _time_limit_gate(stop: dict, latest_step: dict) -> dict:
    """The gate of a task a role's time limit stopped. Whatever report the
    role left is named but never read: nothing is routed on it."""
    left = latest_step.get("artifact_path")
    report_left = bool(left) and Path(left).is_file() and not Path(left).is_symlink()
    phase = stop["phase"]
    return _gate(GATE_WAITING_ON_OWNER, kind=GATE_TIME_LIMIT, next_phase=phase,
                 reason=(f"The {agents.AGENT_NAMES.get(phase, str(phase).capitalize())} role ran "
                         f"past its {agents.limit_in_words(stop['limit_seconds'])} limit and "
                         f"was stopped."),
                 time_limit={"phase": phase, "step": stop["step"],
                             "limit_seconds": stop["limit_seconds"],
                             "ran_seconds": stop["ran_seconds"], "report_left": report_left,
                             "report": latest_step.get("artifact") if report_left else None})


def read_gate(task_id: str, state: dict, latest_step: dict | None, config: dict) -> dict:
    """Where the task stands: can it move on, and if not, who is it waiting on?

    Uses decide_routing(), the same decision `relay next` acts on, and like
    `relay next` it never treats a blocked task as ready. A blocked task is
    one a role's time limit stopped (a `time_limit` gate, read before any
    verdict), one the limit on automatic rounds stopped (a `retry_limit`
    gate, as it was before `relay next` stopped it) or, failing that, a
    paused one."""
    status = state.get("status")
    if status in ("completed", "abandoned"):
        return _gate(GATE_CLOSED, f"Task is {status}.")
    if status == "blocked" and latest_step:
        stop = _time_limit_stop_of(task_id, latest_step, config)
        if stop:
            return _time_limit_gate(stop, latest_step)
    if latest_step and latest_step["phase"] == ARBITER and latest_step["verdict"] is None:
        unreadable = _unreadable_arbiter_gate(task_id, latest_step, config)
        if unreadable:
            return unreadable
    # `relay next` refuses a blocked task too: the owner has to act.
    if latest_step is None or latest_step["verdict"] is None:
        if status == "blocked":
            return _paused_gate()
        phase = latest_step["phase"] if latest_step else state.get("current_phase")
        return _gate(GATE_WAITING_ON_AGENT, f"No verdict from {phase} yet.")

    try:
        records = _records_for_step(task_id, state, latest_step, config)
    except _EVENTS_UNREADABLE:
        # A blocked task read as blocked before its events were ever looked
        # at. It still does when one of them cannot be read, so that event
        # cannot fail the list for every other task.
        if status != "blocked":
            raise
        return _paused_gate()
    return _gate_for_decision(task_id, state, _decided(state, latest_step, records, config), config)


def _unreadable_arbiter_gate(task_id: str, latest_step: dict, config: dict) -> dict | None:
    """The gate of an Arbiter step with no verdict that `relay next` has
    looked at and found unreadable (an arbiter_unreadable event for the
    step). None before it has looked: until then the Arbiter may still be
    running, so the step reads as waiting on it."""
    try:
        rulings = arbiter_record.read_rulings(task_id, config)
    except _EVENTS_UNREADABLE:
        return None
    problem = next((ruling["problem"] for ruling in reversed(rulings)
                    if ruling["step"] == latest_step["step"] and ruling["problem"]), None)
    if problem is None:
        return None
    return _gate(GATE_WAITING_ON_OWNER, f"Relay could not act on the Arbiter's decision: {problem}",
                 kind=GATE_ARBITER_UNREADABLE, send_back_command=f"{_CLI_CMD} send-back {task_id}",
                 arbiter_ruling=_arbiter_details(latest_step, None, problem=problem))


def _arbiter_details(latest_step: dict, decision, problem: str | None = None) -> dict:
    """The gate's `arbiter` key: the Arbiter's ruling as Relay read it.
    Every string in `reason`, the lists, `question` and the choices'
    `says` is the Arbiter's words, untrusted role text."""
    ruling = decision.ruling if decision else None
    trigger = decision.trigger if decision else None
    return {"step": latest_step["step"], "report": latest_step["artifact"],
            "situation": trigger.situation if trigger else None,
            "decision": ruling.decision if ruling else None,
            "reason": ruling.reason if ruling else None,
            "replan_to": ruling.replan_to if ruling else None,
            "fix": list(ruling.fix) if ruling else [],
            "do_not_reopen": list(ruling.do_not_reopen) if ruling else [],
            "follow_ups": list(ruling.follow_ups) if ruling else [],
            "known_flaws": list(ruling.known_flaws) if ruling else [],
            "question": ruling.question if ruling else None,
            "choices": [{"name": choice.name, "says": choice.says, "does": choice.action,
                         "phase": choice.phase} for choice in (ruling.choices if ruling else ())],
            "recommends": decision.recommends if decision else None,
            "needs_owner_because": list(decision.needs_owner_because) if decision else [],
            "problem": problem if problem is not None else (decision.arbiter_problem if decision else None)}


def reaches_a_release(decision) -> bool:
    """Whether what routing decided closes the task or reaches Ops, where a sign-off must be for
    the commit the checkout holds."""
    return (decision.outcome in (ROUTE_COMPLETE, ROUTE_COMPLETE_SKIPPING_OPS) or
            decision.next_phase in ("ops", "done") or decision.gate_kind == GATE_DEPLOY_APPROVAL)


def _outdated_approval(task_id: str, decision, config: dict) -> str | None:
    """What `relay next` would refuse with here (commands._stale_approval), read only."""
    if not _sqlite_enabled(config) or not reaches_a_release(decision):
        return None
    return db.outdated_approval(get_db_connection(), task_id)


def _gate_for_decision(task_id: str, state: dict, decided: dict, config: dict) -> dict:
    decision = decided["decision"]
    if state.get("status") == "blocked" and decision.outcome != ROUTE_RETRY_LIMIT:
        return _paused_gate()
    outdated = _outdated_approval(task_id, decision, config)
    if outdated:
        return _gate(GATE_WAITING_ON_OWNER, outdated, kind=GATE_APPROVAL_OUTDATED,
                     next_phase=decision.next_phase or "done",
                     approve_command=f"{_CLI_CMD} approve {task_id}",
                     send_back_command=f"{_CLI_CMD} send-back {task_id}")
    reroute = decision.reroute.as_record() if decision.reroute else None
    if decision.outcome in (ROUTE_COMPLETE, ROUTE_COMPLETE_SKIPPING_OPS):
        return _gate(GATE_READY, decision.reason, next_phase="done", reroute=reroute)
    if decision.outcome == ROUTE_ADVANCE:
        return _gate(GATE_READY, decision.reason, next_phase=decision.next_phase, reroute=reroute)

    approve_command = None
    send_back_command = None
    if decision.gate_kind in (GATE_APPROVAL, GATE_RISK_UNANSWERED):
        approve_command = f"{_CLI_CMD} override {task_id} {decision.next_phase}"
    elif decision.gate_kind == GATE_DEPLOY_APPROVAL:
        approve_command = f"{_CLI_CMD} override {task_id} done"
    elif decision.gate_kind == GATE_ARBITER_NEEDS_OWNER and decision.next_phase:
        approve_command = f"{_CLI_CMD} override {task_id} {decision.next_phase}"
    if decision.gate_kind in SEND_BACK_GATE_KINDS:
        send_back_command = f"{_CLI_CMD} send-back {task_id}"
    fix_rounds = fix_round_summary(state) if decision.lists_fix_rounds else None
    has_ruling = decision.ruling is not None or decision.arbiter_problem is not None
    gate = _gate(GATE_WAITING_ON_OWNER, decision.reason, kind=decision.gate_kind,
                 next_phase=decision.next_phase, approve_command=approve_command,
                 send_back_command=send_back_command,
                 send_back_recommended=decision.send_back_recommended,
                 fix_rounds=fix_rounds,
                 arbiter_ruling=_arbiter_details(decided["latest_step"], decision) if has_ruling else None,
                 review_loops=(decided["loop_counts"].review_loops_since_replan
                               if decision.lists_review_loops else None),
                 reroute=reroute)
    if approve_command:
        logged = finding_origin.clean_pass_follow_ups_at_gate(task_id, decided["latest_step"], config)
        if logged:
            gate["pre_existing_follow_ups"] = logged
    return gate


def read_approvals(task_id: str, config: dict) -> list[dict]:
    """Owner approvals recorded in the ledger, oldest first. The files
    backend keeps no approval record, so it always reports none."""
    if not _sqlite_enabled(config):
        return []
    approvals = []
    for event in db.get_events(get_db_connection(), task_id):
        if event["event_type"] != db.EVENT_APPROVAL:
            continue
        payload = event.get("payload") or {}
        approvals.append({"phase": event["phase"], "next_phase": payload.get("next_phase"),
                          "method": payload.get("method"), "note": payload.get("note"),
                          "timestamp": event["timestamp"], "commit": None, "actor": None,
                          "agent_session": payload.get("agent_session"), "via": payload.get("via"),
                          "provenance": provenance_of(payload)})
    for approval, identity in zip(approvals, db.approval_identities(get_db_connection(), task_id)):
        approval.update(identity)
    return approvals


def ended_roles(config: dict, task_id: str | None = None) -> dict[tuple[str, int], dict]:
    """Each step whose role is known to have ended and was not started again
    since, as (task, step): {at, stopped}. `stopped` is true when `relay stop` ended it."""
    if not _sqlite_enabled(config):
        return {}
    where, values = ("AND task_id = ?", (task_id,)) if task_id else ("", ())
    last: dict[tuple[str, int], dict | None] = {}
    for row in get_db_connection().execute(
            f"SELECT task_id, step, event_type, payload, timestamp FROM events WHERE event_type IN (?, ?) {where} "
            f"ORDER BY id", (db.EVENT_ROLE_ENDED, db.EVENT_STEP_RESUMED, *values)):
        ended = row[2] == db.EVENT_ROLE_ENDED
        # `relay stop` writes the last of the two events a stopped role leaves.
        last[(row[0], row[1])] = {"at": row[4], "stopped": '"stopped": true' in (row[3] or "")} if ended else None
    return {key: found for key, found in last.items() if found}


# Who recorded an approval, as far as Relay can tell. None of them says that
# Relay verified a person: it has no way to (docs/security.md).
RECORDED_BY_AGENT = "agent_session"  # an agent tool's shell ran the command
RECORDED_UNVERIFIED = "unverified"   # no agent session was seen, or it was recorded before Relay looked


def provenance_of(payload: dict) -> str:
    return RECORDED_BY_AGENT if payload.get("agent_session") else RECORDED_UNVERIFIED


def read_interruptions(task_id: str, config: dict) -> list[dict]:
    """Times the machine slept while one of the task's steps was open,
    oldest first. The files backend keeps no events, so it has none."""
    if not _sqlite_enabled(config):
        return []
    return [{"phase": event["phase"], "step": event["step"], "noticed": event["timestamp"],
             **(event.get("payload") or {})}
            for event in db.get_events(get_db_connection(), task_id)
            if event["event_type"] == db.EVENT_SLEPT_DURING_STEP]


def _task_summary(task_id: str, state: dict) -> dict:
    return {
        "task_id": state.get("task_id", task_id),
        "repo": state.get("repo"),
        "status": state.get("status"),
        "current_phase": state.get("current_phase"),
        "deploy_intent": bool(state.get("deploy_intent")),
        "created": _timestamp_or_none(state.get("created")),
        "updated": _timestamp_or_none(state.get("updated")),
    }


def _timestamp_or_none(value) -> str | None:
    """Timestamps as text. Old run.yaml files hold some as YAML datetimes."""
    return None if value is None else str(value)


def _envelope(schema: str, body: dict) -> dict:
    return {"schema": schema, "schema_version": JSON_SCHEMA_VERSION, "ok": True, **body}


def error_payload(code: str, message: str) -> dict:
    return {"schema": "relay.error", "schema_version": JSON_SCHEMA_VERSION, "ok": False,
            "error": {"code": code, "message": message}}


def _require_state(task_id: str, config: dict) -> dict:
    state = load_run_state(task_id, config)
    if not state:
        raise TaskNotFound(f"No run state for {task_id}.")
    return state


def status_payload(task_id: str, config: dict) -> dict:
    """`relay status <task> --json`: everything known about one task."""
    state = _require_state(task_id, config)
    latest_step = read_latest_step(task_id, state, config)
    artifacts = _step_artifacts(task_id, state, config)
    durations = timing.step_durations(task_id, config)
    history = [{"step": entry.get("step"), "phase": entry.get("phase"),
                "verdict": entry.get("verdict"), "routed_as": entry.get("routed_as"),
                "timestamp": _timestamp_or_none(entry.get("timestamp")),
                "duration_seconds": (durations.get(entry.get("step"))
                                     if isinstance(entry.get("step"), int) else None),
                "artifact": (artifacts.get(entry.get("step"))
                             if isinstance(entry.get("step"), int) else None)}
               for entry in state.get("history") or [] if isinstance(entry, dict)]
    task = _task_summary(task_id, state)
    task.update({"next_step": state.get("next_step"), "worktree_path": state.get("worktree_path"),
                 "branch": state.get("branch"), "base": state.get("base")})
    test_runs = read_test_runs(task_id, config)
    gate = read_gate(task_id, state, latest_step, config)
    if gate["state"] == GATE_WAITING_ON_OWNER and gate["kind"] != GATE_APPROVAL_OUTDATED and _sqlite_enabled(config):
        # Some answers here may close the task, and closing is refused until this is settled.
        outdated = db.outdated_approval(get_db_connection(), task_id)
        if outdated:
            gate["outdated_approval"] = outdated
    return _envelope("relay.status", {
        "task": task,
        "retries": dict(state.get("retries") or {}),
        "max_retries": config.get("max_retries", 3),
        "history": history,
        "latest_step": latest_step,
        "gate": gate,
        "approvals": read_approvals(task_id, config),
        "test_runs": test_runs,
        "interruptions": read_interruptions(task_id, config),
        "time_limit_stops": agents.read_time_limit_stops(task_id, config),
        "phase_seconds": timing.seconds_by_phase(state.get("history"), durations),
        "parallel_gates": parallel_gates.read(task_id, config),
        "owner_notes": read_owner_notes(task_id, config),
        "builder_steps": _builder_steps(state, test_runs),
        "arbiter_rulings": arbiter_record.read_rulings(task_id, config),
        "follow_ups": arbiter_record.read_follow_ups(task_id, config),
        "reroutes": finding_origin.read_reroutes(task_id, config),
        "sizing": _sizing_now(task_id, config),
        "sizing_history": sizing.read_sizing_history(task_id, config),
        "risk_hint": risk_record.latest_risk_hint(task_id, config),
        "sizing_judgments": risk_record.read_sizing_judgments(task_id, config),
    })


def _sizing_now(task_id: str, config: dict) -> dict:
    current = sizing.read_sizing(task_id, config)
    return {"size": current.size, "risky": current.risky, "deploy": current.deploy,
            "note": current.note}


def _builder_steps(state: dict, test_runs: list[dict]) -> dict:
    """The task's Builder steps by cause (arbiter.loop_counts), for the
    task and since the latest re-plan, with each step's cause."""
    counts = arbiter.loop_counts(state.get("history"), test_runs, VERDICTS_RELAY_TESTS)
    return {"replan_step": counts.replan_step,
            "review_loops_since_replan": counts.review_loops_since_replan,
            "task": counts.by_cause(False), "since_replan": counts.by_cause(True),
            "steps": [{"step": builder.step, "cause": builder.cause, "role": builder.role,
                       "started_by": builder.started_by} for builder in counts.steps]}


def gate_check_payload(task_id: str, config: dict) -> dict:
    """`relay gate-check <task> --json`: is this task waiting, and on whom?"""
    state = _require_state(task_id, config)
    latest_step = read_latest_step(task_id, state, config)
    return _envelope("relay.gate-check", {
        "task_id": state.get("task_id", task_id),
        "status": state.get("status"),
        "current_phase": state.get("current_phase"),
        "latest_step": latest_step,
        "gate": read_gate(task_id, state, latest_step, config),
        "approvals": read_approvals(task_id, config),
    })


def _all_task_states(config: dict) -> list[tuple[str, dict]]:
    if _sqlite_enabled(config):
        return [(state["task_id"], state) for state in db.list_tasks(get_db_connection())]
    if not settings.TASKS_DIR.exists():
        return []
    task_ids = sorted(d.name for d in settings.TASKS_DIR.iterdir() if d.is_dir() and (d / "run.yaml").exists())
    states = [(task_id, load_run_state(task_id, config)) for task_id in task_ids]
    return [(task_id, state) for task_id, state in states if state]


def _latest_step_in_brief(latest_step: dict | None) -> dict | None:
    """A list row says which step is newest and since when, not where its file is."""
    if latest_step is None:
        return None
    return {key: latest_step[key] for key in ("step", "phase", "verdict", "started")}


def list_payload(config: dict) -> dict:
    """`relay list --json`: every task, with its gate in brief."""
    tasks = []
    for task_id, state in _all_task_states(config):
        latest_step = read_latest_step(task_id, state, config)
        gate = read_gate(task_id, state, latest_step, config)
        stopped = gate["kind"] == GATE_RETRY_LIMIT
        tasks.append({**_task_summary(task_id, state),
                      "gate_state": gate["state"], "gate_kind": gate["kind"],
                      "automatic_rounds": ((state.get("retries") or {}).get(gate["next_phase"], 0)
                                           if stopped else None),
                      "fix_rounds": gate["fix_rounds"]["count"] if "fix_rounds" in gate else None,
                      "time_limit": gate.get("time_limit"),
                      "latest_step": _latest_step_in_brief(latest_step)})
    return _envelope("relay.list", {"tasks": tasks, "test_setups": _test_setups()})


def _test_setups() -> list[dict] | None:
    """Each registered repo's test setup; None when the registry cannot be read."""
    try:
        return [{"repo": setup.alias, "state": setup.state, "words": setup.words, "fix": setup.fix}
                for setup in repo_tests.every_setup()]
    except registry.RegistryError:
        return None


def print_json(payload: dict) -> None:
    # default=str: an old run.yaml can hold values JSON has no type for
    # (YAML dates); print them as text rather than fail.
    print(json.dumps(payload, indent=2, default=str))


class RepoNotFound(LookupError):
    """Neither a registered repo alias nor a folder on disk."""


def _repo_path_for(alias_or_path: str) -> Path:
    """A registered alias wins; otherwise the argument is taken as a folder."""
    registered = _resolve_repo_path(alias_or_path)
    if registered:
        return registered
    folder = Path(alias_or_path).expanduser()
    if folder.is_dir():
        return folder
    raise RepoNotFound(f"'{alias_or_path}' is not a registered repo alias or a folder.")


def profile_payload(alias_or_path: str) -> dict:
    """`relay profile <repo> --json`: the repo's project profile and every
    problem found in it. A missing or invalid profile is still an answer
    (ok is true, valid is false); only an unknown repo is an error."""
    repo_path = _repo_path_for(alias_or_path)
    report = project_profile.load_profile(repo_path)
    used, problems = practices.read(repo_path, "HEAD")
    return _envelope("relay.profile", {
        # As committed in this checkout. A task reads them at its base commit.
        "practices": {"used": [practice.path for practice in used], "problems": problems},
        "repo": alias_or_path,
        "repo_path": str(repo_path),
        "profile_path": str(report.path),
        "found": report.found,
        "valid": report.valid,
        "errors": report.errors,
        "warnings": report.warnings,
        "profile": report.profile,
    })
