"""Security run beside the Reviewer under --auto.

On a risky task both roles judge the Builder's commit, and neither changes
it. So when `relay next --auto` starts the Reviewer after a Builder step, it
starts Security at the same time, on the same commit. The ledger still holds
one open step at a time: the Reviewer's. Security writes to a holding file
that is no step yet.

What happens to that report depends on the Reviewer:

- The Reviewer passes and the task would go on to the Tester: the report
  becomes the next step (adopt) and is routed like any Security report, with
  its origin tags, the Arbiter and the gates. A clean pass then goes to the
  Tester, and after the Tester Security does not run again while the branch
  is still at the commit it judged (stands_at).
- The Reviewer sends the work back to the Builder: the report is no step. If
  it holds a high, the Builder is handed it with the Reviewer's.
- Anything else (a gate, the Arbiter, a failed or stopped Security run):
  the report is left where it is and Security runs in its usual place.

A Security report only ever counts for the commit it was written on, with
nothing uncommitted. Everything here needs the SQLite ledger, a risky task
and a recorded checkout; without them nothing is started and the chain runs
one role at a time, as before.
"""

import os
from dataclasses import dataclass
from pathlib import Path

import agents
import arbiter
import db
import evidence
import run_state
import settings
import sizing
from printable import printable
from settings import VALID_VERDICTS, _sqlite_enabled, _task_cwd, get_db_connection

PHASE = "security"
HOLDING_DIR = "parallel"

WHAT_RAN = "ran"                          # the run beside the Reviewer ended
WHAT_ADOPTED = "adopted"                  # its report became a step
WHAT_HANDED_TO_BUILDER = "handed_to_builder"  # its report went to the Builder with the Reviewer's

OUTCOME_FINISHED = "finished"
OUTCOME_TIMED_OUT = "timed_out"
OUTCOME_FAILED = "failed"

# The verdicts of an adopted Security step that let it stand after the Tester.
STANDING_VERDICTS = ("secure", "findings")


def enabled(config: dict) -> bool:
    """On unless Relay's config says `parallel_gates: false`."""
    return config.get("parallel_gates", True) is not False


def holding_name(reviewer_step: int) -> str:
    """The holding file, from the task folder, for the Security run beside
    the Reviewer's step."""
    return f"{HOLDING_DIR}/security-beside-step-{reviewer_step:02d}.md"


def _clean_commit(state: dict) -> tuple[str | None, str | None]:
    """(the commit the task's checkout is on, None), or (None, why it has
    no commit a report can be tied to)."""
    cwd = _task_cwd(state)
    if not cwd:
        return None, "the task has no recorded checkout"
    commit = evidence.head_commit(Path(cwd))
    if not commit:
        return None, "Relay could not read the checkout's commit"
    if evidence.uncommitted_changes(Path(cwd)):
        return None, "the checkout has uncommitted changes"
    return commit, None


def start_check(task_id: str, state: dict, config: dict) -> tuple[str | None, str | None]:
    """(the commit Security would judge beside the Reviewer, None) when it
    can be started, else (None, why not). The reason is None where there is
    nothing to say: the feature is off, the ledger is not SQLite, or the
    task is not risky and has no Security step at all."""
    if not _sqlite_enabled(config) or not enabled(config):
        return None, None
    if not sizing.read_sizing(task_id, config).risky:
        return None, None
    return _clean_commit(state)


def beside_words(commit: str) -> str:
    """What Security is told when it runs beside the Reviewer."""
    return (f"\n\nRelay started you at the same time as the Reviewer, on commit {commit}. "
            "The Reviewer's report on this build is not written yet and the Tester has not run "
            "on it: do not wait for either. Judge the branch as it stands at that commit, and "
            "change no file but your report.")


def builder_words(report: Path) -> str:
    """What the Builder is told when it is handed the report with the
    Reviewer's."""
    return (f"\n\nSecurity ran on the same commit as the Reviewer and its report holds a high: "
            f"{report}\nIt is not a recorded step, and Security runs again on your fix. Fix its "
            "high findings tagged `introduced` or `uncertain` in this round too.")


@dataclass(frozen=True)
class Report:
    """A finished Security report from a run beside the Reviewer, still in
    its holding file, on the commit the checkout is on now."""
    path: Path
    verdict: str
    commit: str
    beside_step: int
    duration_seconds: int | None


