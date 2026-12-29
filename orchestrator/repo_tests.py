"""Whether each registered repo has a test setup its owner accepted.

A repo can run a task only when it is set up: its `.relay/profile.yaml`
names a test command, the owner accepted that command, and Relay ran it
once and saw it pass with at least one test. Or the owner has recorded that
the repo has no tests on purpose. `relay start` refuses every other repo,
and `relay list` and `relay doctor` name it (setup_of is the one answer all
of them give).

What the owner accepted is kept in the registry, under `test_setups`, beside
the folder it is for: the exact command and report path, when, at which
commit, how the run came out and how many tests ran. It covers that command
in that folder only. Relay's older versions read `repos` and keep the rest
of the file as it is.
"""
from __future__ import annotations

import shlex
import tempfile
from dataclasses import dataclass
from datetime import date
from pathlib import Path

import evidence
import project_profile
import registry
import settings
import test_finder
from printable import printable

SET_UP = "set_up"
NONE_ON_PURPOSE = "none_on_purpose"
NOT_SET_UP = "not_set_up"

# How a recorded run came out, besides evidence.OUTCOME_PASSED and the
# other outcomes of a run that did not pass.
NOT_COUNTED = "not_counted"
NOT_COUNTED_REASON = ("Relay could not count its tests. Have it write a JUnit report and name that "
                      "file as test_report in the profile")
# How much of a command and of a reason a line shows. The command the owner
# is asked to accept is always shown whole.
COMMAND_SHOWN = 200
REASON_SHOWN = 300
# The JUnit report of a pytest command Relay found, ignored by git.
TEST_REPORT = ".relay/test-report.xml"


class CannotWrite(Exception):
    """Why the profile was not written."""


@dataclass(frozen=True)
class Setup:
    """One repo's test setup. `words` say what it is or what is missing;
    `fix` is the one command that fixes it, None when nothing is missing."""
    alias: str
    state: str
    words: str
    fix: str | None = None

    @property
    def ready(self) -> bool:
        return self.state != NOT_SET_UP


def _recorded(alias: str, folder: Path) -> dict:
    """What the owner recorded for this alias, {} when there is nothing
    usable or it was recorded for another folder."""
    record = registry.test_setup_of(alias)
    return record if record.get("path") == str(folder) else {}


def _record(alias: str, folder: Path, record: dict) -> None:
    registry.record_test_setup(alias, {"path": str(folder), **record})


# ---------------------------------------------------------------------------
# Is this repo set up?
# ---------------------------------------------------------------------------

def accept_command(repo: str) -> str:
    return f"{settings._CLI_CMD} profile {shlex.quote(repo)} --accept"


def no_tests_command(alias: str) -> str:
    return f"{settings._CLI_CMD} profile {shlex.quote(alias)} --no-tests"


def register_command(alias: str, folder) -> str:
    return f"{settings._CLI_CMD} register {shlex.quote(str(folder))} --alias {shlex.quote(alias)}"


def setup_of(alias: str, folder: Path, checkout: Path | None = None,
             report: project_profile.ProfileReport | None = None) -> Setup:
    """Whether the repo registered as `alias` at `folder` may run a task.
    With `checkout` (a task's own), the profile is the one there: what
    Relay will run for that task is what the owner must have accepted.
    `report` is that profile when it has been read already."""
    where = Path(checkout or folder)
    record = _recorded(alias, folder)
    if not where.is_dir():
        return _missing(alias, f"its folder {printable(where, 300)} is not there",
                        register_command(alias, "NEW-PATH"))
    report = report or project_profile.load_profile(where)
    if not report.found:
        return _without_a_profile(alias, folder, where, record)
    if report.errors:
        return _missing(alias, "its .relay/profile.yaml has errors",
                        f"{settings._CLI_CMD} profile {shlex.quote(alias)}")
    command, test_report = report.profile["commands"]["test"], report.profile.get("test_report")
    # The alias runs the command in the registered folder; a checkout that
    # holds another one is named by its path.
    accept = accept_command(alias if checkout is None or _command_in(folder) == (command, test_report)
                            else str(where))
    shown = printable(command, COMMAND_SHOWN)
    if (record.get("command"), record.get("test_report")) != (command, test_report):
        return _missing(alias, f"its test command is not accepted yet: {shown}", accept)
    if record.get("outcome") != evidence.OUTCOME_PASSED or not _is_count(record.get("tests_run")):
        return _missing(alias, f"its test command did not prove itself on {printable(record.get('date'))}: "
                               f"{shown} ({printable(record.get('reason'), REASON_SHOWN)})", accept)
    return Setup(alias, SET_UP, f"tests set up: {shown} ({_tests(record['tests_run'])} passed on "
                                f"{printable(record.get('date'))})")


def ready_at(alias: str, folder: Path, commit: str) -> bool:
    """Whether a task that starts from `commit` finds the test setup the
    owner accepted there, whatever is in the registered folder now."""
    data, refused = evidence.profile_at(folder, commit)
    errors = [refused] if refused else project_profile.check_profile(data)[0] if data is not None else []
    return setup_of(alias, folder, report=project_profile.ProfileReport(
        path=folder / project_profile.PROFILE_RELATIVE_PATH, found=data is not None or bool(refused),
        profile=data if isinstance(data, dict) else None, errors=errors)).ready


def _missing(alias: str, words: str, fix: str) -> Setup:
    # Not printable(): it would join up the spaces of a path to be typed as it is.
    return Setup(alias, NOT_SET_UP, words, "".join(character for character in fix if character.isprintable()))


