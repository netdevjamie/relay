"""`relay init` and `relay new`: from an installed Relay to a first task.

`init` prepares the ledger, writes the project's profile and registers it.
`new` writes a task's brief and, with `--start`, gives the task a branch
and a worktree of its own and starts it.

Both say what they are about to do, never overwrite a file, and never
commit, push or start a role that was not asked for.
"""

import argparse
import json
import os
import re
import shlex
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path

import commands
import db
import project_profile
import registry
import run_state
import settings
import sizing
import task_lock
from settings import _CLI_CMD

PROFILE = Path(".relay") / "profile.yaml"
WORKTREES = "worktrees"
READ_LIMIT = 256 * 1024


# ---------------------------------------------------------------------------
# How a project runs its tests
# ---------------------------------------------------------------------------

@dataclass(frozen=True)
class Guess:
    """A test command, and the file that suggested it."""
    command: str
    because: str


def _text(path: Path) -> str:
    """The start of a file, or nothing when it cannot be read as text."""
    try:
        with open(path, encoding="utf-8") as file:
            return file.read(READ_LIMIT)
    except (OSError, UnicodeDecodeError):
        return ""


def _npm_test(repo: Path) -> Guess | None:
    try:
        script = json.loads(_text(repo / "package.json"))["scripts"]["test"]
    except (ValueError, KeyError, TypeError, RecursionError):
        return None
    if not isinstance(script, str) or "no test specified" in script:
        return None  # what `npm init` writes when a project has no tests
    for lock, command in (("pnpm-lock.yaml", "pnpm test"), ("yarn.lock", "yarn test"), ("bun.lock", "bun run test")):
        if (repo / lock).exists():
            return Guess(command, f"package.json has a test script and there is a {lock}")
    return Guess("npm test", "package.json has a test script")


def _python_tests(repo: Path) -> Guess | None:
    for name in ("pytest.ini", "conftest.py"):
        if (repo / name).exists():
            return Guess("python3 -m pytest -q", f"there is a {name}")
    for name in ("pyproject.toml", "setup.cfg", "tox.ini", "requirements-dev.txt", "requirements.txt"):
        if "pytest" in _text(repo / name):
            return Guess("python3 -m pytest -q", f"{name} mentions pytest")
    beside = sorted(repo.glob("test_*.py"))
    if beside:
        return Guess("python3 -m unittest -q", f"{beside[0].name} is a Python test file")
    if not any(repo.glob("tests/test_*.py")):
        return None
    if (repo / "tests" / "__init__.py").exists():
        return Guess("python3 -m unittest discover -q", "tests/ is a Python test package")
    return Guess("python3 -m unittest discover -q -s tests", "tests/ holds Python test files")


def guess_test_command(repo: Path) -> Guess | None:
    """The project's test command, from the files at its top. A guess the
    owner is shown and can replace. Nothing is run to find it."""
    for name, command in (("Cargo.toml", "cargo test"), ("go.mod", "go test ./..."),
                          ("Package.swift", "swift test"), ("mix.exs", "mix test"),
                          ("deno.json", "deno test")):
        if (repo / name).exists():
            return Guess(command, f"there is a {name}")
    found = _npm_test(repo) or _python_tests(repo)
    if found:
        return found
    if any(repo.glob("*.sln")) or any(repo.glob("*.slnx")):
        return Guess("dotnet test", "there is a .NET solution")
    if re.search(r"^test\s*:", _text(repo / "Makefile"), re.MULTILINE):
        return Guess("make test", "the Makefile has a test target")
    return None


# ---------------------------------------------------------------------------
# relay init
# ---------------------------------------------------------------------------

def profile_text(test_command: str, test_report: str | None = None) -> str:
    fields = {"schema_version": 1, "commands": {"test": test_command}}
    if test_report:
        fields["test_report"] = test_report
    return ("# What Relay needs to know about this project. Every field: docs/profile.md in Relay.\n"
            + settings.dump_yaml(fields))


PYTEST = "python3 -m pytest -q"
TEST_REPORT = ".relay/test-report.xml"


def _git_says(folder: Path, *arguments: str) -> bool:
    return subprocess.run(["git", "-C", str(folder), *arguments], capture_output=True).returncode == 0


def _has_commits(repo: Path) -> bool:
    return _git_says(repo, "rev-parse", "--verify", "--quiet", "HEAD")


def _git_top(folder: Path) -> Path | None:
    done = subprocess.run(["git", "-C", str(folder), "rev-parse", "--show-toplevel"],
                          capture_output=True, text=True)
    return Path(done.stdout.strip()) if done.returncode == 0 else None


