"""A repo runs a task only with a test setup its owner accepted: what
`relay register` proposes, what `relay profile --accept` and `--no-tests`
record, what `relay start` refuses, and what the list and the card show.

Every repo, registry and ledger here is in the test's own temp folder."""

import json
import sys
from datetime import date
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import commands
import db
import doctor
import gate_card
import onboarding
import project_profile
import read_api
import registry
import repo_tests
import run_state
import settings
import test_finder
from tests.cli_edge import run_relay
from tests.git_fixtures import build_in, commit_all, git, write_profile
from tests.walk_fixtures import (  # noqa: F401  (config is a fixture)
    UP_TO_BUILD, UP_TO_REVIEW, config, current, events_of_type, finish_step, task_at, task_in_repo,
)

TODAY = date.today().isoformat()
UNITTEST_FILE = ("import unittest\n\n\nclass Sample(unittest.TestCase):\n"
                 "    def test_it_runs(self):\n        self.assertTrue(True)\n")
SAYS_FIVE = "echo '5 passed in 0.10s'"


@pytest.fixture
def web(tmp_path) -> Path:
    """A git repo on `main` with one unittest test and no profile."""
    path = (tmp_path / "web").resolve()
    path.mkdir()
    git(path, "init", "-q", "-b", "main")
    (path / ".gitignore").write_text("__pycache__/\n")
    (path / "test_sample.py").write_text(UNITTEST_FILE)
    commit_all(path)
    return path


def relay_says(config, capsys, *arguments) -> tuple[int, str]:
    """(exit code, what was printed) for one `relay` command."""
    capsys.readouterr()
    try:
        run_relay(config, *arguments)
        code = 0
    except SystemExit as stopped:
        code = stopped.code or 0
    return code, capsys.readouterr().out


def registered(config, capsys, repo: Path, command: str | None = None) -> None:
    """`repo` registered as `web`, its profile (naming `command`, when given) committed."""
    if command is not None:
        write_profile(repo, command)
    relay_says(config, capsys, "register", str(repo), "--alias", "web")
    commit_all(repo, "Register")


def start_web(config, capsys, repo: Path, task_id: str = "t") -> tuple[int, str]:
    """`relay start` for a new task on a branch of its own."""
    (settings.TASKS_DIR / task_id).mkdir()
    (settings.TASKS_DIR / task_id / "brief.md").write_text("# Brief\n")
    git(repo, "switch", "-q", "-c", task_id)
    return relay_says(config, capsys, "start", task_id, "--repo", "web", "--worktree", str(repo))


# ---------------------------------------------------------------------------
# relay register
# ---------------------------------------------------------------------------

def test_register_drafts_the_command_it_finds_and_runs_nothing(config, capsys, web, tmp_path):
    marker = tmp_path / "ran"
    (web / "test_sample.py").write_text(f"open({str(marker)!r}, 'w')\n" + UNITTEST_FILE)
    code, out = relay_says(config, capsys, "register", str(web), "--alias", "web")
    assert code == 0 and not marker.exists()
    profile = project_profile.load_profile(web)
    assert profile.valid and profile.profile["commands"] == {"test": "python3 -m unittest -q"}
    assert "from test_sample.py" in out
    assert "This repo cannot run a task yet: its test command is not accepted yet: python3 -m unittest -q." in out
    assert out.endswith("  relay profile web --accept\n")


def test_register_says_what_to_do_when_it_finds_no_tests(config, capsys, web):
    git(web, "rm", "-q", "test_sample.py")
    code, out = relay_says(config, capsys, "register", str(web), "--alias", "web")
    assert code == 0
    assert "No tests found, this repo cannot run a task until you put its test command in .relay/profile.yaml" in out
    assert "  relay profile web --accept\n" in out and out.endswith("  relay profile web --no-tests\n")
    assert not (web / ".relay").exists(), "a guess was written as if it were known"


def test_register_never_overwrites_a_profile(config, capsys, web):
    write_profile(web, "make check")
    before = (web / ".relay" / "profile.yaml").read_bytes()
    _, out = relay_says(config, capsys, "register", str(web), "--alias", "web")
    assert (web / ".relay" / "profile.yaml").read_bytes() == before
    assert "not accepted yet: make check" in out


