"""The command line: arguments, the checks made before any model run, the
runs, and the exit code.

Exit 0 when every case passed, 1 when any failed or the run was
interrupted, 2 when nothing could be run. Nothing before the last step of
`main` starts a model.
"""

import argparse
import shutil
import tempfile
from dataclasses import dataclass
from functools import partial
from pathlib import Path

import prompt_evals
from prompt_evals import cases, dispatch, runner, summary, workspace as workspaces
from prompt_evals.cases import Case, CaseUnreadable

import agents
import settings

EXIT_PASSED, EXIT_FAILED, EXIT_NOT_RUN = 0, 1, 2
CLAUDE = "claude"
SUMMARY_FILE = "summary.txt"


class NotRun(Exception):
    """Why nothing could be run, as the one line to print."""


@dataclass(frozen=True)
class Options:
    role: str
    runs: int
    case: str | None
    list_only: bool
    prompt: Path | None
    model: str | None
    effort: str | None
    timeout_seconds: int
    reports_dir: Path | None
    jobs: int


def _whole_number_from_1(text: str) -> int:
    number = int(text)
    if number < 1:
        raise argparse.ArgumentTypeError("must be a whole number from 1 up")
    return number


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="eval_prompts.py",
        description="Run a role's prompt against recorded cases and check each report by code. "
                    "Every run is a real model run and spends usage.")
    parser.add_argument("role", help=f"one of {', '.join(prompt_evals.ROLES)}")
    parser.add_argument("--runs", type=_whole_number_from_1, default=prompt_evals.DEFAULT_RUNS_PER_CASE,
                        help="runs per case (default %(default)s); a case passes only when every run does")
    parser.add_argument("--case", help="run one named case")
    parser.add_argument("--list", action="store_true", dest="list_only",
                        help="list the role's cases and make no model run")
    parser.add_argument("--prompt", type=Path,
                        help="a variant role file to run instead of agents/<role>.md")
    parser.add_argument("--model", help="the model to run the role with (default: claude's own)")
    parser.add_argument("--effort", help=f"one of {', '.join(agents.EFFORT_LEVELS)} (default: claude's own)")
    parser.add_argument("--timeout-seconds", type=_whole_number_from_1,
                        default=prompt_evals.DEFAULT_TIMEOUT_SECONDS,
                        help="the time limit for one run (default %(default)s)")
    parser.add_argument("--reports-dir", type=Path,
                        help="where to keep every run's report (default: a new temporary folder)")
    parser.add_argument("--jobs", type=_whole_number_from_1, default=prompt_evals.DEFAULT_JOBS,
                        help="runs made side by side (default %(default)s)")
    return parser


def _options(argv: list[str]) -> Options:
    parsed = _parser().parse_args(argv)
    if parsed.role not in prompt_evals.ROLES:
        raise NotRun(f"There is no role '{parsed.role}' to evaluate. "
                     f"The roles are: {', '.join(prompt_evals.ROLES)}.")
    if parsed.effort is not None and parsed.effort not in agents.EFFORT_LEVELS:
        raise NotRun(f"--effort must be one of {', '.join(agents.EFFORT_LEVELS)}, not '{parsed.effort}'.")
    return Options(**vars(parsed))


def _selected_cases(options: Options) -> list[Case]:
    try:
        role_cases = cases.cases_for(options.role)
    except CaseUnreadable as unreadable:
        raise NotRun(str(unreadable)) from None
    if not role_cases:
        raise NotRun(f"There are no cases for {options.role}.")
    if options.case is None:
        return role_cases
    chosen = [case for case in role_cases if case.name == options.case]
    if not chosen:
        raise NotRun(f"There is no case '{options.case}' for {options.role}. "
                     f"Its cases are: {', '.join(case.name for case in role_cases)}.")
    return chosen


def _prompt_file(options: Options) -> Path:
    return options.prompt or prompt_evals.AGENTS_DIR / f"{options.role}.md"


def _role_definition(prompt_file: Path) -> dict:
    try:
        text = prompt_file.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError):
        raise NotRun(f"The prompt file {prompt_file} is missing or cannot be read.") from None
    try:
        return dispatch.role_definition(text)
    except dispatch.RoleFileRefused as refused:
        raise NotRun(f"The prompt file {prompt_file} cannot be used: {refused}.") from None