def prepare_ledger() -> str:
    """Create the ledger on a new install. A home that already holds tasks
    is never given an empty one: that is a ledger gone missing."""
    config = settings.load_config()
    if not settings._sqlite_enabled(config):
        return "tasks are kept in files, as the config says"
    path = settings._db_path()
    if path.exists():
        return f"ready ({path})"
    if settings.TASKS_DIR.is_dir() and any(settings.TASKS_DIR.glob("*/run.yaml")):
        raise db.DatabaseMissing(
            f"There are tasks in {settings.TASKS_DIR} but no ledger at {path}. Relay will not start an "
            f"empty one over them. Restore the ledger, or read about '{_CLI_CMD} recover' in docs/commands.md.")
    path.parent.mkdir(parents=True, exist_ok=True)
    settings.configure_ledger()
    db.init_database(path).close()
    return f"created {path}"


def _ask(question: str, default: str | None) -> str | None:
    shown = f" [{default}]" if default else ""
    try:
        answer = input(f"{question}{shown}: ").strip()
    except EOFError:
        answer = ""
    return answer or default


def _ask_for_the_test_command(guess: str | None) -> str | None:
    """A yes keeps the guess. A no is not a command, so it asks again."""
    while True:
        answer = _ask("  Test command", guess)
        if answer and answer.lower() in ("y", "yes") and guess:
            return guess
        if not answer or answer.lower() not in ("y", "yes", "n", "no"):
            return answer
        print("  Type the command that runs this project's tests, or press Ctrl+C to leave.")


def _new_file(path: Path, text: str) -> None:
    """Never through a link, and never over a file that is there."""
    with open(path, "x", encoding="utf-8") as file:
        file.write(text)


def _write_profile(repo: Path, given: str | None, interactive: bool) -> str | None:
    """Write the profile when the repo has none. Returns what stops Relay
    from testing this project, or None."""
    path = repo / PROFILE
    if path.is_symlink() or path.parent.is_symlink():
        return f"{PROFILE} or its folder is a link. Relay writes only inside the project"
    if path.exists():
        report = project_profile.load_profile(repo)
        if report.valid:
            print(f"  Profile:  {PROFILE} is already there and valid. Left as it is.")
            return None
        return f"{PROFILE} is already there but not valid: {'; '.join(report.errors)}"
    guess = None if given else guess_test_command(repo)
    command = given or (guess.command if guess else None)
    if guess:
        print(f"  Tests:    `{guess.command}` ({guess.because})")
    if interactive and not given:
        command = _ask_for_the_test_command(command)
    if not command:
        return ("no test command was found. Relay runs your tests itself, so it needs one: "
                f"run '{_CLI_CMD} init --test-command \"...\"'")
    path.parent.mkdir(exist_ok=True)
    counted = command == PYTEST
    if counted:
        # A report lets Relay notice when no test ran, or fewer than before.
        command = f"{PYTEST} --junitxml={TEST_REPORT}"
        ignored = path.parent / ".gitignore"
        if not ignored.exists():
            _new_file(ignored, f"{Path(TEST_REPORT).name}\n")
    _new_file(path, profile_text(command, TEST_REPORT if counted else None))
    print(f"  Profile:  wrote {PROFILE} with the test command `{command}`")
    if not counted:
        print("            Name a test_report in it as well and Relay notices when fewer tests run than before "
              "(docs/profile.md).")
    return None


def cmd_init(folder: Path, alias: str | None, test_command: str | None, interactive: bool) -> int:
    repo = _git_top(folder) if folder.is_dir() else None
    if repo is None:
        print(f"Error: {folder} is not in a git repository. Relay works on branches and commits.")
        if folder.resolve() != Path.home().resolve():
            print(f"  Start one with: git init {shlex.quote(str(folder))}")
        return 1
    alias = alias or re.sub(r"[^A-Za-z0-9._-]+", "-", repo.name).strip("-._") or "project"
    known = registry.projects().get(alias)
    if known is not None and known.resolve() != repo.resolve():
        print(f"Error: '{alias}' is already the name of {known}. Choose another with --alias.")
        return 1
    print(f"Setting up {repo.name} as '{alias}'")
    print(f"  Ledger:   {prepare_ledger()}")
    problem = _write_profile(repo, test_command, interactive)
    if problem:
        print(f"\nNot finished: {problem}.")
        return 1
    registry.register(repo, alias, may_move=False)
    print(f"  Project:  {alias} -> {repo}")
    print(f"""
What Relay will do here
  - Run the test command above on this machine, in each task's own checkout.
  - Start a Claude Code role only when you add --auto, or press Run in the dashboard. That role
    may edit files and run commands without asking you first. See docs/security.md.
  - Never push, merge or deploy by itself.

Next
  1. Commit what is new:       .relay/ and {registry.REPO_MARKER}
  2. Describe some work:       {_CLI_CMD} new my-first-task --repo {alias} --goal "What should change"
  3. Watch it:                 {_CLI_CMD} dashboard""")
    if not _has_commits(repo):
        print("\nThis repository has no commits yet. A task's branch starts from one, so make the first before step 2.")
    return 0


