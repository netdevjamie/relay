"""What a repo's own files say about its tests: the likely command that
runs them, and how many a finished run says it ran.

Both read text Relay did not write (a repo's files, a command's output), so
both are bounded and neither runs anything. A command found here is a
proposal: repo_tests.py writes it into a draft profile, and Relay runs it
only once the owner has accepted it.
"""
from __future__ import annotations

import json
import os
import re
import shlex
import subprocess
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path, PurePosixPath

# The most of one file that is read, and the most files of a repo looked at.
MAX_FILE_BYTES = 512 * 1024
MAX_FILES = 50_000
# Folders whose files are not the repo's own, even when they are committed.
NOT_THE_REPOS = {"node_modules", "vendor", "third_party", "bin", "obj", "Pods"}
# How a Python repo's tests are run when they need pytest.
PYTEST = "python3 -m pytest -q"
GO = "go test ./..."
# What `npm init` writes for a package with no tests.
NPM_PLACEHOLDER = "no test specified"
# The lock file that says which tool runs a package's scripts; npm has none here.
PACKAGE_TOOLS = (("pnpm-lock.yaml", "pnpm test"), ("yarn.lock", "yarn test"),
                 ("bun.lockb", "bun run test"), ("bun.lock", "bun run test"))
# A line longer than this is no test runner's summary.
LONGEST_SUMMARY_LINE = 500


@dataclass(frozen=True)
class Found:
    """A command that looks like it runs the repo's tests, and the files
    that say so."""
    command: str
    source: str


class _Repo:
    """The repo's own files, by path from its root, shallowest first."""

    def __init__(self, folder: Path):
        self.folder = folder
        self.files = sorted(_listed_files(folder), key=lambda path: (path.count("/"), path))

    def named(self, name: str) -> list[str]:
        return [path for path in self.files if PurePosixPath(path).name == name]

    def text(self, path: str) -> str:
        """The start of the file, or "" for one that is not a plain file
        inside the repo (a link out of it, say)."""
        file = self.folder / path
        try:
            if not file.is_file() or not file.resolve().is_relative_to(self.folder.resolve()):
                return ""
            with open(file, "rb") as opened:
                return opened.read(MAX_FILE_BYTES).decode("utf-8", errors="replace")
        except (OSError, RuntimeError):
            return ""


def _listed_files(folder: Path) -> list[str]:
    """Every file git tracks or would add, or what is at the top of a folder
    that is no git repo. A name that cannot be shown to the owner exactly as
    it is never reaches a command."""
    try:
        listed = subprocess.run(["git", "ls-files", "-z", "--cached", "--others", "--exclude-standard"],
                                cwd=folder, capture_output=True)
        names = ([name.decode("utf-8", errors="replace") for name in listed.stdout.split(b"\0")[:MAX_FILES] if name]
                 if listed.returncode == 0 else [path.name for path in folder.iterdir()])
    except OSError:
        return []
    return [name for name in names
            if name.isprintable() and "\ufffd" not in name and not name.startswith("-")
            and not NOT_THE_REPOS & set(PurePosixPath(name).parts)]


def _in_folder_of(path: str, command: str) -> str:
    folder = PurePosixPath(path).parent
    return command if folder == PurePosixPath(".") else f"cd {shlex.quote(str(folder))} && {command}"


def _makefile(repo: _Repo) -> Found | None:
    for path in repo.named("Makefile"):
        if re.search(r"^test[ \t]*:(?!=)", repo.text(path), re.MULTILINE):
            return Found(_in_folder_of(path, "make test"), f"the test target in {path}")
    return None


def _package_json(repo: _Repo) -> Found | None:
    for path in repo.named("package.json"):
        try:
            package = json.loads(repo.text(path))
        except (ValueError, RecursionError):
            continue
        scripts = package.get("scripts") if isinstance(package, dict) else None
        script = scripts.get("test") if isinstance(scripts, dict) else None
        if isinstance(script, str) and script.strip() and NPM_PLACEHOLDER not in script:
            beside = str(PurePosixPath(path).parent / "x")[:-1]
            tool = next((command for lock, command in PACKAGE_TOOLS
                         if beside + lock in repo.files or lock in repo.files), "npm test")
            return Found(_in_folder_of(path, tool), f"scripts.test in {path}")
    return None


def _dotnet(repo: _Repo) -> Found | None:
    projects = [path for path in repo.files if path.endswith(".csproj")
                and re.search(r"Microsoft\.NET\.Test\.Sdk|<IsTestProject>\s*true", repo.text(path), re.IGNORECASE)]
    if not projects:
        return None
    return Found(" && ".join(f"dotnet test {shlex.quote(path)}" for path in projects), ", ".join(projects))


def _solution(repo: _Repo) -> Found | None:
    path = next((path for path in repo.files if "/" not in path and path.endswith((".sln", ".slnx"))), None)
    return Found("dotnet test", path) if path else None


def _by_its_marker(repo: _Repo) -> Found | None:
    """A toolchain with one way to run a project's tests, by its file at the top."""
    return next((Found(command, name) for name, command in MARKERS if name in repo.files), None)


def _swift(repo: _Repo) -> Found | None:
    for path in repo.named("Package.swift"):
        if ".testTarget(" in repo.text(path):
            return Found(_in_folder_of(path, "swift test"), f"the test target in {path}")
    return None


MARKERS = (("Cargo.toml", "cargo test"), ("go.mod", GO), ("Package.swift", "swift test"),
           ("mix.exs", "mix test"), ("deno.json", "deno test"))
