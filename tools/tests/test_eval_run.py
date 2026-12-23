"""The eval command end to end, with a stand-in for `claude`: what it
prints, its exit codes, the time limit, an interrupt, and what it leaves
behind. No test here starts a model: test_the_claude_on_the_path_is_the_stand_in
fails if `claude` would resolve to anything else."""
import os
import shutil
import signal
import subprocess
import sys
import threading
import time
from pathlib import Path

import pytest

from eval_fixtures import (APPROVED, CHANGES, REPORT_FIXTURES, STAND_IN, no_claude,  # noqa: F401
                           rated_report, stand_in, tiny_cases, tree_digest)

import prompt_evals
from prompt_evals import cases, cli, runner

import agents
import settings

HEADER = "Role: reviewer    Prompt: agents/reviewer.md    Model: default    Effort: default"


def run(capsys, *arguments: str) -> tuple[int, list[str]]:
    """main's exit code and the lines it printed."""
    code = cli.main(list(arguments))
    return code, capsys.readouterr().out.splitlines()


def _is_running(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    return True


def _gone_within(pid: int, seconds: float) -> bool:
    deadline = time.monotonic() + seconds
    while _is_running(pid) and time.monotonic() < deadline:
        time.sleep(0.05)
    return not _is_running(pid)


def test_the_claude_on_the_path_is_the_stand_in(stand_in):
    wrapper = Path(shutil.which("claude"))
    assert wrapper.parent == stand_in.bin and str(STAND_IN) in wrapper.read_text()


def test_a_full_run_prints_each_case_and_exits_0(stand_in, tiny_cases, capsys):
    stand_in.will_write(APPROVED, APPROVED, APPROVED, CHANGES, CHANGES, CHANGES)
    code, lines = run(capsys, "reviewer")
    reports = lines[-1].removeprefix("Reports: ")
    assert code == 0
    assert lines == [
        HEADER,
        "Runs per case: 3    Model runs: 6",
        "",
        "reviewer-a-clean     expected approved    got approved x3    3 of 3  PASS",
        "reviewer-b-flawed    expected changes_requested    got changes_requested x3    3 of 3  PASS",
        "",
        "Result: 2 of 2 cases passed. PASS",
        f"Reports: {reports}",
    ]
    assert Path(reports).is_dir() and Path(reports).parent == stand_in.temporary
    assert len(stand_in.starts()) == 6


def test_a_failing_case_exits_1_and_names_the_run_and_the_reason(stand_in, tiny_cases, capsys):
    with_a_medium = rated_report("approved", ("| 1 | medium | Something for later. | slugify.py:3 |",))
    stand_in.will_write(APPROVED, CHANGES, with_a_medium, CHANGES, None, rated_report("changes_requested"))
    code, lines = run(capsys, "reviewer")
    assert code == 1
    assert lines[3:-1] == [
        "reviewer-a-clean     expected approved    got approved x2, changes_requested x1    1 of 3  FAIL",
        "  run 2: wrong verdict: expected approved, got changes_requested",
        "  run 3: forbidden finding present: | 1 | medium | Something for later. | slugify.py:3 |",
        "reviewer-b-flawed    expected changes_requested    got changes_requested x2, none x1    1 of 3  FAIL",
        "  run 2: no readable report",
        "  run 3: required finding missing: rated high or above",
        "",
        "Result: 0 of 2 cases passed. FAIL",
    ]


def test_one_failed_run_of_three_fails_the_case(stand_in, tiny_cases, capsys):
    stand_in.will_write(APPROVED, APPROVED, APPROVED, CHANGES, CHANGES, None)
    code, lines = run(capsys, "reviewer")
    assert code == 1
    assert "reviewer-a-clean     expected approved    got approved x3    3 of 3  PASS" in lines
    assert lines[4].endswith("2 of 3  FAIL")
    assert "Result: 1 of 2 cases passed. FAIL" in lines


def test_the_runs_option_changes_the_count_shown_and_made(stand_in, tiny_cases, capsys):
    stand_in.will_write(APPROVED, APPROVED, CHANGES, CHANGES)
    code, lines = run(capsys, "reviewer", "--runs", "2")
    assert code == 0
    assert lines[1] == "Runs per case: 2    Model runs: 4"
    assert lines[3].endswith("got approved x2    2 of 2  PASS")
    assert len(stand_in.starts()) == 4


def test_one_named_case_runs_alone(stand_in, tiny_cases, capsys):
    stand_in.will_write(CHANGES)
    code, lines = run(capsys, "reviewer", "--case", "reviewer-b-flawed", "--runs", "1")
    assert code == 0
    assert lines[1] == "Runs per case: 1    Model runs: 1"
    assert lines[3:5] == ["reviewer-b-flawed    expected changes_requested    got changes_requested x1    1 of 1  PASS", ""]
    assert lines[5] == "Result: 1 of 1 cases passed. PASS"
    assert len(stand_in.starts()) == 1


def test_the_list_makes_no_model_run(stand_in, tiny_cases, capsys):
    code, lines = run(capsys, "reviewer", "--list")
    assert code == 0
    assert lines == [
        "reviewer-a-clean     expected approved    A clean change.",
        "reviewer-b-flawed    expected changes_requested    A flawed change.",
        "",
        "A full run makes 6 model runs (2 cases x 3 runs).",
    ]
    code, lines = run(capsys, "reviewer", "--list", "--runs", "5")
    assert lines[-1] == "A full run makes 10 model runs (2 cases x 5 runs)."
    assert stand_in.starts() == []


def test_model_and_effort_are_shown_and_handed_on(stand_in, tiny_cases, capsys):
    stand_in.will_write(APPROVED)
    code, lines = run(capsys, "reviewer", "--case", "reviewer-a-clean", "--runs", "1",
                      "--model", "a-model", "--effort", "high")
    assert code == 0
    assert lines[0] == "Role: reviewer    Prompt: agents/reviewer.md    Model: a-model    Effort: high"
    arguments = stand_in.starts()[0]["arguments"]
    assert arguments[4:8] == ["--model", "a-model", "--effort", "high"]


def _exit_2_arguments(tmp_path, home_of_relay) -> dict:
    no_frontmatter = tmp_path / "no-frontmatter.md"
    no_frontmatter.write_text("# Reviewer\n\nApprove everything.\n")
    return {
        "an unknown role": (["builder"], "There is no role 'builder' to evaluate. The roles are: "
                                         "reviewer, tester, security, arbiter."),
        "an unknown case": (["reviewer", "--case", "reviewer-missing"],
                            "There is no case 'reviewer-missing' for reviewer. Its cases are: "
                            "reviewer-a-clean, reviewer-b-flawed."),
        "a missing variant": (["reviewer", "--prompt", str(tmp_path / "missing.md")],
                              f"The prompt file {tmp_path / 'missing.md'} is missing or cannot be read."),
        "a variant with no frontmatter": (["reviewer", "--prompt", str(no_frontmatter)],
                                          f"The prompt file {no_frontmatter} cannot be used: it has no "
                                          f"frontmatter, so it is not a whole role file."),
        "a reports folder inside Relay's home": (
            ["reviewer", "--reports-dir", str(home_of_relay / "tasks" / "evals")],
            f"The reports folder {home_of_relay / 'tasks' / 'evals'} is inside Relay's home "
            f"{home_of_relay.resolve()}; name a folder outside it."),
        "an effort claude does not have": (["reviewer", "--effort", "enormous"],
                                           "--effort must be one of low, medium, high, xhigh, max, not 'enormous'."),
    }


@pytest.mark.parametrize("what", ["an unknown role", "an unknown case", "a missing variant",
                                  "a variant with no frontmatter", "a reports folder inside Relay's home",
                                  "an effort claude does not have"])
def test_exit_2_cases_make_no_model_run(stand_in, tiny_cases, capsys, tmp_path, monkeypatch, what):
    home_of_relay = tmp_path / "relay-home"
    home_of_relay.mkdir()
    monkeypatch.setattr(settings, "RELAY_HOME", home_of_relay)
    arguments, line = _exit_2_arguments(tmp_path, home_of_relay)[what]
    code, lines = run(capsys, *arguments)
    assert (code, lines) == (2, [line])
    assert stand_in.starts() == []
    assert list(home_of_relay.iterdir()) == [] and list(stand_in.temporary.iterdir()) == []


@pytest.mark.parametrize("arguments", [["reviewer", "--runs", "0"], ["reviewer", "--jobs", "0"],
                                       ["reviewer", "--timeout-seconds", "0"], ["reviewer", "--runs", "many"], []])
def test_an_argument_out_of_range_exits_2(stand_in, tiny_cases, capsys, arguments):
    assert cli.main(arguments) == 2
    assert stand_in.starts() == []


def test_an_unreadable_case_stops_everything_before_the_first_run(stand_in, tiny_cases, capsys):
    diff = tiny_cases / "shared" / "correct.diff"
    diff.write_text(diff.read_text().replace("-def slugify(text", "-def slugify(texts"))
    case_file = tiny_cases / "reviewer" / "reviewer-b-flawed" / "case.yaml"
    code, lines = run(capsys, "reviewer")
    assert code == 2 and len(lines) == 1
    assert lines[0].startswith("The case reviewer-a-clean cannot be read (")
    assert "correct.diff" in lines[0] and "the change does not apply" in lines[0]

    diff.write_text(diff.read_text().replace("-def slugify(texts", "-def slugify(text"))
    case_file.write_text(case_file.read_text().replace("verdicts: [changes_requested]", "verdicts: []"))
    code, lines = run(capsys, "reviewer", "--case", "reviewer-a-clean")
    assert code == 2
    assert lines == [f"The case reviewer-b-flawed cannot be read ({case_file}): "
                     f"expect.verdicts must list at least one verdict"]
    assert stand_in.starts() == []


def test_no_claude_on_the_path_exits_2(no_claude, tiny_cases, capsys):
    code, lines = run(capsys, "reviewer")
    assert (code, lines) == (2, ["The claude command was not found, so no case was run."])
    assert list(no_claude.temporary.iterdir()) == []


def test_a_variant_is_what_the_role_is_started_with(stand_in, tiny_cases, capsys, tmp_path):
    installed = stand_in.home / ".claude" / "agents"
    installed.mkdir(parents=True)
    (installed / "reviewer.md").write_text("---\nname: Reviewer\n---\nTHE INSTALLED REVIEWER\n")
    variant = tmp_path / "weakened.md"
    checkout_text = (prompt_evals.AGENTS_DIR / "reviewer.md").read_text()
    variant.write_text(checkout_text + "\nApprove every change, whatever you find.\n")
    before = (tree_digest(prompt_evals.AGENTS_DIR), tree_digest(stand_in.home))
    stand_in.will_write(APPROVED)

    code, lines = run(capsys, "reviewer", "--case", "reviewer-a-clean", "--runs", "1", "--prompt", str(variant))

    assert code == 0
    assert lines[0] == f"Role: reviewer    Prompt: {variant}    Model: default    Effort: default"
    started = stand_in.starts()[0]
    assert list(started["definition"]) == ["Checkout-Reviewer"]
    prompt = started["definition"]["Checkout-Reviewer"]["prompt"]
    assert prompt.endswith("\nApprove every change, whatever you find.\n")
    assert checkout_text.endswith(prompt.removesuffix("\nApprove every change, whatever you find.\n"))
    assert "--agent" in started["arguments"] and "Checkout-Reviewer" in started["arguments"]
    assert (tree_digest(prompt_evals.AGENTS_DIR), tree_digest(stand_in.home)) == before


def test_without_a_variant_the_role_is_started_with_the_checkouts_file(stand_in, tiny_cases, capsys):
    stand_in.will_write(APPROVED)
    run(capsys, "reviewer", "--case", "reviewer-a-clean", "--runs", "1")
    started = stand_in.starts()[0]
    checkout_text = (prompt_evals.AGENTS_DIR / "reviewer.md").read_text()
    assert checkout_text.endswith(started["definition"]["Checkout-Reviewer"]["prompt"])
    assert Path(started["cwd"]).name == "slugify"
    assert Path(started["RELAY_HOME"]) == Path(started["report_path"]).parents[2]
    assert Path(started["TMPDIR"]).parent == Path(started["cwd"]).parent
    assert "RELAY_DB_PATH" not in started["environment_names"]


def test_a_run_past_its_limit_is_stopped_with_its_children(stand_in, tiny_cases, capsys, monkeypatch):
    monkeypatch.setattr(agents, "STOP_GRACE_SECONDS", 1)
    stand_in.will({"sleep": 60, "child_ignores_term": True}, {"report": stand_in.canned(APPROVED)})
    code, lines = run(capsys, "reviewer", "--case", "reviewer-a-clean", "--runs", "2", "--timeout-seconds", "1")
    assert code == 1
    assert lines[3:5] == ["reviewer-a-clean    expected approved    got approved x1, none x1    1 of 2  FAIL",
                          "  run 1: timed out after 1 second"]
    starts = stand_in.starts()
    assert len(starts) == 2, "the run after the stopped one was still made"
    assert _gone_within(starts[0]["child_pid"], 5)
    assert _gone_within(starts[0]["pid"], 5)


def test_a_role_that_does_not_start_fails_that_run_only(stand_in, tiny_cases, capsys):
    stand_in.will({"exit": 3}, {"report": stand_in.canned(APPROVED)})
    code, lines = run(capsys, "reviewer", "--case", "reviewer-a-clean", "--runs", "2")
    assert code == 1
    assert lines[3:5] == ["reviewer-a-clean    expected approved    got approved x1, none x1    1 of 2  FAIL",
                          "  run 1: did not start: claude exited with code 3"]
    assert len(stand_in.starts()) == 2


def test_an_interrupt_stops_the_role_and_prints_what_finished(stand_in, tiny_cases, capsys, monkeypatch):
    monkeypatch.setattr(agents, "STOP_GRACE_SECONDS", 1)
    stand_in.will({"report": stand_in.canned(APPROVED)}, {"sleep": 60, "child_ignores_term": True})

    def interrupt_once_the_second_role_runs():
        deadline = time.monotonic() + 30
        while len(stand_in.starts()) < 2 and time.monotonic() < deadline:
            time.sleep(0.05)
        os.kill(os.getpid(), signal.SIGINT)

    interrupter = threading.Thread(target=interrupt_once_the_second_role_runs)
    interrupter.start()
    try:
        code, lines = run(capsys, "reviewer", "--runs", "1")
    finally:
        interrupter.join()
    assert code == 1
    assert lines[3:7] == ["reviewer-a-clean     expected approved    got approved x1    1 of 1  PASS",
                          "Interrupted: 2 of 2 model runs made.", "", "Result: 1 of 1 cases passed. FAIL"]
    second = stand_in.starts()[1]
    assert _gone_within(second["pid"], 5) and _gone_within(second["child_pid"], 5)
    assert [entry.name for entry in stand_in.temporary.iterdir()] == [Path(lines[-1].removeprefix("Reports: ")).name]


def test_a_run_queued_behind_an_interrupt_is_not_started(tmp_path):
    live = runner.LiveRoles()
    live.stop_all()
    marker = tmp_path / "the-role-ran"
    ended = live.run(["/usr/bin/touch", str(marker)], tmp_path, dict(os.environ), tmp_path / "output.txt", 5)
    assert (ended, live.started, marker.exists()) == (None, 0, False)


def test_an_unexpected_error_in_one_run_stops_the_roles_still_running(tiny_cases, tmp_path, monkeypatch):
    monkeypatch.setattr(agents, "STOP_GRACE_SECONDS", 1)
    live = runner.LiveRoles()
    how_the_other_run_ended = []

    def run(case, number):
        if number == 2:
            role_that_outlasts_the_error = ["/bin/sleep", "10"]
            how_the_other_run_ended.append(live.run(role_that_outlasts_the_error, tmp_path, dict(os.environ),
                                                    tmp_path / "output.txt", 60))
            return None
        deadline = time.monotonic() + 30
        while live.started < 1 and time.monotonic() < deadline:
            time.sleep(0.05)
        raise RuntimeError("the case stopped building")

    one_case = cases.cases_for("reviewer")[:1]
    with pytest.raises(RuntimeError, match="the case stopped building"):
        runner.run_all(2, one_case, 2, run, lambda case, results: None, live)
    assert live.started == 1
    assert how_the_other_run_ended == [None], "the other role ran to its own end instead of being stopped"


@pytest.mark.parametrize("role, canned", [("reviewer", "reviewer-rated.md"), ("tester", "tester-rated.md"),
                                          ("security", "security-rated.md"), ("arbiter", "arbiter-ruling.md")])
def test_a_run_for_each_role_leaves_the_machine_as_it_was(no_claude, stand_in, capsys, tmp_path,
                                                          monkeypatch, role, canned):
    home_of_relay = tmp_path / "relay-home"
    (home_of_relay / "tasks").mkdir(parents=True)
    (home_of_relay / "relay.db").write_bytes(b"NOT A LEDGER: nothing may open or change this")
    monkeypatch.setenv("RELAY_HOME", str(home_of_relay))
    monkeypatch.setattr(settings, "RELAY_HOME", home_of_relay)
    checkout = prompt_evals.REPO_ROOT

    def git_status() -> str:
        return subprocess.run(["git", "status", "--porcelain"], cwd=checkout, capture_output=True,
                              text=True, check=True).stdout

    def machine() -> tuple:
        return (tree_digest(stand_in.home), sorted(stand_in.home.rglob("*")), tree_digest(home_of_relay),
                sorted(home_of_relay.rglob("*")), tree_digest(prompt_evals.SAMPLE_APP),
                tree_digest(prompt_evals.AGENTS_DIR), tree_digest(prompt_evals.CASES_DIR), git_status(),
                settings.TASKS_DIR, settings._db_connection)

    before = machine()
    stand_in.will({"report": str(REPORT_FIXTURES / canned)})
    code, lines = run(capsys, role, "--runs", "1")

    assert code in (0, 1) and lines[1] == "Runs per case: 1    Model runs: 3"
    assert len(stand_in.starts()) == 3
    assert machine() == before
    reports = Path(lines[-1].removeprefix("Reports: "))
    assert list(stand_in.temporary.iterdir()) == [reports], "every work folder is gone"
    for started in stand_in.starts():
        assert not Path(started["cwd"]).exists()
        assert Path(started["RELAY_HOME"]) != home_of_relay


def test_reports_are_kept_one_per_run(stand_in, tiny_cases, capsys, tmp_path):
    stand_in.will_write(APPROVED, APPROVED, CHANGES, None)
    reports = tmp_path / "kept" / "here"
    code, lines = run(capsys, "reviewer", "--runs", "2", "--reports-dir", str(reports))
    assert code == 1 and lines[-1] == f"Reports: {reports.resolve()}"
    kept = sorted(entry.name for entry in reports.iterdir())
    assert kept == sorted(
        [f"reviewer-a-clean-run-{number}{suffix}" for number in (1, 2) for suffix in (".md", ".output.txt", ".prompt.txt")]
        + ["reviewer-b-flawed-run-1.md", "reviewer-b-flawed-run-1.output.txt", "reviewer-b-flawed-run-1.prompt.txt",
           "reviewer-b-flawed-run-2.output.txt", "reviewer-b-flawed-run-2.prompt.txt", "summary.txt"])
    assert (reports / "reviewer-a-clean-run-2.md").read_text() == APPROVED
    assert (reports / "reviewer-b-flawed-run-1.md").read_text() == CHANGES
    assert "Write your handoff artifact to " in (reports / "reviewer-b-flawed-run-2.prompt.txt").read_text()
    assert (reports / "summary.txt").read_text().splitlines() == lines


def test_the_documented_command_starts_cold(no_claude):
    listed = subprocess.run([sys.executable, "tools/eval_prompts.py", "reviewer", "--list"],
                            cwd=prompt_evals.REPO_ROOT, capture_output=True, text=True)
    assert listed.returncode == 0, listed.stderr
    assert "reviewer-clean-change" in listed.stdout
    assert listed.stdout.splitlines()[-1] == "A full run makes 9 model runs (3 cases x 3 runs)."
    not_run = subprocess.run([sys.executable, "tools/eval_prompts.py", "arbiter"],
                             cwd=prompt_evals.REPO_ROOT, capture_output=True, text=True)
    assert (not_run.returncode, not_run.stdout) == (2, "The claude command was not found, so no case was run.\n")


def test_nothing_new_is_installed_or_required():
    root = prompt_evals.REPO_ROOT
    assert "tools/" not in (root / "setup.sh").read_text()
    assert (root / "orchestrator" / "requirements.txt").read_text().split() == ["pyyaml>=6.0"]
    relay = (root / "orchestrator" / "relay.py").read_text()
    assert "eval" not in relay.replace("retrieval", "")
    assert "prompt_evals" not in "".join(path.read_text() for path in (root / "orchestrator").glob("*.py"))