@pytest.mark.parametrize("link", [".relay", ".relay/profile.yaml"])
def test_register_never_writes_a_draft_through_a_link_out_of_the_repo(config, capsys, web, tmp_path, link):
    outside = tmp_path / "outside"
    if link == ".relay":
        outside.mkdir()
    else:
        (web / ".relay").mkdir()
    (web / link).symlink_to(outside)
    _, out = relay_says(config, capsys, "register", str(web), "--alias", "web")
    assert "the draft profile could not be written" in out
    assert not list(outside.iterdir()) if link == ".relay" else not outside.exists()


def test_a_pytest_repo_gets_a_report_git_ignores_and_its_tests_are_counted_from_it(config, capsys, web):
    (web / "test_sample.py").write_text("def test_one(): pass\ndef test_two(): pass\n")
    commit_all(web, "Two tests")
    registered(config, capsys, web)
    assert relay_says(config, capsys, "profile", "web", "--accept")[0] == 0
    record = registry._read()["test_setups"]["web"]
    assert (record["tests_run"], record["test_report"]) == (2, ".relay/test-report.xml")
    assert git(web, "status", "--porcelain") == ""


def test_a_profile_that_is_there_is_never_written_over(web):
    write_profile(web, "make check")
    before = (web / ".relay" / "profile.yaml").read_bytes()
    with pytest.raises(FileExistsError):
        repo_tests.write_profile("web", web, SAYS_FIVE)
    assert (web / ".relay" / "profile.yaml").read_bytes() == before


def test_a_go_command_is_written_so_that_its_tests_can_be_counted(web):
    assert repo_tests.write_profile("web", web, test_finder.GO) == "go test -v ./..."
    assert project_profile.load_profile(web).profile["commands"]["test"] == "go test -v ./..."


def test_register_and_init_propose_the_same_profile(config, capsys, web, tmp_path):
    copy = tmp_path / "copy"
    git(tmp_path, "clone", "-q", str(web), str(copy))
    relay_says(config, capsys, "register", str(web), "--alias", "one")
    onboarding.cmd_init(copy, "two", None, interactive=False)
    first, second = ((repo / ".relay" / "profile.yaml").read_text() for repo in (web, copy))
    assert first == second.replace("relay profile two --accept", "relay profile one --accept")


def test_registering_again_keeps_what_the_owner_recorded(config, capsys, web, tmp_path):
    registered(config, capsys, web, SAYS_FIVE)
    relay_says(config, capsys, "profile", "web", "--accept")
    relay_says(config, capsys, "register", str(tmp_path), "--alias", "other")
    assert repo_tests.setup_of("web", web).ready


def test_register_says_so_when_a_file_is_where_the_profiles_folder_goes(config, capsys, web):
    (web / ".relay").write_text("")
    code, out = relay_says(config, capsys, "register", str(web), "--alias", "web")
    assert code == 0 and "the draft profile could not be written" in out


def test_register_of_a_repo_already_set_up_says_so(config, capsys, web):
    registered(config, capsys, web, SAYS_FIVE)
    relay_says(config, capsys, "profile", "web", "--accept")
    _, out = relay_says(config, capsys, "register", str(web), "--alias", "web")
    assert out.endswith(f"Tests set up: {SAYS_FIVE} (5 tests passed on {TODAY})\n")


# ---------------------------------------------------------------------------
# relay profile --accept
# ---------------------------------------------------------------------------

def test_accept_runs_the_command_once_and_records_the_result_and_the_count(config, capsys, web, tmp_path):
    ran = tmp_path / "ran"
    command = f"echo run >> {ran}; {SAYS_FIVE}"
    registered(config, capsys, web, command)
    code, out = relay_says(config, capsys, "profile", "web", "--accept")
    assert code == 0 and ran.read_text() == "run\n"
    assert f"Running once in {web}: {command}\n" in out
    record = registry._read()["test_setups"]["web"]
    assert record == {"path": str(web), "command": command, "test_report": None, "outcome": "passed",
                      "reason": None, "tests_run": 5, "commit": git(web, "rev-parse", "HEAD"), "date": TODAY}


