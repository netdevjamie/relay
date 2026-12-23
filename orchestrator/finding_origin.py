"""Reports whose blocking verdict rests only on findings already on the
base: Relay routes them as the verdict their own other findings give.

The Reviewer, Tester and Security tag every rated finding `introduced`,
`pre-existing` or `uncertain` (report_reader.ORIGINS). A Reviewer or Tester
report with a blocking or warning verdict, or a Security `findings`, whose
verdict rests only on `pre-existing` rows is **rerouted**: Relay routes it
as the verdict its `introduced` and `uncertain` rows alone would give, and
records the pre-existing medium and high findings as follow-ups. The role's
verdict is never rewritten.

Relay never decides a finding's origin; it reads only whether the role's
own tags support the role's own verdict. Anything it cannot read routes as
today: a missing or unreadable report or table, a finding with no origin,
Security's capped or unstated cap, a Security high (never in
arbiter.REROUTES), the files backend, and any step routed before a reroute
was recorded for it.
"""

import re
from dataclasses import dataclass

import arbiter
import db
import report_reader
import settings
from run_state import read_report_file
from settings import _sqlite_enabled, get_db_connection

# Why Relay did not read the origins of a report whose verdict it could
# have rerouted, in its words: the status line adds "origins not read: ...".
NOT_READ_REPORT = "the report could not be read"
NOT_READ_TABLE = "the rated findings table could not be read completely"
NOT_READ_UNTAGGED = "the report has findings without an origin"
NOT_READ_CAPPED = "Security's verdict is capped or does not say"

# The severities a pre-existing finding is recorded at: a low is never a
# follow-up, as it never changes a verdict.
LOGGED_SEVERITIES = ("high", "medium")

_ORIGIN_COLUMN = re.compile(r"\|\s*origin\s*\|", re.IGNORECASE)
_WARNING_VERDICT = {phase: verdict for phase, verdict in arbiter.WARNING_VERDICTS}


@dataclass(frozen=True)
class Reroute:
    """A report Relay routed as `routed_as` instead of the role's own
    `verdict`. `logged` holds its pre-existing medium and high findings,
    each {number, severity, origin, text}: the role's words."""
    phase: str
    step: int | None
    verdict: str
    routed_as: str
    report: str | None
    logged: tuple[dict, ...]

    @property
    def sentence(self) -> str:
        count = len(self.logged)
        recorded = "1 recorded as a follow-up" if count == 1 else f"{count} recorded as follow-ups"
        return (f"{self.phase} verdict: {self.verdict} rested only on findings already on the base; "
                f"{recorded}; routed as {self.routed_as}")

    def as_record(self) -> dict:
        """The reroute as the read API gives it."""
        return {"step": self.step, "phase": self.phase, "report": self.report,
                "verdict": self.verdict, "routed_as": self.routed_as,
                "logged": [dict(item) for item in self.logged], "sentence": self.sentence}


# ---------------------------------------------------------------------------
# Deciding, from the report's text alone
# ---------------------------------------------------------------------------

def reroute_of(phase: str, verdict: str, text: str | None, step: int | None,
               report_name: str | None) -> tuple[Reroute | None, str | None]:
    """The reroute a report's own tags support, as (reroute, why origins
    were not read). Pure: text in, decision out.

    The reason is given only for a verdict that could be rerouted: always
    when there is no text to read, and for a report that was read only when
    it speaks of origins (_speaks_of_origin), so a report that never does
    routes and reads exactly as before."""
    allowed = arbiter.REROUTES.get((phase, verdict))
    if allowed is None:
        return None, None
    if text is None:
        return None, NOT_READ_REPORT
    report = report_reader.read_report(text)
    not_read = _why_not_read(phase, report)
    if not_read:
        return None, not_read if _speaks_of_origin(text, report) else None
    findings = report["findings"]
    if phase == "security" and any(finding["severity"] == "high" for finding in findings):
        return None, None
    level = "high" if (phase, verdict) in arbiter.HIGH_VERDICTS else "medium"
    if not any(_is_pre_existing(finding) and finding["severity"] == level for finding in findings):
        return None, None
    routed_as = _verdict_without_pre_existing(phase, findings)
    if routed_as is None or routed_as not in allowed:
        return None, None
    return Reroute(phase, step, verdict, routed_as, report_name, _follow_ups(findings)), None


def _follow_ups(findings: list[dict]) -> tuple[dict, ...]:
    return tuple({"number": finding["number"], "severity": finding["severity"],
                  "origin": finding["origin"], "text": finding["statement"]}
                 for finding in findings
                 if _is_pre_existing(finding) and finding["severity"] in LOGGED_SEVERITIES)


def _why_not_read(phase: str, report: dict) -> str | None:
    """Why the origins of this report cannot be relied on, or None."""
    if (report["rated_sections"] != 1 or report["unreadable_rows"]
            or not report["findings_complete"]):
        return NOT_READ_TABLE
    if any("origin" not in finding for finding in report["findings"]):
        return NOT_READ_UNTAGGED
    if phase == "security" and report["capped_declared"] is not False:
        return NOT_READ_CAPPED
    return None


def _speaks_of_origin(text: str, report: dict) -> bool:
    """Whether the report tags a finding, has an Origin column, or names a
    finding pre-existing anywhere: then saying its origins were not read
    tells the owner the rule did not apply."""
    return (any("origin" in finding for finding in report["findings"])
            or _ORIGIN_COLUMN.search(text) is not None
            or report_reader.ORIGIN_PRE_EXISTING in text.casefold())


def _is_pre_existing(finding: dict) -> bool:
    return finding["origin"] == report_reader.ORIGIN_PRE_EXISTING


