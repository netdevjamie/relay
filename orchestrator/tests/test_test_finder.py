"""The test command Relay proposes for a repo, from its files, and the
number of tests a run's output says it ran."""

import json
import shlex
import sys
import time
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import test_finder
from tests.git_fixtures import git

PACKAGE = json.dumps({"scripts": {"test": "jest"}})
TEST_PROJECT = '<Project><PackageReference Include="Microsoft.NET.Test.Sdk" /></Project>'


@pytest.fixture
def repo(tmp_path) -> Path:
    path = tmp_path / "repo"
    path.mkdir()
    git(path, "init", "-q")
    return path


def write(repo: Path, files: dict[str, str]) -> None:
    for name, text in files.items():
        (repo / name).parent.mkdir(parents=True, exist_ok=True)
        (repo / name).write_text(text)


@pytest.mark.parametrize("files, command", [
    ({"package.json": PACKAGE}, "npm test"),
    ({"package.json": PACKAGE, "yarn.lock": ""}, "yarn test"),
    ({"package.json": PACKAGE, "pnpm-lock.yaml": ""}, "pnpm test"),
    ({"web app/package.json": PACKAGE}, "cd 'web app' && npm test"),
    ({"src/App.csproj": "<Project/>", "tests/App.Tests.csproj": TEST_PROJECT}, "dotnet test tests/App.Tests.csproj"),
    ({"a/A.csproj": TEST_PROJECT, "b/B.csproj": TEST_PROJECT}, "dotnet test a/A.csproj && dotnet test b/B.csproj"),
    ({"tests/test_a.py": "def test_a(): pass\n", "conftest.py": ""}, "python3 -m pytest -q"),
    ({"tests/test_a.py": "import pytest\n"}, "python3 -m pytest -q"),
    ({"test_a.py": "import unittest\n"}, "python3 -m unittest -q"),
    ({"tests/test_a.py": "from unittest import TestCase\n"}, "python3 -m unittest discover -q -s tests"),
    ({"a_test.py": "import unittest\n"}, "python3 -m unittest discover -q -p '*_test.py'"),
    ({"Makefile": "build:\n\ttrue\ntest: build\n\ttrue\n"}, "make test"),
    ({"Package.swift": 'targets: [.testTarget(name: "AppTests")]'}, "swift test"),
    ({"kit/Package.swift": 'targets: [.testTarget(name: "KitTests")]'}, "cd kit && swift test"),
    ({"Package.swift": ""}, "swift test"), ({"Cargo.toml": ""}, "cargo test"), ({"go.mod": ""}, "go test ./..."),
    ({"mix.exs": ""}, "mix test"), ({"deno.json": ""}, "deno test"), ({"App.sln": ""}, "dotnet test"),
    ({"requirements.txt": "pytest==8.0\n"}, "python3 -m pytest -q"),
    ({"test_a.py": "def test_a(): pass\n"}, "python3 -m pytest -q"),
    ({"tests/__init__.py": "", "tests/test_a.py": "import unittest\n"}, "python3 -m unittest discover -q"),
])
def test_the_command_is_read_from_what_the_repo_has(repo, files, command):
    write(repo, files)
    assert [found.command for found in test_finder.find(repo)] == [command]


@pytest.mark.parametrize("files", [
    {},
    {"README.md": "Run the tests."},
    {"package.json": json.dumps({"scripts": {"test": 'echo "Error: no test specified" && exit 1'}})},
    {"package.json": ""},
    {"package.json": '{"scripts": {"test": "je'},
    {"package.json": "[" * 200_000},
    {"package.json": '{"scripts": ["test"]}'},
    {"package.json": '{"scripts": {"test": 7}}'},
    {"node_modules/x/package.json": PACKAGE},
    {"Makefile": "test := 1\ntests:\n\ttrue\n"},
    {"src/App.csproj": "<Project/>"},
    {"test_data.py": "ROWS = []\n"},
])
def test_no_command_is_proposed_when_nothing_says_how_the_tests_run(repo, files):
    write(repo, files)
    assert test_finder.find(repo) == []


def test_every_command_found_is_named_the_most_likely_first(repo):
    write(repo, {"package.json": PACKAGE, "Makefile": "test:\n\ttrue\n", "t/T.csproj": TEST_PROJECT, "App.sln": ""})
    assert [found.command for found in test_finder.find(repo)] == [
        "npm test", "dotnet test", "make test", "dotnet test t/T.csproj"]


def test_a_file_that_is_not_text_or_far_too_long_is_read_no_further_than_the_limit(repo):
    (repo / "Makefile").write_bytes(b"\xff\xfe\x00" + b"x" * test_finder.MAX_FILE_BYTES + b"\ntest:\n")
    assert test_finder.find(repo) == []


