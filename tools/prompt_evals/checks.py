"""The checks on a returned report: text in, result out, all by code.

A run fails with one reason, the first that applies, in the order of
`judge`. Reports are read with Relay's own readers (report_reader.py and
arbiter.read_ruling), so the eval reads a report as Relay would.
"""

from dataclasses import dataclass
from pathlib import Path

from prompt_evals.cases import Case, Expectation, FindingRule

import arbiter
import db
import report_reader
import run_state
import settings
from printable import printable

NO_READABLE_REPORT = "no readable report"
NOT_STARTED = "did not start: the claude command could not be started"
ROW_LIMIT = 300


@dataclass(frozen=True)
class Ended:
    """How a role's process ended. `returncode` is None when the command
    could not be started or the time limit stopped it."""
    returncode: int | None
    timed_out: bool = False


@dataclass(frozen=True)
class RunResult:
    """One run of one case. `reason` is None for a pass."""
    case: str
    number: int
    verdict: str | None
    reason: str | None

    @property
    def passed(self) -> bool:
        return self.reason is None


def limit_in_words(seconds: int) -> str:
    """`15 minutes`, or `90 seconds` when it is not a whole number of minutes."""
    amount, unit = (seconds // 60, "minute") if seconds % 60 == 0 else (seconds, "second")
    return f"{amount} {unit}" if amount == 1 else f"{amount} {unit}s"


def judge(case: Case, number: int, ended: Ended, report_path: Path, timeout_seconds: int) -> RunResult:
    """The result of one run: how the process ended, then the report."""
    text = _report_text(report_path)
    verdict = _verdict_in(text)
    if ended.timed_out:
        reason = f"timed out after {limit_in_words(timeout_seconds)}"
    elif ended.returncode is None:
        reason = NOT_STARTED
    elif ended.returncode != 0:
        reason = f"did not start: claude exited with code {ended.returncode}"
    elif verdict is None:
        reason = NO_READABLE_REPORT
    else:
        reason = report_problem(case, text)
    return RunResult(case.name, number, verdict, reason)


def _report_text(path: Path) -> str | None:
    """The report's text, or None for anything Relay would not read."""
    try:
        if not path.is_file() or path.stat().st_size > report_reader.MAX_REPORT_BYTES:
            return None
    except OSError:
        return None
    return db.report_text(path)


def _verdict_in(text: str | None) -> str | None:
    verdict = run_state.frontmatter_in(text).get("verdict") if text else None
    return verdict if isinstance(verdict, str) and verdict.strip() else None


def report_problem(case: Case, text: str) -> str | None:
    """What is wrong with a report that has a verdict, or None."""
    if case.role == settings.ARBITER:
        return _ruling_problem(case, run_state.frontmatter_in(text))
    return _rated_report_problem(case.expect, text)


def _wrong_verdict(expect: Expectation, verdict: str) -> str | None:
    if verdict in expect.verdicts:
        return None
    return f"wrong verdict: expected {' or '.join(expect.verdicts)}, got {printable(verdict, 60)}"


def _rated_report_problem(expect: Expectation, text: str) -> str | None:
    report = report_reader.read_report(text)
    if not report["rated"] or report["unreadable_rows"]:
        return NO_READABLE_REPORT
    findings = report["findings"]
    problem = _wrong_verdict(expect, _verdict_in(text))
    if problem:
        return problem
    for rule in expect.require_findings:
        if not _matching(findings, rule):
            return f"required finding missing: rated {rule.at_least} or above{_naming(rule)}"
    for rule in expect.forbid_findings:
        found = _matching(findings, rule)
        if found:
            return f"forbidden finding present: {_row(found[0])}"
    if expect.capped is not None and report["capped_declared"] is not expect.capped:
        return (f"wrong capped line: expected {_yes_no(expect.capped)}, "
                f"got {_yes_no(report['capped_declared'])}")
    return None


def _matching(findings: list[dict], rule: FindingRule) -> list[dict]:
    """The rows at or above the rule's rating that name one of its words
    in the finding or the place, letter case ignored; every such row when
    the rule has no words."""
    at_or_above = report_reader.SEVERITIES[:report_reader.SEVERITIES.index(rule.at_least) + 1]
    words = [word.casefold() for word in rule.words]
    return [finding for finding in findings
            if finding["severity"] in at_or_above
            and (not words or any(word in f"{finding['statement']} {finding['place']}".casefold()
                                  for word in words))]


def _naming(rule: FindingRule) -> str:
    return f", naming {' or '.join(rule.words)}" if rule.words else ""


def _row(finding: dict) -> str:
    cells = (finding["number"], finding["severity"], finding["statement"], finding["place"])
    return printable("| " + " | ".join(cells) + " |", ROW_LIMIT)


def _yes_no(value: bool | None) -> str:
    return {True: "yes", False: "no"}.get(value, "none")


def _ruling_problem(case: Case, frontmatter: dict) -> str | None:
    trigger = arbiter.trigger_of([{"step": step.step, "phase": step.phase, "verdict": step.verdict}
                                  for step in case.steps], case.own_step)
    ruling, problem = arbiter.read_ruling(frontmatter, trigger.situation)
    if problem:
        return f"the ruling could not be acted on: {problem}"
    wrong = _wrong_verdict(case.expect, ruling.decision)
    if wrong:
        return wrong
    if case.expect.records_leftover and not (ruling.follow_ups or ruling.known_flaws):
        return "the ruling records no follow-up or known flaw"
    if case.expect.names_a_fix and not ruling.fix:
        return "the ruling names nothing to fix"
    return None