@pytest.mark.parametrize("command, why", [
    ("echo '5 passed in 0.10s'; exit 3", "exit code 3"),
    ("echo 'Ran 0 tests in 0.000s'; echo; echo OK", "0 tests ran"),
    ("echo fine", "Relay could not count its tests"),
    (f"{SAYS_FIVE}; touch left-behind.txt", "left-behind.txt"),
])
def test_a_command_that_fails_or_proves_no_test_is_recorded_and_not_set_up(config, capsys, web, command, why):
    registered(config, capsys, web, command)
    code, out = relay_says(config, capsys, "profile", "web", "--accept")
    assert code == 1 and why in out
    assert registry._read()["test_setups"]["web"]["outcome"] != "passed"
    code, out = start_web(config, capsys, web)
    assert code == 1 and "web cannot run a task: its test command did not prove itself" in out


def test_a_junit_report_is_what_counts_when_the_profile_names_one(config, capsys, web):
    (web / ".gitignore").write_text("junit.xml\n")
    write_profile(web, f"""{SAYS_FIVE}; echo '<testsuite tests="3" skipped="1"/>' > junit.xml""",
                  "test_report: junit.xml\n")
    registered(config, capsys, web)
    assert relay_says(config, capsys, "profile", "web", "--accept")[0] == 0
    assert registry._read()["test_setups"]["web"]["tests_run"] == 2


def test_nothing_runs_until_the_profile_is_committed(config, capsys, web, tmp_path):
    write_profile(web, f"touch {tmp_path / 'ran'}; {SAYS_FIVE}")
    relay_says(config, capsys, "register", str(web), "--alias", "web")
    code, out = relay_says(config, capsys, "profile", "web", "--accept")
    assert code == 1 and "is not committed" in out
    assert not (tmp_path / "ran").exists() and "test_setups" not in registry._read()


@pytest.mark.parametrize("flag", ["--accept", "--no-tests"])
def test_only_the_owner_accepts_a_command_or_records_that_there_are_no_tests(
        config, capsys, web, tmp_path, monkeypatch, flag):
    if flag == "--accept":
        registered(config, capsys, web, f"touch {tmp_path / 'ran'}; {SAYS_FIVE}")
    else:
        git(web, "rm", "-q", "test_sample.py")
        registered(config, capsys, web)
    monkeypatch.setenv("CLAUDECODE", "1")
    code, out = relay_says(config, capsys, "profile", "web", flag)
    assert code == 1 and "only the owner can" in out
    assert not (tmp_path / "ran").exists() and "test_setups" not in registry._read()
    monkeypatch.delenv("CLAUDECODE")
    assert relay_says(config, capsys, "profile", "web", flag)[0] == 0


def test_a_command_with_characters_that_do_not_show_is_not_accepted(config, capsys, web, tmp_path):
    registered(config, capsys, web, f"{SAYS_FIVE} # \u202e; touch {tmp_path / 'ran'}")
    code, out = relay_says(config, capsys, "profile", "web", "--accept")
    assert code == 1 and "cannot be shown" in out and not (tmp_path / "ran").exists()


def test_a_long_command_is_shown_whole_before_it_runs(config, capsys, web):
    registered(config, capsys, web, f"{SAYS_FIVE}; : {'x' * 3000} the-end")
    assert "the-end\n" in relay_says(config, capsys, "profile", "web", "--accept")[1]


@pytest.mark.parametrize("flags", [("--accept", "--no-tests"), ("--accept", "--json")])
def test_one_flag_at_a_time(config, capsys, flags):
    assert relay_says(config, capsys, "profile", "web", *flags)[0] == 2


@pytest.mark.parametrize("given", ["nope", "--accept"])
def test_a_repo_that_is_not_registered_is_not_accepted(config, capsys, web, given):
    where = given if given == "nope" else str(web)
    code, out = relay_says(config, capsys, "profile", where, "--accept")
    assert code == 1 and "is not one registered repo" in out


# ---------------------------------------------------------------------------
# relay start
# ---------------------------------------------------------------------------

def test_start_refuses_a_repo_with_no_profile_and_its_one_command_leads_to_a_task(config, capsys, web):
    settings.REGISTRY_PATH.write_text(settings.dump_yaml({"repos": {"web": str(web)}}))
    code, out = start_web(config, capsys, web)
    assert code == 1
    assert "Error: web cannot run a task: it has no .relay/profile.yaml" in out
    assert f"  Fix: relay register {web} --alias web\n" in out
    assert run_state.load_run_state("t", config) is None, "a refused start left a task"

    relay_says(config, capsys, "register", str(web), "--alias", "web")
    commit_all(web, "Register")
    assert relay_says(config, capsys, "profile", "web", "--accept")[0] == 0
    code, _ = relay_says(config, capsys, "start", "t", "--repo", "web", "--worktree", str(web))
    assert code == 0 and current("t", config) == ("in_progress", "designer")