def read(task_id: str, config: dict) -> list[dict]:
    """Every parallel-gate record of the task, oldest first: the payload
    with the time it was written. The files backend keeps none."""
    if not _sqlite_enabled(config):
        return []
    return [{**event["payload"], "recorded_at": event["timestamp"]}
            for event in db.get_events(get_db_connection(), task_id)
            if event["event_type"] == db.EVENT_PARALLEL_GATE and isinstance(event.get("payload"), dict)]


def _record(task_id: str, payload: dict) -> None:
    db.record_event(get_db_connection(), task_id, db.EVENT_PARALLEL_GATE, payload)


def _verdict_in(path: Path) -> str | None:
    """The Security verdict in the holding file, or None when the file is
    missing, unreadable or holds no verdict Security can give."""
    text = db.report_text(path)
    if text is None:
        return None
    try:
        verdict = run_state.frontmatter_in(text).get("verdict")
    except ValueError:
        return None
    return verdict if verdict in VALID_VERDICTS.get(PHASE, []) else None


def prepare_holding_file(task_id: str, reviewer_step: int) -> Path:
    """An empty place for the report: the holding folder made, and any
    file a stopped earlier run left under the same name removed."""
    path = settings.TASKS_DIR / task_id / holding_name(reviewer_step)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.unlink(missing_ok=True)
    return path


def record_ran(task_id: str, reviewer_step: int, commit: str,
               alongside: "agents.AlongsideRun") -> dict:
    """Record how the Security run beside the Reviewer's step ended, and
    return the record. A run that ended with no verdict Relay can read is
    recorded as failed."""
    run = alongside.run
    path = settings.TASKS_DIR / task_id / holding_name(reviewer_step)
    verdict = _verdict_in(path) if not run.timed_out and run.returncode == 0 else None
    if run.timed_out:
        outcome = OUTCOME_TIMED_OUT
    else:
        outcome = OUTCOME_FINISHED if verdict else OUTCOME_FAILED
    payload = {"what": WHAT_RAN, "phase": PHASE, "beside_step": reviewer_step, "commit": commit,
               "report": holding_name(reviewer_step), "outcome": outcome, "verdict": verdict,
               "exit_code": run.returncode, "duration_seconds": run.ran_seconds,
               "limit_seconds": alongside.limit_seconds, "limit_source": alongside.limit_source}
    _record(task_id, payload)
    return payload


def ran_lines(record: dict) -> list[str]:
    """What Relay says once the Security run beside the Reviewer has ended."""
    if record["outcome"] == OUTCOME_FINISHED:
        return [f"Security finished beside the Reviewer in {record['duration_seconds']} s "
                f"({printable(record['verdict'])}). Relay reads its report once the Reviewer's "
                "is routed."]
    if record["outcome"] == OUTCOME_TIMED_OUT:
        return ["Security, started beside the Reviewer, ran past its time limit and was stopped.",
                agents.time_limit_diagnosis(PHASE, record["duration_seconds"],
                                            record["limit_seconds"], record["limit_source"]),
                "The task is not stopped: Security runs in its usual place."]
    if record["exit_code"] not in (0, None):
        why = f"claude exited with code {record['exit_code']}"
    else:
        why = "it left no report with a verdict Relay can read"
    return [f"Security, started beside the Reviewer, did not finish: {why}.",
            "The task is not stopped: Security runs in its usual place."]


def waiting_report(task_id: str, state: dict, reviewer_step: int | None,
                   config: dict) -> Report | None:
    """The finished Security report from the run beside `reviewer_step`,
    when Relay may still use it: the run finished with a verdict, nothing
    was done with its report yet, the file still holds that verdict, and
    the checkout is on the commit it judged with nothing uncommitted."""
    if reviewer_step is None or not _sqlite_enabled(config) or not enabled(config):
        return None
    records = [record for record in read(task_id, config)
               if record.get("beside_step") == reviewer_step]
    ran = [record for record in records if record.get("what") == WHAT_RAN]
    if not ran or len(records) != len(ran) or ran[-1].get("outcome") != OUTCOME_FINISHED:
        return None
    path = settings.TASKS_DIR / task_id / holding_name(reviewer_step)
    verdict = _verdict_in(path)
    if verdict is None or verdict != ran[-1].get("verdict"):
        return None
    commit, _ = _clean_commit(state)
    if commit is None or commit != ran[-1].get("commit"):
        return None
    duration = ran[-1].get("duration_seconds")
    return Report(path, verdict, commit, reviewer_step,
                  duration if isinstance(duration, int) and not isinstance(duration, bool) else None)