def _without_a_profile(alias: str, folder: Path, where: Path, record: dict) -> Setup:
    since = record.get("no_tests_on_purpose")
    if since:
        return Setup(alias, NONE_ON_PURPOSE, no_tests_words(since))
    if where != folder and record.get("outcome") == evidence.OUTCOME_PASSED and evidence.is_full_commit_id(
            record.get("commit")):
        return _missing(alias, f"the checkout {printable(where, 300)} does not have the accepted "
                               ".relay/profile.yaml",
                        f"git -C {shlex.quote(str(where))} merge {record['commit']}")
    return _missing(alias, "it has no .relay/profile.yaml, so Relay does not know how to run its tests",
                    register_command(alias, folder))


def _command_in(folder: Path) -> tuple[str, str | None] | None:
    report = project_profile.load_profile(folder)
    return (report.profile["commands"]["test"], report.profile.get("test_report")) if report.valid else None


def no_tests_words(since) -> str:
    return f"no tests, on purpose, {printable(since)}"


def _is_count(value) -> bool:
    """A whole number of tests, one or more. (bool is a kind of int.)"""
    return isinstance(value, int) and not isinstance(value, bool) and value > 0


def _tests(count: int) -> str:
    return "1 test" if count == 1 else f"{count} tests"


def every_setup() -> list[Setup]:
    """Each registered repo's setup, by alias."""
    return [setup_of(alias, folder) for alias, folder in registry.projects().items()]


def no_tests_since(alias: str | None) -> str | None:
    """The date the owner recorded that this repo has no tests on purpose,
    or None."""
    folder = registry.projects().get(alias) if alias else None
    since = _recorded(alias, folder).get("no_tests_on_purpose") if folder else None
    return str(since) if since else None


# ---------------------------------------------------------------------------
# Setting it up
# ---------------------------------------------------------------------------

def write_profile(alias: str, folder: Path, command: str, source: str | None = None) -> str:
    """Write a profile with this test command, in a repo that has none, and
    return the command as it was written. `source` is the file that
    suggested the command, when Relay found it. Raises CannotWrite
    for a link and OSError for anything else in the way.
    Nothing is ever overwritten or written through a link: the repo may
    hold one that leads out of it."""
    path = folder / project_profile.PROFILE_RELATIVE_PATH
    if path.is_symlink() or path.parent.is_symlink():
        raise CannotWrite(f"{project_profile.PROFILE_RELATIVE_PATH} or its folder is a link. "
                          "Relay writes only inside the project")
    fields = {"schema_version": project_profile.PROFILE_SCHEMA_VERSION, "commands": {"test": command}}
    if command == test_finder.PYTEST:
        # A report lets Relay notice when no test ran, or fewer than before.
        command = fields["commands"]["test"] = f"{command} --junitxml={TEST_REPORT}"
        fields["test_report"] = TEST_REPORT
    elif command == test_finder.GO:
        command = fields["commands"]["test"] = "go test -v ./..."   # without -v it never says how many ran
    comments = ["What Relay needs to know about this project. Every field: docs/profile.md in Relay.",
                *([f"The test command is proposed from {printable(source, 300)}."] if source else []),
                f"Relay runs no task here until the owner accepts the command: {printable(accept_command(alias), 300)}"]
    path.parent.mkdir(exist_ok=True)
    _new_file(path, "".join(f"# {line}\n" for line in comments) + settings.dump_yaml(fields))
    ignored = path.parent / ".gitignore"
    if "test_report" in fields and not ignored.exists():
        _new_file(ignored, f"{Path(TEST_REPORT).name}\n")
    return command


def _new_file(path: Path, text: str) -> None:
    """Never over a file that is there. Python: "x" makes the file and fails
    if anything, a link included, has its name."""
    with open(path, "x", encoding="utf-8") as file:
        file.write(text)


def record_no_tests(alias: str, folder: Path) -> None:
    """The owner says this repo has no tests on purpose."""
    _record(alias, folder, {"no_tests_on_purpose": date.today().isoformat()})


@dataclass(frozen=True)
class Proof:
    """What running a command the owner accepted came to. `recorded` is
    False when the command was never run, and then nothing was recorded."""
    recorded: bool
    reason: str | None
    output_end: str


def prove(alias: str, folder: Path, checkout: Path, timeout_seconds: int) -> Proof:
    """Run the test command of the profile committed in `checkout` once, as
    Relay runs it for a task, and record how it came out. Only a run that
    passes and shows one test or more counts as set up."""
    with tempfile.TemporaryDirectory(prefix="relay-accept-") as scratch:
        log = Path(scratch) / "test-run.log"
        run = evidence.run_tests(checkout, log, timeout_seconds=timeout_seconds)
        if run.log is None:   # refused before the command started
            return Proof(False, run.reason, "")
        output = log.read_text(errors="replace")
        output_end = evidence.log_tail(log)
    tests_run = run.tests_run if run.test_report else test_finder.tests_counted_in(output)
    outcome, reason = run.outcome, run.reason
    if outcome == evidence.OUTCOME_PASSED and tests_run is None:
        outcome, reason = NOT_COUNTED, NOT_COUNTED_REASON
    elif outcome == evidence.OUTCOME_PASSED and not tests_run:
        outcome, reason = evidence.OUTCOME_FAILED, "0 tests ran"
    elif outcome == evidence.OUTCOME_FAILED and not reason:
        reason = f"exit code {run.exit_code}"
    _record(alias, folder, {"command": run.command, "test_report": run.test_report, "outcome": outcome,
                            "reason": reason, "tests_run": tests_run, "commit": run.commit,
                            "date": date.today().isoformat()})
    return Proof(True, reason, output_end)