def _verdict_without_pre_existing(phase: str, findings: list[dict]) -> str | None:
    """The verdict the role's `introduced` and `uncertain` findings alone
    give, by its Verdict table; None when one of them is a high."""
    counted = {finding["severity"] for finding in findings if not _is_pre_existing(finding)}
    if "high" in counted:
        return None
    if "medium" in counted:
        return _WARNING_VERDICT[phase]
    return arbiter.CLEAN_PASS[phase]


# ---------------------------------------------------------------------------
# A task's step: read once, recorded once
# ---------------------------------------------------------------------------

def reroute_for_step(task_id: str, phase: str, step: int | None, verdict: str,
                     artifact_name: str | None, already_routed: bool,
                     config: dict) -> tuple[Reroute | None, str | None]:
    """The reroute of a task's step, as (reroute, why origins were not
    read). One already recorded for the step is returned as recorded and
    the file is not read again. A step routed before, with none recorded
    (a gate left standing, or one routed before this rule), is never read:
    it routes as it did. The files backend keeps no events, so it never
    reroutes."""
    if not _sqlite_enabled(config) or (phase, verdict) not in arbiter.REROUTES:
        return None, None
    recorded = recorded_reroute(task_id, step)
    if recorded is not None:
        return recorded, None
    if already_routed:
        return None, None
    text, _too_large = read_report_file(settings.TASKS_DIR / task_id, artifact_name)
    return reroute_of(phase, verdict, text, step, artifact_name)


def _clean_pass_findings(task_id: str, phase: str, report_name: str) -> tuple[dict, ...]:
    text, _ = read_report_file(settings.TASKS_DIR / task_id, report_name)
    if text is None:
        return ()
    report = report_reader.read_report(text)
    return () if _why_not_read(phase, report) else _follow_ups(report["findings"])


def record_clean_pass(task_id: str, phase: str, step: int, verdict: str, report_name: str) -> None:
    """Save follow-ups from a newly recorded passing report without changing its route."""
    if verdict != arbiter.CLEAN_PASS.get(phase):
        return
    logged = _clean_pass_findings(task_id, phase, report_name)
    if logged:
        db.record_follow_ups(get_db_connection(), task_id, step=step, phase=phase,
                             report=report_name, items=[], pre_existing=list(logged),
                             by=db.RECORDED_BY_RELAY, verdict=verdict)


def clean_pass_follow_ups_at_gate(task_id: str, latest: dict, config: dict) -> list[dict]:
    """Rows already recorded, or due to be recorded when the owner accepts this report."""
    phase = latest["phase"]
    if not _sqlite_enabled(config) or latest["verdict"] != arbiter.CLEAN_PASS.get(phase):
        return []
    if not latest["recorded"]:
        return list(_clean_pass_findings(task_id, phase, latest["artifact"]))
    for event in db.get_events(get_db_connection(), task_id):
        if event["event_type"] == db.EVENT_FOLLOW_UPS_LOGGED and event["step"] == latest["step"]:
            payload = event.get("payload")
            if isinstance(payload, dict) and payload.get("by") == db.RECORDED_BY_RELAY:
                rows = payload.get("pre_existing")
                return [item for item in rows if isinstance(item, dict)] if isinstance(rows, list) else []
    return []


def record(task_id: str, reroute: Reroute) -> None:
    """Record the reroute and its follow-ups, once per step."""
    if recorded_reroute(task_id, reroute.step) is not None:
        return
    db.record_follow_ups(get_db_connection(), task_id, step=reroute.step, phase=reroute.phase,
                         report=reroute.report, items=[], pre_existing=list(reroute.logged),
                         by=db.RECORDED_BY_RELAY, verdict=reroute.verdict,
                         routed_as=reroute.routed_as)


def recorded_reroute(task_id: str, step: int | None) -> Reroute | None:
    """The reroute recorded for one step, the first if there are several."""
    return next((reroute for reroute, _ in _recorded(task_id) if reroute.step == step), None)


def read_reroutes(task_id: str, config: dict) -> list[dict]:
    """Every reroute recorded on the task, oldest first, for status and the
    read API. The files backend keeps no events, so it has none."""
    if not _sqlite_enabled(config):
        return []
    return [{**reroute.as_record(), "timestamp": timestamp}
            for reroute, timestamp in _recorded(task_id)]


def _recorded(task_id: str) -> list[tuple[Reroute, str]]:
    """Each reroute event Relay wrote, as (reroute, timestamp). One whose
    fields a hand edit broke is passed over, as db.get_history passes over
    its `routed_as`."""
    found = []
    for event in db.get_events(get_db_connection(), task_id):
        payload = event.get("payload")
        if (event["event_type"] != db.EVENT_FOLLOW_UPS_LOGGED or not isinstance(payload, dict)
                or payload.get("by") != db.RECORDED_BY_RELAY):
            continue
        reroute = _reroute_from(event, payload)
        if reroute is not None:
            found.append((reroute, event["timestamp"]))
    return found


def _reroute_from(event: dict, payload: dict) -> Reroute | None:
    phase, verdict, routed_as = event["phase"], payload.get("verdict"), payload.get("routed_as")
    logged = payload.get("pre_existing")
    if (routed_as not in arbiter.REROUTES.get((phase, verdict), ())
            or not isinstance(logged, list)
            or not all(isinstance(item, dict) and isinstance(item.get("text"), str)
                       for item in logged)):
        return None
    report = payload.get("report") if isinstance(payload.get("report"), str) else None
    return Reroute(phase, event["step"], verdict, routed_as, report, tuple(logged))