# ---------------------------------------------------------------------------
# relay new
# ---------------------------------------------------------------------------

class NotCreated(Exception):
    """Why the task was not made."""


def _one_line(text: str) -> str:
    return " ".join(text.split())


def brief_text(title: str, goal: str, criteria: list[str], repo: str, size: str, risky: str,
               deploy: str) -> str:
    listed = "\n".join(f"- [ ] {line}" for line in criteria)
    return (f"---\nsize: {size}\nrisky: {risky}\ndeploy: {deploy}\n---\n"
            f"# Task Brief: {title}\n\n**Target Repo:** {repo}\n\n"
            f"## Goal\n{goal.strip()}\n\n## Acceptance Criteria\n"
            f"{listed or '- [ ] The goal above is met, and a test proves it.'}\n")


def create_brief(task_id: str, *, repo: str, goal: str, title: str | None = None,
                 criteria: tuple[str, ...] = (), size: str = "feature", risky: str = "yes",
                 deploy: str = "no") -> Path:
    """Write a new task's brief. Refuses to replace one."""
    try:
        commands.sanitize_task_id(task_id)
    except ValueError as problem:
        raise NotCreated(str(problem)) from None
    known = registry.projects()
    if repo not in known:
        raise NotCreated(f"'{repo}' is not a registered project (registered: {', '.join(known) or 'none yet'})")
    folder = settings.TASKS_DIR / task_id
    brief = folder / "brief.md"
    if not goal.strip():
        raise NotCreated("say what should change with --goal")
    if sizing.size_word(size) is None or risky not in ("yes", "no") or deploy not in ("yes", "no"):
        raise NotCreated("size is fix, feature or project; risky and deploy are yes or no")
    words = _one_line(title or task_id.replace("-", " ").replace("_", " ").capitalize())
    lines = [_one_line(line) for line in criteria if line.strip()]
    text = brief_text(words, goal, lines, repo, size, risky, deploy)
    if brief.exists() or brief.is_symlink():
        if not brief.is_symlink() and _text(brief) == text:
            return brief  # the same request again, after something stopped it part way
        raise NotCreated(f"'{task_id}' is taken: it already has a brief. Pick another name, or start the task "
                         f"that has it: {_CLI_CMD} new {task_id} --repo {repo} --start")
    folder.mkdir(parents=True, exist_ok=True)
    _new_file(brief, text)
    return brief


def _start_from(task_id: str, repo: str) -> tuple[Path, str, Path]:
    """(the project's folder, the branch a task starts from, where its worktree goes), or NotCreated
    with why it cannot start. Checked before anything is written."""
    folder = registry.projects()[repo]
    if not _has_commits(folder):
        raise NotCreated(f"{repo} has no commits yet, and a task's branch starts from one. "
                         f"Commit your work and {PROFILE}, then try again")
    try:
        base = commands._default_base(folder)
    except commands.CheckoutError as problem:
        raise NotCreated(f"{str(problem).split(';')[0]}. Relay looks for origin's default branch, then main, then "
                         f"master. For another, make the worktree yourself and use '{_CLI_CMD} start --base'") from None
    if (folder / PROFILE).is_file() and not _git_says(folder, "cat-file", "-e", f"{base.ref}:{PROFILE}"):
        pushed = " and push it" if base.name.startswith("origin/") else ""
        raise NotCreated(f"{PROFILE} is in {repo} but not on {base.name}, so the task's branch would not have it "
                         f"and Relay could not run the tests. Commit it{pushed}, then try again")
    path = settings.RELAY_HOME / WORKTREES / repo / task_id
    if not _is_its_worktree(path, task_id, folder):
        if path.exists():
            raise NotCreated(f"{path} already exists and is not this task's worktree")
        if _git_says(folder, "show-ref", "--verify", "--quiet", f"refs/heads/{task_id}"):
            raise NotCreated(f"{repo} already has a branch named {task_id}. Pick another name for the task")
    return folder, base.name, path


def _is_its_worktree(path: Path, task_id: str, folder: Path) -> bool:
    """Whether an earlier try made it: a worktree of this project, on the task's branch."""
    def told(where: Path, *arguments: str) -> str:
        return subprocess.run(["git", "-C", str(where), "rev-parse", "--path-format=absolute", *arguments],
                              capture_output=True, text=True).stdout.strip()
    return (path.is_dir() and _git_top(path) == path.resolve()
            and told(path, "--git-common-dir") == told(folder, "--git-common-dir")
            and told(path, "--symbolic-full-name", "HEAD") == f"refs/heads/{task_id}")


