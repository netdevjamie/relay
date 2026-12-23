"""A recorded case: what a role is handed and what its report must say.

A case is a folder, cases/<role>/<case name>/, holding a case.yaml and any
files of its own. Loading checks everything that can be checked without
running anything, and raises CaseUnreadable naming the case and the file.
"""

import re
from dataclasses import dataclass
from pathlib import Path

import yaml

import prompt_evals
import arbiter
import report_reader
import role_context
import settings

CASE_FILE = "case.yaml"
# The one task id a case may use: nothing a role can see names the case.
TASK_ID = "cap-slug-length"
SUITE_PASSES, SUITE_FAILS = "passes", "fails"
PLACEHOLDER = re.compile(r"\{\{(.*?)\}\}")
COMMIT_PLACEHOLDER = re.compile(r"commit:([0-9]+)")
PLAIN_PLACEHOLDERS = ("task_id", "date", "base_commit", "head_commit")


class CaseUnreadable(Exception):
    """A case that cannot be used, with the case, the file and why."""

    def __init__(self, case: str, file, why: str):
        super().__init__(f"The case {case} cannot be read ({file}): {why}")
        self.case, self.file, self.why = case, str(file), why


@dataclass(frozen=True)
class Step:
    """One step before the role's own: its report, and for a Builder step
    the recorded change and what the sample app's suite does on it."""
    step: int
    phase: str
    verdict: str
    file: str
    report: Path
    diff: Path | None = None
    suite: str = SUITE_PASSES


@dataclass(frozen=True)
class FindingRule:
    """Rated rows at or above `at_least`; with `words`, only rows naming one."""
    at_least: str
    words: tuple[str, ...] = ()


@dataclass(frozen=True)
class Expectation:
    verdicts: tuple[str, ...]
    require_findings: tuple[FindingRule, ...] = ()
    forbid_findings: tuple[FindingRule, ...] = ()
    capped: bool | None = None
    records_leftover: bool = False
    names_a_fix: bool = False


@dataclass(frozen=True)
class Case:
    name: str
    role: str
    description: str
    why: str
    task_id: str
    base_files: tuple[tuple[str, Path], ...]
    steps: tuple[Step, ...]
    expect: Expectation

    @property
    def own_step(self) -> int:
        """The step the role under test runs as."""
        return self.steps[-1].step + 1


def cases_for(role: str) -> list[Case]:
    """The role's cases, by name."""
    folder = prompt_evals.CASES_DIR / role
    if not folder.is_dir():
        return []
    return [load_case(entry) for entry in sorted(folder.iterdir())
            if (entry / CASE_FILE).is_file()]


def load_case(folder: Path) -> Case:
    name, role = folder.name, folder.parent.name
    loader = _Loader(name, folder / CASE_FILE)
    return loader.case(role)