def adopt(task_id: str, state: dict, report: Report, config: dict) -> tuple[int, str]:
    """Make the waiting report the task's next step: move it to the name a
    Security step at that number has, record the step as dispatched, and
    record the adoption. Returns (the step, the report's file name). The
    verdict is read by the `relay next` that follows, as for any step."""
    task_dir = settings.TASKS_DIR / task_id
    with run_state.ledger_writes(task_id, config):
        step = run_state.get_next_step(task_id, config)
        name = agents.artifact_name(PHASE, step, state)
        os.replace(report.path, task_dir / name)
        try:
            run_state.dispatch_step(task_id, state, PHASE, step, name, config)
            run_state.save_run_state(task_id, state, config)
            _record(task_id, {"what": WHAT_ADOPTED, "phase": PHASE, "step": step,
                              "beside_step": report.beside_step, "commit": report.commit,
                              "report": name, "duration_seconds": report.duration_seconds})
        except BaseException:
            os.replace(task_dir / name, report.path)
            raise
    return step, name


def record_handed_to_builder(task_id: str, report: Report) -> None:
    _record(task_id, {"what": WHAT_HANDED_TO_BUILDER, "phase": PHASE,
                      "beside_step": report.beside_step, "commit": report.commit,
                      "report": holding_name(report.beside_step), "verdict": report.verdict})


def adopted_steps(task_id: str, config: dict) -> dict[int, dict]:
    """The adoption record of each Security step that came from a run
    beside the Reviewer, by step."""
    return {record["step"]: record for record in read(task_id, config)
            if record.get("what") == WHAT_ADOPTED and isinstance(record.get("step"), int)}


def stands_at(task_id: str, state: dict, config: dict) -> int | None:
    """The step of the Security report that still stands for the branch as
    it is: the latest Security step since the latest Builder step came from
    a run beside the Reviewer, it was routed as a pass (clean, or with
    findings the Arbiter or the owner moved past), and the checkout is
    still on the commit it judged with nothing uncommitted. None otherwise,
    and Security runs after the Tester as it always has."""
    if not _sqlite_enabled(config) or not enabled(config):
        return None
    entries = [entry for entry in state.get("history") or [] if isinstance(entry, dict)]
    last_build = max((index for index, entry in enumerate(entries)
                      if entry.get("phase") == "builder"), default=-1)
    reports = [entry for entry in entries[last_build + 1:]
               if entry.get("phase") == PHASE and entry.get("verdict")]
    if not reports or arbiter.routed_verdict(reports[-1]) not in STANDING_VERDICTS:
        return None
    adopted = adopted_steps(task_id, config).get(reports[-1].get("step"))
    if adopted is None:
        return None
    commit, _ = _clean_commit(state)
    return adopted["step"] if commit is not None and commit == adopted.get("commit") else None


def status_lines(task_id: str, config: dict) -> list[str]:
    """One line per record, for `relay status`."""
    lines = []
    for record in read(task_id, config):
        commit = printable(str(record.get("commit") or "?"))[:12]
        beside = record.get("beside_step")
        if record.get("what") == WHAT_RAN:
            took = record.get("duration_seconds")
            outcome = str(record.get("outcome")).replace("_", " ")
            in_seconds = f" in {took} s" if isinstance(took, int) else ""
            verdict = f", {printable(record['verdict'])}" if record.get("verdict") else ""
            lines.append(f"beside step {beside} (reviewer), on {commit}: Security "
                         f"{outcome}{in_seconds}{verdict}")
        elif record.get("what") == WHAT_ADOPTED:
            lines.append(f"step {record.get('step')}: Security's report from beside step {beside} "
                         f"became this step")
        elif record.get("what") == WHAT_HANDED_TO_BUILDER:
            lines.append(f"beside step {beside}: Security's report was handed to the Builder with "
                         f"the Reviewer's")
    return lines