def test_start_refuses_a_command_nobody_accepted_until_it_is(config, capsys, web):
    registered(config, capsys, web, SAYS_FIVE)
    code, out = start_web(config, capsys, web)
    assert code == 1 and f"not accepted yet: {SAYS_FIVE}" in out
    assert "  Fix: relay profile web --accept\n" in out
    assert relay_says(config, capsys, "profile", "web", "--accept")[0] == 0
    assert relay_says(config, capsys, "start", "t", "--repo", "web", "--worktree", str(web))[0] == 0


def test_an_acceptance_covers_only_the_command_in_the_tasks_own_checkout(config, capsys, web, tmp_path):
    registered(config, capsys, web, SAYS_FIVE)
    relay_says(config, capsys, "profile", "web", "--accept")
    worktree = (tmp_path / "web-t").resolve()
    git(web, "worktree", "add", "-q", "-b", "other", str(worktree))
    write_profile(worktree, "echo '9 passed in 0.10s'")
    commit_all(worktree, "Another command")
    (settings.TASKS_DIR / "t").mkdir()
    (settings.TASKS_DIR / "t" / "brief.md").write_text("# Brief\n")
    arguments = ("start", "t", "--repo", "web", "--worktree", str(worktree))
    code, out = relay_says(config, capsys, *arguments)
    assert code == 1 and "not accepted yet: echo '9 passed" in out
    fix = out.split("Fix: ")[1].split()
    assert fix == ["relay", "profile", str(worktree), "--accept"]
    assert relay_says(config, capsys, *fix[1:])[0] == 0
    assert relay_says(config, capsys, *arguments)[0] == 0


def test_a_checkout_from_before_the_profile_is_told_to_merge_it(config, capsys, web, tmp_path):
    worktree = (tmp_path / "web-t").resolve()
    git(web, "worktree", "add", "-q", "-b", "other", str(worktree))
    registered(config, capsys, web, SAYS_FIVE)
    relay_says(config, capsys, "profile", "web", "--accept")
    setup = repo_tests.setup_of("web", web, worktree)
    assert not setup.ready
    assert setup.fix == f"git -C {worktree} merge {git(web, 'rev-parse', 'HEAD')}"
    git(worktree, *setup.fix.split()[3:])
    assert repo_tests.setup_of("web", web, worktree).ready


def test_an_acceptance_does_not_follow_an_alias_to_another_folder(config, capsys, web, tmp_path):
    registered(config, capsys, web, SAYS_FIVE)
    relay_says(config, capsys, "profile", "web", "--accept")
    copy = (tmp_path / "copy").resolve()
    git(tmp_path, "clone", "-q", str(web), str(copy))
    relay_says(config, capsys, "register", str(copy), "--alias", "web")
    assert not repo_tests.setup_of("web", copy).ready


def test_start_refuses_a_registered_folder_that_is_not_a_git_repo_too(config, capsys, tmp_path):
    registry._write({"repos": {"web": str(tmp_path)}})
    (settings.TASKS_DIR / "t").mkdir()
    (settings.TASKS_DIR / "t" / "brief.md").write_text("# Brief\n")
    code, out = relay_says(config, capsys, "start", "t", "--repo", "web")
    assert code == 1 and "web cannot run a task" in out
    assert run_state.load_run_state("t", config) is None


def test_start_refuses_an_alias_that_is_not_registered(config, capsys, web):
    code, out = start_web(config, capsys, web)
    assert code == 1 and "'web' is not a registered repo" in out
    assert "  Fix: relay register PATH --alias web\n" in out


@pytest.mark.parametrize("setups", ["words", {"web": "yes"}, {"web": {"path": "/elsewhere"}},
                                    {"web": {"outcome": "passed", "tests_run": True}}, None])
def test_a_setup_record_relay_did_not_write_is_no_acceptance(config, capsys, web, setups):
    registered(config, capsys, web, SAYS_FIVE)
    registry._write({"repos": {"web": str(web)}, "test_setups": setups})
    assert not repo_tests.setup_of("web", web).ready


def test_a_true_for_a_count_is_no_count(config, capsys, web):
    registered(config, capsys, web, SAYS_FIVE)
    relay_says(config, capsys, "profile", "web", "--accept")
    data = registry._read()
    for count in (True, 0, "5", None):
        data["test_setups"]["web"]["tests_run"] = count
        registry._write(data)
        assert not repo_tests.setup_of("web", web).ready, count