def _shown(prompt_file: Path) -> str:
    """The prompt file as the header names it: relative to the checkout
    when it is inside it."""
    resolved = prompt_file.resolve()
    if prompt_evals.REPO_ROOT in resolved.parents:
        return str(resolved.relative_to(prompt_evals.REPO_ROOT))
    return str(prompt_file)


def _relay_homes() -> list[Path]:
    return [Path(settings.RELAY_HOME).resolve(), (Path.home() / "Projects" / ".relay").resolve()]


def _refuse_reports_in_relays_home(options: Options) -> None:
    """The reports are never kept inside a Relay home."""
    if options.reports_dir is None:
        return
    wanted = options.reports_dir.resolve()
    for home in _relay_homes():
        if wanted == home or home in wanted.parents:
            raise NotRun(f"The reports folder {options.reports_dir} is inside Relay's home {home}; "
                         f"name a folder outside it.")


def _reports_dir(options: Options) -> Path:
    """The folder the reports are kept in, made now."""
    if options.reports_dir is None:
        return Path(tempfile.mkdtemp(prefix="relay-prompt-evals-"))
    wanted = options.reports_dir.resolve()
    try:
        wanted.mkdir(parents=True, exist_ok=True)
    except OSError:
        raise NotRun(f"The reports folder {options.reports_dir} could not be made.") from None
    return wanted


def _check_every_case_builds(selected: list[Case], work_root: Path) -> None:
    """Build and remove a workspace for each case, so a change that does
    not apply stops everything before the first model run."""
    for case in selected:
        try:
            workspaces.build(case, work_root, 0).remove()
        except CaseUnreadable as unreadable:
            raise NotRun(str(unreadable)) from None


class _Printer:
    """Prints each line and keeps it for summary.txt in the reports folder."""

    def __init__(self, reports_dir: Path):
        self._kept = reports_dir / SUMMARY_FILE
        self._kept.write_text("", encoding="utf-8")

    def __call__(self, lines: list[str]) -> None:
        for line in lines:
            print(line, flush=True)
        with open(self._kept, "a", encoding="utf-8") as kept:
            kept.writelines(f"{line}\n" for line in lines)


def _run(options: Options, selected: list[Case], role_definition: dict, reports_dir: Path,
         work_root: Path) -> int:
    say = _Printer(reports_dir)
    say(summary.header_lines(options.role, _shown(_prompt_file(options)), options.model,
                             options.effort, options.runs, len(selected)))
    name_width = max(len(case.name) for case in selected)
    passed_cases = []

    def case_finished(case: Case, results: list) -> None:
        passed_cases.append(summary.case_passed(results))
        say(summary.case_lines(case, results, name_width))

    live = runner.LiveRoles()
    run_settings = runner.RunSettings(role_definition, options.model, options.effort,
                                      options.timeout_seconds, reports_dir, work_root)
    run = partial(runner.run_one, run_settings=run_settings, live=live)
    interrupted = runner.run_all(options.jobs, selected, options.runs, run, case_finished, live)
    if interrupted:
        say([summary.interrupted_line(live.started, len(selected) * options.runs)])
    say(summary.result_lines(sum(passed_cases), len(passed_cases), len(selected), reports_dir))
    every_case_passed = len(passed_cases) == len(selected) and all(passed_cases)
    return EXIT_PASSED if every_case_passed else EXIT_FAILED


def _main(argv: list[str]) -> int:
    options = _options(argv)
    selected = _selected_cases(options)
    if options.list_only:
        print("\n".join(summary.list_lines(selected, options.runs)))
        return EXIT_PASSED
    role_definition = _role_definition(_prompt_file(options))
    _refuse_reports_in_relays_home(options)
    work_root = Path(tempfile.mkdtemp(prefix="relay-work-"))
    try:
        _check_every_case_builds(selected, work_root)
        if shutil.which(CLAUDE) is None:
            raise NotRun(f"The {CLAUDE} command was not found, so no case was run.")
        reports_dir = _reports_dir(options)
        return _run(options, selected, role_definition, reports_dir, work_root)
    finally:
        shutil.rmtree(work_root, ignore_errors=True)


def main(argv: list[str]) -> int:
    try:
        return _main(argv)
    except NotRun as not_run:
        print(not_run)
        return EXIT_NOT_RUN
    except SystemExit as stopped:  # argparse: --help, or an argument it refused
        return stopped.code if isinstance(stopped.code, int) else EXIT_NOT_RUN