def test_a_link_out_of_the_repo_is_not_read(repo, tmp_path):
    (tmp_path / "outside.json").write_text(PACKAGE)
    (repo / "package.json").symlink_to(tmp_path / "outside.json")
    assert test_finder.find(repo) == []


@pytest.mark.parametrize("folder", ["a;touch gone", "$(touch gone)", "it's"])
def test_a_folder_name_cannot_add_to_the_command(repo, folder):
    write(repo, {f"{folder}/package.json": PACKAGE})
    (found,) = test_finder.find(repo)
    assert shlex.split(found.command) == ["cd", folder, "&&", "npm", "test"]


def test_a_name_that_cannot_be_shown_is_left_out(repo):
    write(repo, {"a\u202eb/package.json": PACKAGE, "a\nb/package.json": PACKAGE})
    assert test_finder.find(repo) == []


def test_only_the_top_of_a_folder_that_is_not_a_git_repo_is_looked_at(tmp_path):
    write(tmp_path, {"web/package.json": PACKAGE})
    assert test_finder.find(tmp_path) == []
    write(tmp_path, {"package.json": PACKAGE})
    assert [found.command for found in test_finder.find(tmp_path)] == ["npm test"]


@pytest.mark.parametrize("output, count", [
    ("Ran 12 tests in 0.1s\n\nOK\n", 12),
    ("Ran 12 tests in 0.1s\n\nOK (skipped=12)\n", 0),
    ("Ran 0 tests in 0.000s\n\nNO TESTS RAN\n", 0),
    ("===== 3 passed, 1 skipped, 2 warnings in 0.12s =====\n", 3),
    ("12 passed in 65.12s (0:01:05)\n", 12),
    ("Test Suites: 2 passed, 2 total\nTests:       1 skipped, 5 passed, 6 total\n", 5),
    (" Test Files  2 passed (2)\n      Tests  7 passed | 1 skipped (8)\n", 7),
    ("\x1b[2m      Tests \x1b[22m \x1b[1m\x1b[32m7 passed\x1b[39m\x1b[22m (7)\n", 7),
    ("  8 passing (20ms)\n", 8),
    ("test result: ok. 4 passed; 0 failed; 1 ignored; 0 measured; 0 filtered out; finished in 0.00s\n"
     "test result: ok. 2 passed; 0 failed; 0 ignored; 0 measured; 0 filtered out; finished in 0.10s\n", 6),
    ("Finished in 0.03 seconds\n1 doctest, 9 tests, 0 failures, 2 excluded, 1 skipped\n", 6),
    ("\nok | 3 passed | 0 failed (12ms)\n", 3),
    (" 3 pass\n 0 fail\n", 3),
    ("--- PASS: TestOne (0.00s)\n    --- PASS: TestOne/part (0.00s)\n--- PASS: TestTwo (0.00s)\nPASS\nok  \tm\t0.2s\n", 2),
    ("# tests 5\n# pass 4\n# fail 0\n", 4),
    ("\u2139 tests 2\n\u2139 suites 0\n\u2139 pass 2\n\u2139 fail 0\n", 2),
    ("Passed!  - Failed:     0, Passed:     9, Skipped:     1, Total:    10, Duration: 1 s - A.dll\n"
     "Passed!  - Failed:     0, Passed:     2, Skipped:     0, Total:     2, Duration: 1 s - B.dll\n", 11),
    ("Test summary: total: 6, failed: 0, succeeded: 5, skipped: 1, duration: 2.1s\n", 5),
    ("\t Executed 2 tests, with 0 failures (0 unexpected) in 0.1 (0.1) seconds\n"
     "\t Executed 4 tests, with 1 test skipped and 0 failures (0 unexpected) in 0.1 (0.1) seconds\n", 3),
    ("Executed 0 tests, with 0 failures (0 unexpected) in 0.0 (0.0) seconds\n"
     "\u2714 Test run with 6 tests in 1 suite passed after 0.001 seconds.\n", 6),
    ("  8 passing (20ms)\n12 passed in 0.12s\n", 20),
])
def test_tests_are_counted_from_the_runners_own_summary(output, count):
    assert test_finder.tests_counted_in(output) == count


@pytest.mark.parametrize("output", ["", "all good\n", "3 files passed\n", "Ran 12 tests in", "9" * 50 + " passing\n",
                                    "5 passed in 0.1s".rjust(5000)])
def test_output_with_no_summary_gives_no_count(output):
    assert test_finder.tests_counted_in(output) is None


def test_a_huge_line_does_not_hold_the_count_up():
    started = time.monotonic()
    test_finder.tests_counted_in("1 passed, " * 200_000)
    test_finder.tests_counted_in(("Tests: " + "1 passed, " * 45 + "\n") * 4_000)
    assert time.monotonic() - started < 5