# ---------------------------------------------------------------------------
# relay init and relay new
# ---------------------------------------------------------------------------

def new_and_start(capsys, task_id: str = "t") -> tuple[int, str]:
    """`relay new --start`: (exit code, what was printed)."""
    capsys.readouterr()
    code = onboarding.run_new([task_id, "--repo", "web", "--goal", "Change it", "--start"])
    return code, capsys.readouterr().out


@pytest.fixture
def relay_home(tmp_path, monkeypatch) -> Path:
    """Where `relay new` puts its worktrees."""
    monkeypatch.setattr(settings, "RELAY_HOME", tmp_path / "relay-home")
    return tmp_path / "relay-home"


def test_init_says_what_is_left_to_do_and_new_starts_nothing_until_it_is_done(config, capsys, web, relay_home):
    capsys.readouterr()
    assert onboarding.cmd_init(web, "web", None, interactive=False) == 0
    out = capsys.readouterr().out
    assert "Status:   its test command is not accepted yet: python3 -m unittest -q\n" in out
    assert "  2. Accept the test command:  relay profile web --accept\n" in out
    commit_all(web, "Set up")

    code, out = new_and_start(capsys)
    assert code == 1 and "web cannot run a task" in out and "`relay profile web --accept`" in out
    assert not relay_home.exists() and not (settings.TASKS_DIR / "t").exists(), "a refused start left something"

    assert relay_says(config, capsys, "profile", "web", "--accept")[0] == 0
    assert new_and_start(capsys)[0] == 0
    onboarding.cmd_init(web, "web", None, interactive=False)
    out = capsys.readouterr().out
    assert "Status:   tests set up: python3 -m unittest -q" in out and "Accept the test command" not in out


def test_new_goes_by_the_command_on_the_branch_a_task_starts_from(config, capsys, web, relay_home):
    registered(config, capsys, web, SAYS_FIVE)
    relay_says(config, capsys, "profile", "web", "--accept")
    write_profile(web, "echo another")   # not committed, so no task gets it
    assert not repo_tests.setup_of("web", web).ready
    assert new_and_start(capsys)[0] == 0


def test_init_with_no_tests_names_the_way_to_say_so(config, capsys, web):
    git(web, "rm", "-q", "test_sample.py")
    capsys.readouterr()
    assert onboarding.cmd_init(web, "web", None, interactive=False) == 1
    assert "`relay profile web --no-tests`" in capsys.readouterr().out


# ---------------------------------------------------------------------------
# No tests, on purpose
# ---------------------------------------------------------------------------

@pytest.fixture
def docs(config, capsys, web) -> Path:
    """`web` as a docs repo: no tests, and the owner said so."""
    git(web, "rm", "-q", "test_sample.py")
    registered(config, capsys, web)
    assert relay_says(config, capsys, "profile", "web", "--no-tests")[0] == 0
    return web


def test_no_tests_on_purpose_shows_as_that_with_its_date_and_never_as_passed(config, capsys, docs):
    words = f"no tests, on purpose, {TODAY}"
    assert f"web: {words}\n" in relay_says(config, capsys, "list")[1]
    assert words in "".join(finding.message for finding in doctor.check_tests())
    assert start_web(config, capsys, docs)[0] == 0
    for verdict, extra in UP_TO_REVIEW:
        finish_step("t", config, verdict, extra)
        code, out = relay_says(config, capsys, "next", "t")
    assert current("t", config) == ("in_progress", "reviewer"), "it stopped for tests it was told are not there"
    (run,) = events_of_type("t", db.EVENT_TEST_RUN)
    assert (run["payload"]["outcome"], run["payload"]["no_tests_on_purpose"]) == ("not_run", TODAY)
    assert run["payload"]["reason"] == words, "the dashboard shows the reason as it is"
    assert f"No tests, on purpose, {TODAY}" in out and "passed" not in out
    assert "run the tests yourself" not in out


def test_a_repo_with_a_profile_is_not_recorded_as_having_no_tests(config, capsys, web):
    registered(config, capsys, web, SAYS_FIVE)
    code, out = relay_says(config, capsys, "profile", "web", "--no-tests")
    assert code == 1 and "names a test command" in out
    assert "test_setups" not in registry._read()


