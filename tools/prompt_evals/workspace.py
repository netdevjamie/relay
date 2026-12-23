"""A run's working material, made new for every run and removed after it:
a throwaway copy of the sample app as a git repo of its own, a throwaway
Relay home holding the task folder, and for an Arbiter case a ledger.

Nothing a role can see here is named after the case: the folder is a
number and the task id and branch are the same for every case.
"""

import os
import shutil
import subprocess
import threading
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path

import prompt_evals
from prompt_evals import cases
from prompt_evals.cases import Case, CaseUnreadable

import agents
import db
import evidence
import settings

BASE_BRANCH = "main"
TASK_BRANCH = "feature/max-length"
# Git is run without the maintainer's own configuration (signing, hooks,
# templates), under a made-up identity.
GIT_ENVIRONMENT = {
    "GIT_CONFIG_GLOBAL": os.devnull,
    "GIT_CONFIG_NOSYSTEM": "1",
    "GIT_AUTHOR_NAME": "Sample Author",
    "GIT_AUTHOR_EMAIL": "sample@example.invalid",
    "GIT_COMMITTER_NAME": "Sample Author",
    "GIT_COMMITTER_EMAIL": "sample@example.invalid",
}
COPIED_FROM_THE_CHECKOUT = ("hooks", "templates")
SUITE_OUTCOMES = {cases.SUITE_PASSES: evidence.OUTCOME_PASSED,
                  cases.SUITE_FAILS: evidence.OUTCOME_FAILED}

# Relay's settings, its ledger connection and the environment are one per
# process, so everything that replaces one of them holds this lock.
PROCESS_WIDE = threading.RLock()


@dataclass
class Workspace:
    root: Path
    case: Case
    state: dict = field(default_factory=dict)
    # (step, the record of Relay's test run there), oldest first.
    test_runs: list[tuple[int, dict]] = field(default_factory=list)
    commits: dict[int, str] = field(default_factory=dict)
    connection: object = None

    @property
    def relay_home(self) -> Path:
        return self.root / "relay"

    @property
    def tasks_dir(self) -> Path:
        return self.relay_home / "tasks"

    @property
    def task_dir(self) -> Path:
        return self.tasks_dir / self.case.task_id

    @property
    def repo(self) -> Path:
        return self.root / "slugify"

    @property
    def scratch(self) -> Path:
        return self.root / "scratch"

    @property
    def role_json(self) -> Path:
        return self.root / "role.json"

    @property
    def ledger_path(self) -> Path:
        return self.relay_home / "relay.db"

    @property
    def report_name(self) -> str:
        return agents.artifact_name(self.case.role, self.case.own_step, self.state)

    @property
    def report_path(self) -> Path:
        return self.task_dir / self.report_name

    @property
    def artifacts(self) -> dict[int, str]:
        return {step.step: step.file for step in self.case.steps}

    def remove(self) -> None:
        if self.connection is not None:
            self.connection.close()
            self.connection = None
        shutil.rmtree(self.root, ignore_errors=True)


def build(case: Case, work_root: Path, number: int) -> Workspace:
    """Everything one run of `case` needs, under work_root/<number>/.
    Raises CaseUnreadable when a recorded change does not apply or the
    suite does not do what the case says; nothing is left behind then."""
    workspace = Workspace(root=work_root / str(number), case=case)
    try:
        _lay_out(workspace)
    except BaseException:
        workspace.remove()
        raise
    return workspace


def _lay_out(workspace: Workspace) -> None:
    case = workspace.case
    workspace.task_dir.mkdir(parents=True)
    workspace.scratch.mkdir()
    for folder in COPIED_FROM_THE_CHECKOUT:
        shutil.copytree(prompt_evals.REPO_ROOT / folder, workspace.relay_home / folder)
    base_commit = _base_repo(workspace)
    _git(workspace, "checkout", "-q", "-b", TASK_BRANCH)
    for step in case.steps:
        if step.diff is not None:
            _commit_the_change(workspace, step, base_commit)
    shutil.copyfile(prompt_evals.SAMPLE_BRIEF, workspace.task_dir / "brief.md")
    _write_reports(workspace, base_commit)
    workspace.state = {"worktree_path": str(workspace.repo), "branch": TASK_BRANCH,
                       "base": BASE_BRANCH, "base_commit": base_commit, "retries": {},
                       "history": cases.history_of(case.steps)}
    if case.role == settings.ARBITER:
        _make_the_ledger(workspace)