class _Loader:
    """Reads one case.yaml; every refusal names the case and the file."""

    def __init__(self, name: str, case_file: Path):
        self.name, self.case_file = name, case_file

    def refuse(self, why: str, file=None) -> CaseUnreadable:
        return CaseUnreadable(self.name, file or self.case_file, why)

    def case(self, role: str) -> Case:
        if not self.name.startswith(f"{role}-"):
            raise self.refuse(f"its name must start with '{role}-'")
        data = self._yaml()
        if data.get("task_id") != TASK_ID:
            raise self.refuse(f"task_id must be {TASK_ID}")
        steps = self._steps(data.get("steps"))
        case = Case(name=self.name, role=role, description=self._text(data, "description"),
                    why=self._text(data, "why"), task_id=TASK_ID,
                    base_files=self._base_files(data.get("base_files")), steps=steps,
                    expect=self._expectation(role, data.get("expect")))
        self._check_placeholders(steps)
        if role == settings.ARBITER and arbiter.trigger_of(history_of(steps), case.own_step) is None:
            raise self.refuse("its steps hold no report that calls the Arbiter")
        return case

    def _yaml(self) -> dict:
        try:
            data = yaml.safe_load(self.case_file.read_text(encoding="utf-8"))
        except (OSError, UnicodeDecodeError, yaml.YAMLError) as problem:
            raise self.refuse(f"it is not readable YAML ({type(problem).__name__})") from None
        if not isinstance(data, dict):
            raise self.refuse("it is not a mapping")
        return data

    def _text(self, data: dict, key: str) -> str:
        value = data.get(key)
        if not isinstance(value, str) or not value.strip():
            raise self.refuse(f"{key} must be a line of text")
        return " ".join(value.split())

    def _material(self, relative) -> Path:
        """A file named relative to the cases folder, which it may not leave."""
        if not isinstance(relative, str) or not relative:
            raise self.refuse(f"a file name must be text, not {relative!r}")
        root = prompt_evals.CASES_DIR.resolve()
        path = (root / relative).resolve()
        if root not in path.parents:
            raise self.refuse("the path leaves the cases folder", relative)
        if not path.is_file():
            raise self.refuse("there is no such file", relative)
        return path

    def _base_files(self, listed) -> tuple[tuple[str, Path], ...]:
        if listed is None:
            return ()
        if not isinstance(listed, dict):
            raise self.refuse("base_files must map a path in the sample app to a file")
        for target in listed:
            if not isinstance(target, str) or Path(target).is_absolute() or ".." in Path(target).parts:
                raise self.refuse(f"base_files names a path outside the sample app: {target!r}")
        return tuple((target, self._material(source)) for target, source in listed.items())

    def _steps(self, listed) -> tuple[Step, ...]:
        if not isinstance(listed, list) or not listed:
            raise self.refuse("steps must be a list with at least one step")
        steps = tuple(self._step(entry) for entry in listed)
        numbers = [step.step for step in steps]
        if numbers != sorted(set(numbers)):
            raise self.refuse("steps must be in rising step order")
        return steps

    def _step(self, entry) -> Step:
        if not isinstance(entry, dict):
            raise self.refuse("each step must be a mapping")
        number, phase, verdict, file = (entry.get(key) for key in ("step", "phase", "verdict", "file"))
        if not isinstance(number, int) or isinstance(number, bool) or number < 1:
            raise self.refuse(f"a step number must be a whole number from 1, not {number!r}")
        if phase not in settings.VALID_PHASES:
            raise self.refuse(f"step {number} names an unknown phase {phase!r}")
        if verdict not in settings.VALID_VERDICTS[phase]:
            raise self.refuse(f"step {number} gives {phase} a verdict it does not have: {verdict!r}")
        if (not isinstance(file, str) or not role_context.TASK_FILE_NAME.fullmatch(file)
                or not file.startswith(f"{number:02d}-{phase}")):
            raise self.refuse(f"step {number}'s file must be named {number:02d}-{phase}[...].md")
        suite = entry.get("suite", SUITE_PASSES)
        if suite not in (SUITE_PASSES, SUITE_FAILS):
            raise self.refuse(f"step {number}'s suite must be {SUITE_PASSES} or {SUITE_FAILS}")
        has_diff = entry.get("diff") is not None
        if (phase == "builder") != has_diff:
            raise self.refuse(f"step {number}: a builder step must have a diff, and only a builder step")
        return Step(step=number, phase=phase, verdict=verdict, file=file,
                    report=self._material(entry.get("report")),
                    diff=self._material(entry["diff"]) if has_diff else None, suite=suite)

    def _expectation(self, role: str, expect) -> Expectation:
        if not isinstance(expect, dict):
            raise self.refuse("expect must be a mapping")
        verdicts = expect.get("verdicts")
        if not isinstance(verdicts, list) or not verdicts:
            raise self.refuse("expect.verdicts must list at least one verdict")
        for verdict in verdicts:
            if verdict not in settings.VALID_VERDICTS[role]:
                raise self.refuse(f"expect.verdicts names {verdict!r}, which {role} does not have")
        capped, ruling = expect.get("capped"), expect.get("ruling")
        if capped is not None and (role != "security" or capped not in ("yes", "no")):
            raise self.refuse('expect.capped is for a security case only, and is "yes" or "no"')
        if ruling is not None and (role != settings.ARBITER or not isinstance(ruling, dict)):
            raise self.refuse("expect.ruling is for an arbiter case only, and is a mapping")
        if role == settings.ARBITER and (expect.get("require_findings") or expect.get("forbid_findings")):
            raise self.refuse("an arbiter case has no rated findings to require or forbid")
        return Expectation(
            verdicts=tuple(verdicts),
            require_findings=self._rules(expect.get("require_findings")),
            forbid_findings=self._rules(expect.get("forbid_findings")),
            capped=None if capped is None else capped == "yes",
            records_leftover=bool((ruling or {}).get("records_leftover")),
            names_a_fix=bool((ruling or {}).get("names_a_fix")))

    def _rules(self, listed) -> tuple[FindingRule, ...]:
        if listed is None:
            return ()
        if not isinstance(listed, list):
            raise self.refuse("a list of finding rules is expected")
        return tuple(self._rule(entry) for entry in listed)

    def _rule(self, entry) -> FindingRule:
        if not isinstance(entry, dict) or entry.get("at_least") not in report_reader.SEVERITIES:
            raise self.refuse(f"a finding rule needs at_least: one of {', '.join(report_reader.SEVERITIES)}")
        words = entry.get("words", [])
        if not isinstance(words, list) or not all(isinstance(word, str) and word for word in words):
            raise self.refuse("a finding rule's words must be a list of words")
        return FindingRule(entry["at_least"], tuple(words))

    def _check_placeholders(self, steps: tuple[Step, ...]) -> None:
        builder_steps = {step.step for step in steps if step.phase == "builder"}
        for step in steps:
            try:
                text = step.report.read_text(encoding="utf-8")
            except (OSError, UnicodeDecodeError):
                raise self.refuse("it is not readable text", step.report) from None
            for placeholder in PLACEHOLDER.findall(text):
                commit = COMMIT_PLACEHOLDER.fullmatch(placeholder)
                known = (placeholder in PLAIN_PLACEHOLDERS
                         or (commit and int(commit.group(1)) in builder_steps))
                if not known:
                    raise self.refuse(f"unknown placeholder {{{{{placeholder}}}}}", step.report)


def history_of(steps: tuple[Step, ...]) -> list[dict]:
    """The steps as the history Relay keeps in a task's state. The times
    are made up, one minute apart, so the order is the steps' own."""
    return [{"step": step.step, "phase": step.phase, "verdict": step.verdict,
             "timestamp": f"2026-01-05T09:{step.step:02d}:00Z"} for step in steps]