def test_a_command_that_turns_up_later_is_asked_about_again(config, capsys, docs):
    write_profile(docs, SAYS_FIVE)
    setup = repo_tests.setup_of("web", docs)
    assert not setup.ready and "not accepted yet" in setup.words


# ---------------------------------------------------------------------------
# A build Relay could run no tests on
# ---------------------------------------------------------------------------

def test_a_build_with_no_tests_run_stops_and_the_card_says_why(config, capsys, web):
    task_in_repo("bare", config, web, UP_TO_BUILD)
    finish_step("bare", config, "ready-for-review")
    code, out = relay_says(config, capsys, "next", "bare")
    assert current("bare", config) == ("in_progress", "builder")
    card = " ".join(out.split())
    assert "Relay warns: it ran no tests on this build. The repo has no project profile" in card
    gate = read_api.gate_check_payload("bare", config)["gate"]
    assert (gate["state"], gate["kind"], gate["next_phase"]) == ("waiting_on_owner", "approval", "reviewer")
    relay_says(config, capsys, "next", "bare")
    assert current("bare", config) == ("in_progress", "builder"), "a second next moved it on"
    assert relay_says(config, capsys, "override", "bare", "reviewer")[0] == 0
    assert current("bare", config) == ("in_progress", "reviewer")


def test_a_task_already_running_is_not_stopped_by_a_command_nobody_accepted(config, capsys, web):
    write_profile(web, SAYS_FIVE)
    commit_all(web, "Say how the tests run")
    settings.REGISTRY_PATH.write_text(settings.dump_yaml({"repos": {"web": str(web)}}))
    task_in_repo("running", config, web, UP_TO_BUILD)
    assert not repo_tests.setup_of("web", web).ready
    finish_step("running", config, "ready-for-review")
    code, _ = relay_says(config, capsys, "next", "running")
    assert code == 0 and current("running", config) == ("in_progress", "reviewer")


def test_a_task_already_running_goes_on_once_the_repo_has_tests(config, capsys, web):
    task_in_repo("running", config, web, UP_TO_BUILD)
    finish_step("running", config, "ready-for-review")
    relay_says(config, capsys, "next", "running")
    write_profile(web, SAYS_FIVE)
    commit_all(web, "Say how the tests run")
    build_in("running", config, web, branch=None)
    code, _ = relay_says(config, capsys, "next", "running")
    assert code == 0 and current("running", config) == ("in_progress", "reviewer")


# ---------------------------------------------------------------------------
# relay list and relay doctor
# ---------------------------------------------------------------------------

def test_list_and_doctor_name_every_repo_with_no_test_setup(config, capsys, web, tmp_path):
    registered(config, capsys, web, SAYS_FIVE)
    relay_says(config, capsys, "profile", "web", "--accept")
    data = registry._read()
    bare = tmp_path / "bare"
    bare.mkdir()
    for number in range(7):   # more than doctor's other lines show
        data["repos"][f"bare-{number}"] = str(bare)
    data["repos"]["gone"] = str(tmp_path / "gone")
    registry._write(data)

    _, listed = relay_says(config, capsys, "list")
    assert "No tasks found." in listed and "(8 of 9)" in listed
    warned = {finding.message.split()[0]: finding.fix for finding in doctor.check_tests()
              if finding.severity is doctor.Severity.WARN}
    assert set(warned) == {"gone"} | {f"bare-{number}" for number in range(7)}
    for alias, fix in warned.items():
        assert f"  {alias}: " in listed and f"    fix: {fix}\n" in listed
    assert "web:" not in listed
    states = {setup["repo"]: setup["state"] for setup in read_api.list_payload(config)["test_setups"]}
    assert states["web"] == "set_up" and states["bare-3"] == states["gone"] == "not_set_up"


def test_a_registry_that_cannot_be_read_does_not_break_the_list(config, capsys):
    settings.REGISTRY_PATH.write_text("repos: [")
    code, out = relay_says(config, capsys, "list")
    assert code == 0 and "The registry cannot be read" in out
    assert read_api.list_payload(config)["test_setups"] is None


def test_an_alias_from_the_registry_is_printed_on_one_line(config, capsys, tmp_path):
    registry._write({"repos": {"a\x1b[2J\nb": str(tmp_path)}})
    assert "\x1b" not in relay_says(config, capsys, "list")[1]