def make_worktree(task_id: str, repo: str) -> Path:
    """A worktree for the task on a new branch named after it, from the
    project's default branch, inside Relay's home. Relay never removes it."""
    folder, base, path = _start_from(task_id, repo)
    if path.exists():
        return path
    path.parent.mkdir(parents=True, exist_ok=True)
    done = subprocess.run(["git", "-C", str(folder), "worktree", "add", "--quiet", "--no-track",
                           "-b", task_id, str(path), base], capture_output=True, text=True)
    if done.returncode:
        raise NotCreated(f"git could not make the worktree: {done.stderr.strip()}")
    return path


def cmd_new(args) -> int:
    try:
        commands.sanitize_task_id(args.task_id)
        # From here to the first role, so two of these cannot both start it.
        with task_lock.held(settings.TASKS_DIR.parent, args.task_id):
            return _new(args)
    except (NotCreated, ValueError) as problem:
        print(f"Error: {problem}.")
    except task_lock.TaskBusy:
        print(f"Error: another relay command is working on {args.task_id}. Try again when it has finished.")
    return 1


def _new(args) -> int:
    config = settings.load_config()
    known = args.repo in registry.projects()
    if args.start and known:
        if run_state.load_run_state(args.task_id, config) is not None:
            raise NotCreated(f"'{args.task_id}' is taken: that task has already started")
        _start_from(args.task_id, args.repo)
    if args.start and known and not args.goal and (settings.TASKS_DIR / args.task_id / "brief.md").is_file():
        print(f"Using the brief {args.task_id} already has.")
    else:
        brief = create_brief(args.task_id, repo=args.repo, goal=args.goal or "", title=args.title,
                             criteria=tuple(args.criterion), size=args.size, risky=args.risky,
                             deploy=args.deploy)
        print(f"Wrote the brief: {brief}")
    if not args.start:
        print("  Read it over, then start the task on a branch of its own:")
        print(f"    {_CLI_CMD} new {args.task_id} --repo {args.repo} --start")
        return 0
    worktree = make_worktree(args.task_id, args.repo)
    print(f"  Checkout: {worktree} (branch {args.task_id})")
    rc = commands.cmd_start(args.task_id, args.auto, config, repo=args.repo, worktree=str(worktree))
    if rc == 0 and args.auto:
        print(f"\nNext: {_CLI_CMD} run {args.task_id}")
    return rc


# ---------------------------------------------------------------------------
# Command lines
# ---------------------------------------------------------------------------

def run_init(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(prog=f"{_CLI_CMD} init", description="Set up a project for Relay.")
    parser.add_argument("path", nargs="?", default=os.getcwd(), help="the project (default: this folder)")
    parser.add_argument("--alias", help="the project's short name (default: its folder's name)")
    parser.add_argument("--test-command", help="how the project runs its tests (default: worked out from its files)")
    parser.add_argument("--yes", action="store_true", help="ask nothing; take what Relay works out")
    args = parser.parse_args(argv)
    try:
        return cmd_init(Path(args.path).expanduser(), args.alias, args.test_command,
                        interactive=sys.stdin.isatty() and not args.yes)
    except (db.DatabaseUnavailable, registry.RegistryError, OSError) as problem:
        print(f"Error: {problem}")
        return 1


def run_new(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(prog=f"{_CLI_CMD} new",
                                     description="Write a task's brief, and optionally start it.")
    parser.add_argument("task_id", help="a short name, such as add-dark-mode; also the branch's name")
    parser.add_argument("--repo", required=True, help="the registered project it is for")
    parser.add_argument("--goal", help="what should change, in a sentence or two")
    parser.add_argument("--title", help="the brief's title (default: from the name)")
    parser.add_argument("--criterion", action="append", default=[], metavar="TEXT",
                        help="something that must be true when it is done; repeat for more")
    parser.add_argument("--size", default="feature", choices=["fix", "feature", "project"])
    parser.add_argument("--risky", default="yes", choices=["yes", "no"],
                        help="yes adds the Tester and Security (default yes)")
    parser.add_argument("--deploy", default="no", choices=["yes", "no"])
    parser.add_argument("--start", action="store_true", help="make a branch and worktree for it and start it")
    parser.add_argument("--auto", action="store_true",
                        help="with --start: run the roles, instead of printing the first prompt")
    args = parser.parse_args(argv)
    if args.auto and not args.start:
        parser.error("--auto needs --start")
    try:
        return cmd_new(args)
    except (db.DatabaseUnavailable, registry.RegistryError) as problem:
        print(f"Error: {problem}")
        return 1