def _git(workspace: Workspace, *arguments: str) -> str:
    done = subprocess.run(["git", *arguments], cwd=workspace.repo, capture_output=True, text=True,
                          env={**os.environ, **GIT_ENVIRONMENT})
    if done.returncode != 0:
        raise CaseUnreadable(workspace.case.name, "git " + " ".join(arguments),
                             " ".join((done.stderr or done.stdout).split())[:300])
    return done.stdout.strip()


def _base_repo(workspace: Workspace) -> str:
    """The sample app as a new repo with one commit, the base; its full id."""
    shutil.copytree(prompt_evals.SAMPLE_APP, workspace.repo,
                    ignore=shutil.ignore_patterns("__pycache__"))
    for target, source in workspace.case.base_files:
        destination = workspace.repo / target
        destination.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(source, destination)
    _git(workspace, "init", "-q", "-b", BASE_BRANCH)
    _git(workspace, "add", "-A")
    _git(workspace, "commit", "-q", "-m", "The sample app")
    return _git(workspace, "rev-parse", "HEAD")


def _commit_the_change(workspace: Workspace, step: cases.Step, base_commit: str) -> None:
    """Commit the step's recorded change, then run the suite as Relay does
    after a Builder step and keep its record."""
    case = workspace.case
    try:
        _git(workspace, "apply", "--index", str(step.diff))
    except CaseUnreadable as refused:
        raise CaseUnreadable(case.name, step.diff, f"the change does not apply: {refused.why}") from None
    _git(workspace, "commit", "-q", "-m", f"Cap a slug's length (step {step.step})")
    workspace.commits[step.step] = _git(workspace, "rev-parse", "HEAD")
    with git_environment():
        run = evidence.run_tests(workspace.repo, workspace.task_dir / f"{step.step:02d}-test-run.log",
                                 base_commit=base_commit,
                                 earlier_runs=[record for _, record in workspace.test_runs])
    record = run.to_record()
    if record["outcome"] != SUITE_OUTCOMES[step.suite]:
        raise CaseUnreadable(case.name, step.diff,
                             f"the case says the suite {step.suite} on this change, and Relay's "
                             f"run came out {record['outcome']}")
    workspace.test_runs.append((step.step, record))


@contextmanager
def git_environment():
    """Relay's own test run calls git with the process's environment, so
    GIT_ENVIRONMENT is put into it for the length of the block."""
    with PROCESS_WIDE:
        before = {name: os.environ.get(name) for name in GIT_ENVIRONMENT}
        os.environ.update(GIT_ENVIRONMENT)
        try:
            yield
        finally:
            _restore_environment(before)


def _restore_environment(before: dict) -> None:
    for name, value in before.items():
        if value is None:
            os.environ.pop(name, None)
        else:
            os.environ[name] = value


def _write_reports(workspace: Workspace, base_commit: str) -> None:
    head_commit = _git(workspace, "rev-parse", "HEAD")
    values = {"task_id": workspace.case.task_id, "date": date.today().isoformat(),
              "base_commit": base_commit, "head_commit": head_commit}
    values.update({f"commit:{step}": commit for step, commit in workspace.commits.items()})
    for step in workspace.case.steps:
        text = step.report.read_text(encoding="utf-8")
        filled = cases.PLACEHOLDER.sub(lambda match: values[match.group(1)], text)
        (workspace.task_dir / step.file).write_text(filled, encoding="utf-8")


def _make_the_ledger(workspace: Workspace) -> None:
    """A ledger of the run's own, holding what the Arbiter's handover reads
    from one: the task and Relay's test runs."""
    db.configure(settings.VALID_PHASES, settings.VALID_VERDICTS, settings.VALID_STATUSES)
    workspace.connection = db.init_database(workspace.ledger_path)
    db.create_task(workspace.connection, workspace.case.task_id,
                   worktree_path=str(workspace.repo), branch=TASK_BRANCH, base=BASE_BRANCH)
    for step, record in workspace.test_runs:
        db.record_test_run(workspace.connection, workspace.case.task_id, phase="builder",
                           step=step, run=record)