PYTEST_CONFIG = (("pytest.ini", ""), ("conftest.py", ""), ("pyproject.toml", "pytest"), ("setup.cfg", "pytest"),
                 ("tox.ini", "pytest"), ("requirements-dev.txt", "pytest"), ("requirements.txt", "pytest"))


def _python(repo: _Repo) -> Found | None:
    config = next((name for name, says in PYTEST_CONFIG if name in repo.files and says in repo.text(name)), None)
    if config:
        return Found(PYTEST, config)
    tests = [path for path in repo.files if re.fullmatch(r"test_.*\.py|.*_test\.py", PurePosixPath(path).name)]
    by_unittest = []
    for path in tests:
        text = repo.text(path)
        if re.search(r"^\s*(?:import|from) pytest\b", text, re.MULTILINE):
            return Found(PYTEST, path)
        if re.search(r"^\s*(?:import|from) unittest\b", text, re.MULTILINE):
            by_unittest.append(path)
    if by_unittest:
        return Found(_unittest_command(repo, by_unittest), by_unittest[0])
    plain = next((path for path in tests if re.search(r"^def test_", repo.text(path), re.MULTILINE)), None)
    return Found(PYTEST, plain) if plain else None


def _unittest_command(repo: _Repo, tests: list[str]) -> str:
    folder = os.path.commonpath([str(PurePosixPath(path).parent) for path in tests])
    options = []
    if folder not in ("", "."):
        # A test package is found from the top, so its own imports work.
        options = [] if folder + "/__init__.py" in repo.files and "/" not in folder else ["-s", shlex.quote(folder)]
    elif all(PurePosixPath(path).name.startswith("test") for path in tests):
        return "python3 -m unittest -q"
    if not any(PurePosixPath(path).name.startswith("test") for path in tests):
        options += ["-p", "'*_test.py'"]
    return " ".join(["python3 -m unittest discover -q", *options])


_FINDERS: tuple[Callable[[_Repo], Found | None], ...] = (
    _by_its_marker, _package_json, _python, _solution, _makefile, _dotnet, _swift)


def find(folder: Path) -> list[Found]:
    """Every command that looks like it runs this repo's tests, the most
    likely first. Only reads files; [] when nothing says how."""
    repo = _Repo(Path(folder))
    by_command: dict[str, Found] = {}
    for finder in _FINDERS:
        found = finder(repo)
        if found:
            by_command.setdefault(found.command, found)
    return list(by_command.values())


# ---------------------------------------------------------------------------
# How many tests a run says it ran
# ---------------------------------------------------------------------------

# For each runner: its summary line (group 1 is the tests run, a later group
# any of those that were skipped or left out), and how several such lines add up. Swift
# prints a line per suite and again for the whole, so its largest counts.
_SUMMARIES: tuple[tuple[re.Pattern, Callable], ...] = tuple(
    (re.compile(pattern, re.MULTILINE), combine) for pattern, combine in (
        # unittest
        (r"^Ran (\d{1,9}) tests? in [^\n]*\n\n[A-Z ]+(?:\([^)\n]*skipped=(\d{1,9}))?", sum),
        # pytest
        (r"^[= ]*(?:[^\n]*, )?(\d{1,9}) passed\b[^\n]* in \d[\d.]*s\b", sum),
        # Jest, Vitest
        (r"^[ \t]*Tests:?[ \t]+(?:[^\n]*[ ,|])?(\d{1,9}) passed\b[^\n]*(?:\d total|\(\d+\))", sum),
        # Mocha
        (r"^[ \t]*(\d{1,9}) passing\b", sum),
        # cargo test
        (r"^test result: ok\. (\d{1,9}) passed\b", sum),
        # mix test
        (r"^(?:\d+ (?:doctests?|property|properties), )*(\d{1,9}) tests?, 0 failures"
         r"(?:, (\d{1,9}) excluded)?(?:, (\d{1,9}) skipped)?", sum),
        # deno test
        (r"^ok \| (\d{1,9}) passed\b", sum),
        # bun test
        (r"^[ \t]*(\d{1,9}) pass$", sum),
        # node --test
        (r"^(?:\S )?pass (\d{1,9})$", sum),
        # dotnet test, old and new
        (r"^[ \t]*Passed![ \t]+-[ \t]+Failed:[ \t]*\d+, Passed:[ \t]*(\d{1,9})", sum),
        (r"^[ \t]*Test summary:[^\n]* succeeded: (\d{1,9})", sum),
        # swift test: XCTest, Swift Testing
        (r"^[ \t]*Executed (\d{1,9}) tests?, with (?:(\d{1,9}) tests? skipped)?", max),
        (r"^[^\w\n]{0,3}Test run with (\d{1,9}) tests?\b[^\n]* passed", max),
    ))
# `go test -v` prints no total: a line for each test, and one for each package.
_GO_PASS = re.compile(r"^--- PASS: Test", re.MULTILINE)
_COLOUR = re.compile(r"\x1b\[[0-9;]*m")


def tests_counted_in(output: str) -> int | None:
    """How many tests a run's output says it ran, those skipped left out;
    None when no line of it is a summary Relay knows."""
    lines = _COLOUR.sub("", output).splitlines()
    text = "\n".join(line for line in lines if len(line) <= LONGEST_SUMMARY_LINE)
    counted = [combine(max(0, int(match[1]) - sum(int(left_out or 0) for left_out in match.groups()[1:]))
                       for match in matches)
               for pattern, combine in _SUMMARIES if (matches := list(pattern.finditer(text)))]
    if go_passes := len(_GO_PASS.findall(text)):
        counted.append(go_passes)
    return sum(counted) if counted else None
