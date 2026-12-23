"""Security run beside the Reviewer under --auto (parallel_gates.py).

On a risky task `relay next --auto` starts Security with the Reviewer on
the Builder's commit. The Reviewer's step is the only open step; Security
writes to a holding file. What its report becomes depends on the Reviewer:
the next step when the Reviewer passes, an extra report for the Builder
when both send the work back, nothing otherwise. A Security pass taken this
way stands after the Tester only while the branch is at the same commit.

`agents.invoke_agent_with_another` is replaced by a stand-in that plays
both roles. No real `claude` runs, except in the tests of
run_roles_together, which run short shell commands.
"""

import sys
import time
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import agents
import commands
import db
import parallel_gates
import read_api
import routing
import settings
import sizing
import timing
from tests.git_fixtures import git
from tests.test_finding_origin import MEDIUM_ON_THE_BASE, rated_text
from tests.sizing_fixtures import (  # noqa: F401  (launched and worktree are fixtures)
    change, launched, next_, phase_now, report, start, worktree,
)
from tests.walk_fixtures import config, events_of_type  # noqa: F401  (config is a fixture)

T = "gates"
LIMIT_SOURCE = "agent_timeout_seconds"


def security_report(task_id: str, step: int, verdict: str) -> Path:
    path = settings.TASKS_DIR / task_id / parallel_gates.holding_name(step)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(f"---\ntask_id: {task_id}\nphase: security\nstep: {step + 1}\n"
                    f"verdict: {verdict}\n---\n\nBody.\n")
    return path


@pytest.fixture
def both(monkeypatch, config):
    """Stand in for the two roles run together. Set `plays["reviewer"]` and
    `plays["security"]` to the verdicts they write; a Security value of
    "timed_out" or "failed" ends its run that way with no report. Returns
    the dict, which also collects each call under "calls"."""
    plays = {"reviewer": "approved", "security": "secure", "calls": []}

    def stand_in(phase, task_id, prompt, config, *, other_phase, other_prompt, cwd=None, step=None):
        plays["calls"].append({"phase": phase, "other_phase": other_phase, "prompt": prompt,
                               "other_prompt": other_prompt, "step": step, "cwd": cwd})
        report(task_id, config, plays["reviewer"])
        played = plays["security"]
        if played == "timed_out":
            run = agents.RoleRun(None, True, 95)
        elif played == "failed":
            run = agents.RoleRun(2, False, 3)
        else:
            security_report(task_id, step, played)
            run = agents.RoleRun(0, False, 42)
        return 0, agents.AlongsideRun(run, 90, LIMIT_SOURCE)
    monkeypatch.setattr(agents, "invoke_agent_with_another", stand_in)
    return plays


def builder_reports_ready(task_id: str, config: dict, worktree: Path, risky: str = "yes",
                          launched: list | None = None) -> None:
    """A task sized fix whose Builder has committed and reported ready;
    `relay next` has not read the report yet."""
    start(task_id, config, worktree, size="fix", risky=risky)
    while phase_now(task_id, config) != "builder":
        report(task_id, config, "ready-for-builder", deploy="no")
        next_(task_id, config)
    change(worktree, "app/views.py")
    report(task_id, config, "ready-for-review")
    if launched is not None:
        launched.clear()  # only the roles started from here on are of interest


def history(task_id: str, config: dict) -> list[tuple[str, str | None]]:
    return [(entry["phase"], entry["verdict"])
            for entry in read_api.status_payload(task_id, config)["history"]]


def records(task_id: str, config: dict, what: str) -> list[dict]:
    return [record for record in parallel_gates.read(task_id, config) if record["what"] == what]


# --- starting Security beside the Reviewer ------------------------------------------------------------------


def test_a_risky_task_starts_security_with_the_reviewer_on_the_builders_commit(
        config, worktree, launched, both, capsys):
    builder_reports_ready(T, config, worktree, launched=launched)
    head = git(worktree, "rev-parse", "HEAD")
    next_(T, config, auto=True)

    [call] = both["calls"]
    reviewer_step = call["step"]
    assert (call["phase"], call["other_phase"]) == ("reviewer", "security")
    holding = settings.TASKS_DIR / T / parallel_gates.holding_name(reviewer_step)
    assert f"Write your handoff artifact to {holding}." in call["other_prompt"]
    assert f"on commit {head}" in call["other_prompt"]
    assert f"step: {reviewer_step + 1}" in call["other_prompt"]
    assert launched == []  # the Reviewer was not also started on its own
    # The ledger holds one open step, the Reviewer's.
    assert history(T, config)[-1][0] == "reviewer"
    [ran] = records(T, config, parallel_gates.WHAT_RAN)
    assert (ran["beside_step"], ran["commit"], ran["outcome"], ran["verdict"],
            ran["duration_seconds"]) == (reviewer_step, head, "finished", "secure", 42)
    assert "Security finished beside the Reviewer in 42 s (secure)." in capsys.readouterr().out


def test_a_task_that_is_not_risky_stays_on_the_lean_path(config, worktree, launched, both):
    """size fix, risky no: Builder, Reviewer, done. Security is never
    started, beside the Reviewer or after it."""
    builder_reports_ready(T, config, worktree, risky="no", launched=launched)
    next_(T, config, auto=True)
    assert both["calls"] == []
    assert [call["phase"] for call in launched] == ["reviewer"]
    report(T, config, "approved")
    next_(T, config, auto=True)
    assert read_api.status_payload(T, config)["task"]["status"] == "completed"
    assert [phase for phase, _ in history(T, config)][-2:] == ["builder", "reviewer"]
    assert parallel_gates.read(T, config) == []
    assert [call["phase"] for call in launched] == ["reviewer"]


def test_the_lean_path_reads_no_git_state_for_the_parallel_gate(config, worktree, launched, monkeypatch):
    builder_reports_ready(T, config, worktree, risky="no", launched=launched)
    monkeypatch.setattr(parallel_gates, "_clean_commit",
                        lambda state: pytest.fail("a task that is not risky has no parallel gate"))
    next_(T, config, auto=True)
    report(T, config, "approved")
    next_(T, config, auto=True)
    assert read_api.status_payload(T, config)["task"]["status"] == "completed"


def test_nothing_is_started_beside_the_reviewer_without_auto(config, worktree, launched, both):
    builder_reports_ready(T, config, worktree, launched=launched)
    next_(T, config, auto=False)
    assert both["calls"] == []
    assert [call["phase"] for call in launched] == ["reviewer"]


def test_parallel_gates_false_in_the_config_turns_it_off(config, worktree, launched, both):
    builder_reports_ready(T, config, worktree, launched=launched)
    next_(T, dict(config, parallel_gates=False), auto=True)
    assert both["calls"] == []
    assert [call["phase"] for call in launched] == ["reviewer"]


def test_a_report_is_only_tied_to_a_commit_with_nothing_uncommitted(worktree):
    state = {"worktree_path": str(worktree)}
    assert parallel_gates._clean_commit(state) == (git(worktree, "rev-parse", "HEAD"), None)
    (worktree / "left-over.txt").write_text("not committed\n")
    assert parallel_gates._clean_commit(state) == (None, "the checkout has uncommitted changes")
    assert parallel_gates._clean_commit({}) == (None, "the task has no recorded checkout")


def test_a_checkout_relay_cannot_tie_a_report_to_keeps_security_in_its_usual_place(
        config, worktree, launched, both, capsys, monkeypatch):
    builder_reports_ready(T, config, worktree, launched=launched)
    monkeypatch.setattr(parallel_gates, "_clean_commit",
                        lambda state: (None, "the checkout has uncommitted changes"))
    next_(T, config, auto=True)
    assert both["calls"] == []
    assert [call["phase"] for call in launched] == ["reviewer"]
    assert ("Security is not started beside the Reviewer: the checkout has uncommitted changes. "
            "It runs in its usual place.") in capsys.readouterr().out


# --- the Reviewer passes: Security's report is the next step ------------------------------------------------


def reviewed(task_id: str, config: dict, worktree: Path, both: dict, reviewer: str,
             security: str, launched: list | None = None) -> None:
    """Both roles have run on the Builder's commit with these verdicts;
    `relay next` has not read the Reviewer's report yet."""
    both["reviewer"], both["security"] = reviewer, security
    builder_reports_ready(task_id, config, worktree, launched=launched)
    next_(task_id, config, auto=True)


def test_both_pass_and_the_tester_runs_next(config, worktree, launched, both, capsys):
    reviewed(T, config, worktree, both, "approved", "secure", launched)
    capsys.readouterr()
    next_(T, config, auto=True)
    out = capsys.readouterr().out

    assert history(T, config)[-3:] == [("reviewer", "approved"), ("security", "secure"), ("tester", None)]
    [adopted] = records(T, config, parallel_gates.WHAT_ADOPTED)
    security_step = adopted["step"]
    assert (settings.TASKS_DIR / T / f"{security_step:02d}-security.md").is_file()
    assert not (settings.TASKS_DIR / T / parallel_gates.holding_name(adopted["beside_step"])).exists()
    assert "Security's report from beside the Reviewer is ready" in out
    assert f"Its report is step {security_step}: {security_step:02d}-security.md" in out
    assert "Security ran beside the Reviewer on this build. Running the Tester next." in out
    assert "predates the new order" not in out
    assert [call["phase"] for call in launched] == ["tester"]


def test_after_the_tester_a_standing_security_pass_is_not_run_again(config, worktree, launched, both, capsys):
    reviewed(T, config, worktree, both, "approved", "secure", launched)
    next_(T, config, auto=True)
    report(T, config, "pass")
    capsys.readouterr()
    next_(T, config, auto=True)
    out = capsys.readouterr().out
    security_step = records(T, config, parallel_gates.WHAT_ADOPTED)[0]["step"]
    assert (f"Security passed this commit at step {security_step}, beside the Reviewer, "
            "so it does not run again") in out
    assert read_api.status_payload(T, config)["task"]["status"] == "completed"
    assert [phase for phase, _ in history(T, config)].count("security") == 1


def test_a_commit_after_security_ran_sends_the_task_to_security_again(config, worktree, launched, both):
    reviewed(T, config, worktree, both, "approved", "secure", launched)
    next_(T, config, auto=True)
    change(worktree, "tests/test_views.py")  # the Tester commits a test
    report(T, config, "pass")
    next_(T, config, auto=True)
    assert history(T, config)[-1] == ("security", None)
    assert [call["phase"] for call in launched] == ["tester", "security"]


def test_a_security_high_goes_to_the_builder_before_the_tester_runs(config, worktree, launched, both):
    reviewed(T, config, worktree, both, "approved", "critical-findings", launched)
    next_(T, config, auto=True)
    assert history(T, config)[-3:] == [("reviewer", "approved"), ("security", "critical-findings"),
                                       ("builder", None)]
    [builder] = launched
    security_step = records(T, config, parallel_gates.WHAT_ADOPTED)[0]["step"]
    assert builder["phase"] == "builder"
    assert f"{security_step:02d}-security.md" in builder["prompt"]


def test_security_findings_go_to_the_arbiter_as_they_always_do(config, worktree, launched, both):
    reviewed(T, config, worktree, both, "approved", "findings", launched)
    next_(T, config, auto=True)
    assert history(T, config)[-2:] == [("security", "findings"), ("arbiter", None)]


def test_an_adopted_report_is_routed_on_its_origin_tags_like_any_security_report(
        config, worktree, launched, both, capsys):
    """Security's `findings` resting only on what was already on the base is
    routed as secure and logged as follow-ups (finding_origin.py). As after
    the Tester, a report routed that way stops for the owner before the
    task could go on to close: the role's own tags never do that alone."""
    reviewed(T, config, worktree, both, "approved", "findings", launched)
    reviewer_step = records(T, config, parallel_gates.WHAT_RAN)[0]["beside_step"]
    (settings.TASKS_DIR / T / parallel_gates.holding_name(reviewer_step)).write_text(
        rated_text("security", reviewer_step + 1, "findings", [MEDIUM_ON_THE_BASE]))
    capsys.readouterr()
    next_(T, config, auto=True)
    assert "rested only on findings already on the base" in capsys.readouterr().out
    payload = read_api.status_payload(T, config)
    security = payload["history"][-1]
    assert (security["phase"], security["verdict"], security["routed_as"]) == (
        "security", "findings", "secure")
    assert [reroute["routed_as"] for reroute in payload["reroutes"]] == ["secure"]
    assert (payload["gate"]["kind"], payload["gate"]["next_phase"]) == (routing.GATE_APPROVAL, "tester")
    assert routing.REROUTE_WOULD_CLOSE in payload["gate"]["reason"]
    assert launched == []


def test_a_report_with_a_verdict_security_cannot_give_is_never_adopted(
        config, worktree, launched, both):
    reviewed(T, config, worktree, both, "approved", "approved", launched)
    [ran] = records(T, config, parallel_gates.WHAT_RAN)
    assert (ran["outcome"], ran["verdict"]) == ("failed", None)
    next_(T, config, auto=True)
    assert history(T, config)[-1] == ("tester", None)
    assert records(T, config, parallel_gates.WHAT_ADOPTED) == []


def test_a_report_changed_after_the_run_is_not_adopted(config, worktree, launched, both):
    reviewed(T, config, worktree, both, "approved", "critical-findings", launched)
    reviewer_step = records(T, config, parallel_gates.WHAT_RAN)[0]["beside_step"]
    security_report(T, reviewer_step, "secure")  # rewritten after Relay recorded the run
    next_(T, config, auto=True)
    assert history(T, config)[-1] == ("tester", None)
    assert records(T, config, parallel_gates.WHAT_ADOPTED) == []


def test_a_commit_between_the_run_and_relay_next_leaves_the_report_unused(config, worktree, launched, both):
    reviewed(T, config, worktree, both, "approved", "secure", launched)
    change(worktree, "app/late.py")
    next_(T, config, auto=True)
    assert history(T, config)[-1] == ("tester", None)
    assert records(T, config, parallel_gates.WHAT_ADOPTED) == []
    report(T, config, "pass")
    next_(T, config, auto=True)
    assert history(T, config)[-1] == ("security", None)


def test_gate_check_names_the_same_next_phase_relay_next_takes(config, worktree, launched, both):
    reviewed(T, config, worktree, both, "approved", "secure", launched)
    gate = read_api.gate_check_payload(T, config)["gate"]
    assert (gate["state"], gate["next_phase"]) == (read_api.GATE_READY, "security")


# --- the Reviewer does not pass ------------------------------------------------------------------------------


def test_both_send_it_back_and_the_builder_is_handed_both_reports(config, worktree, launched, both, capsys):
    reviewed(T, config, worktree, both, "changes_requested", "critical-findings", launched)
    reviewer_step = records(T, config, parallel_gates.WHAT_RAN)[0]["beside_step"]
    capsys.readouterr()
    next_(T, config, auto=True)

    assert history(T, config)[-2:] == [("reviewer", "changes_requested"), ("builder", None)]
    [builder] = launched
    holding = str(settings.TASKS_DIR / T / parallel_gates.holding_name(reviewer_step))
    assert holding in builder["prompt"]
    assert f"{reviewer_step:02d}-reviewer.md" in builder["prompt"]
    assert "It is not a recorded step, and Security runs again on your fix." in builder["prompt"]
    [handed] = records(T, config, parallel_gates.WHAT_HANDED_TO_BUILDER)
    assert (handed["beside_step"], handed["verdict"]) == (reviewer_step, "critical-findings")
    assert "The Builder is handed it too" in capsys.readouterr().out
    # One review loop, as one Reviewer report sending it back always counted.
    assert read_api.status_payload(T, config)["builder_steps"]["review_loops_since_replan"] == 1


def test_a_clean_security_report_is_not_handed_to_the_builder(config, worktree, launched, both):
    reviewed(T, config, worktree, both, "changes_requested", "secure", launched)
    next_(T, config, auto=True)
    [builder] = launched
    assert "parallel/" not in builder["prompt"]
    assert records(T, config, parallel_gates.WHAT_HANDED_TO_BUILDER) == []


def test_reviewer_warnings_go_to_the_arbiter_and_the_report_is_left(config, worktree, launched, both):
    reviewed(T, config, worktree, both, "approved_with_warnings", "secure", launched)
    next_(T, config, auto=True)
    assert history(T, config)[-2:] == [("reviewer", "approved_with_warnings"), ("arbiter", None)]
    assert records(T, config, parallel_gates.WHAT_ADOPTED) == []


def test_the_next_round_runs_both_again_on_the_new_commit(config, worktree, launched, both):
    reviewed(T, config, worktree, both, "changes_requested", "critical-findings", launched)
    next_(T, config, auto=True)
    change(worktree, "app/views.py")
    report(T, config, "ready-for-review")
    both["reviewer"], both["security"] = "approved", "secure"
    next_(T, config, auto=True)
    assert len(both["calls"]) == 2
    first, second = records(T, config, parallel_gates.WHAT_RAN)
    assert first["commit"] != second["commit"]
    next_(T, config, auto=True)
    assert history(T, config)[-2:] == [("security", "secure"), ("tester", None)]


# --- a Security run that does not finish ---------------------------------------------------------------------


def test_security_past_its_limit_is_logged_and_does_not_stop_the_task(config, worktree, launched, both, capsys):
    reviewed(T, config, worktree, both, "approved", "timed_out", launched)
    out = capsys.readouterr().out
    assert "Security, started beside the Reviewer, ran past its time limit and was stopped." in out
    assert ("Time limit: Security ran 95 s against a limit of 90 s (set by agent_timeout_seconds in "
            "Relay's config). Raise it to give the role longer.") in out
    assert "The task is not stopped: Security runs in its usual place." in out
    [ran] = records(T, config, parallel_gates.WHAT_RAN)
    assert (ran["outcome"], ran["limit_seconds"], ran["limit_source"]) == ("timed_out", 90, LIMIT_SOURCE)
    assert events_of_type(T, db.EVENT_TIME_LIMIT_STOP) == []
    assert read_api.status_payload(T, config)["task"]["status"] == "in_progress"

    next_(T, config, auto=True)
    assert history(T, config)[-1] == ("tester", None)
    report(T, config, "pass")
    next_(T, config, auto=True)
    assert history(T, config)[-1] == ("security", None)


def test_a_failed_security_start_is_logged_and_does_not_stop_the_task(config, worktree, launched, both, capsys):
    reviewed(T, config, worktree, both, "approved", "failed", launched)
    out = capsys.readouterr().out
    assert "Security, started beside the Reviewer, did not finish: claude exited with code 2." in out
    next_(T, config, auto=True)
    assert history(T, config)[-1] == ("tester", None)


# --- routing --------------------------------------------------------------------------------------------------


def routed(phase: str, verdict: str, **given) -> routing.RoutingDecision:
    config = dict(settings.DEFAULT_CONFIG)
    state = {"history": [], "deploy_intent": False}
    return routing.decide_routing(state, phase, verdict, config, sizing=sizing.FULL_CHAIN, **given)


def test_a_tester_pass_skips_security_only_while_its_pass_stands():
    assert routed("tester", "pass").next_phase == "security"
    standing = routed("tester", "pass", security_stands_at=5)
    assert standing.outcome == routing.ROUTE_COMPLETE_SKIPPING_OPS
    assert "Security passed this commit at step 5" in standing.reason


def test_a_tester_fail_goes_to_the_builder_whatever_security_said():
    assert routed("tester", "fail", security_stands_at=5).next_phase == "builder"


def test_a_waiting_report_changes_only_a_plain_pass_of_the_reviewer():
    assert routed("reviewer", "approved", security_report_waiting=True).next_phase == "security"
    assert routed("reviewer", "approved").next_phase == "tester"
    assert routed("reviewer", "changes_requested", security_report_waiting=True).next_phase == "builder"
    warned = routed("reviewer", "approved_with_warnings", security_report_waiting=True)
    assert warned.next_phase == settings.ARBITER
    overridden = routed("reviewer", "approved", security_report_waiting=True, force_phase="tester")
    assert overridden.next_phase == "tester"


# --- running two roles at once --------------------------------------------------------------------------------


def shell(script: str, timeout_seconds: int) -> agents.RoleLaunch:
    return agents.RoleLaunch(["sh", "-c", script], None, timeout_seconds)


def test_two_roles_run_at_the_same_time(tmp_path):
    started = time.monotonic()
    runs = agents.run_roles_together([
        shell(f"sleep 2; touch {tmp_path / 'first'}", 30),
        shell(f"sleep 2; touch {tmp_path / 'second'}; exit 3", 30)])
    assert time.monotonic() - started < 3.5  # one after the other would take 4 s
    assert [(run.returncode, run.timed_out) for run in runs] == [(0, False), (3, False)]
    assert (tmp_path / "first").exists() and (tmp_path / "second").exists()


def test_one_role_past_its_limit_is_stopped_while_the_other_finishes(tmp_path, monkeypatch):
    monkeypatch.setattr(agents, "STOP_GRACE_SECONDS", 1)
    runs = agents.run_roles_together([
        shell(f"sleep 2; touch {tmp_path / 'finished'}", 30),
        shell(f"sleep 30; touch {tmp_path / 'never'}", 1)])
    assert (runs[0].returncode, runs[0].timed_out) == (0, False)
    assert (runs[1].returncode, runs[1].timed_out) == (None, True)
    assert runs[1].ran_seconds >= 1
    assert (tmp_path / "finished").exists() and not (tmp_path / "never").exists()


def test_an_interrupt_stops_both_roles(tmp_path, monkeypatch):
    monkeypatch.setattr(agents, "STOP_GRACE_SECONDS", 1)

    real_sleep, calls = time.sleep, []

    def interrupted_once(seconds):
        calls.append(seconds)
        if len(calls) == 1:
            raise KeyboardInterrupt
        real_sleep(seconds)
    monkeypatch.setattr(agents.time, "sleep", interrupted_once)
    with pytest.raises(KeyboardInterrupt):
        agents.run_roles_together([shell(f"sleep 2; touch {tmp_path / 'one'}", 30),
                                   shell(f"sleep 2; touch {tmp_path / 'two'}", 30)])
    real_sleep(2.5)
    assert not (tmp_path / "one").exists() and not (tmp_path / "two").exists()


# --- time limits and timing -----------------------------------------------------------------------------------


@pytest.mark.parametrize("config, source", [
    ({"roles": {"reviewer": {"timeout_seconds": 600}}, "agent_timeout_seconds": 900},
     "roles.reviewer.timeout_seconds"),
    ({"agent_timeout_seconds": 900}, "agent_timeout_seconds"),
    ({"roles": {"reviewer": {"timeout_seconds": "soon"}}}, agents.DEFAULT_LIMIT_SOURCE),
    ({}, agents.DEFAULT_LIMIT_SOURCE),
])
def test_launch_settings_name_where_the_time_limit_came_from(config, source):
    assert agents.launch_settings("reviewer", config).timeout_source == source


def test_the_diagnosis_names_the_setting_to_raise():
    assert agents.time_limit_diagnosis("builder", 610, 600, "roles.builder.timeout_seconds") == (
        "Time limit: Builder ran 610 s against a limit of 600 s (set by "
        "roles.builder.timeout_seconds in Relay's config). Raise it to give the role longer.")
    assert agents.time_limit_diagnosis("builder", 7201, 7200, agents.DEFAULT_LIMIT_SOURCE) == (
        "Time limit: Builder ran 7201 s against a limit of 7200 s (Relay's default). To give it "
        "longer, set roles.builder.timeout_seconds in Relay's config.")
    assert agents.time_limit_diagnosis("builder", 7201, 7200, None) == (
        "Time limit: Builder ran 7201 s against a limit of 7200 s.")


def test_a_steps_verdict_event_carries_how_long_it_took(config, worktree, launched):
    builder_reports_ready(T, config, worktree, risky="no", launched=launched)
    next_(T, config)
    verdicts = events_of_type(T, db.EVENT_VERDICT_RECORDED)
    assert verdicts and all(isinstance(event["payload"]["duration_seconds"], int)
                            and event["payload"]["duration_seconds"] >= 0 for event in verdicts)
    assert db.ledger_version(settings.get_db_connection()) == db.LEDGER_VERSION


def test_status_shows_each_steps_time_and_the_time_by_phase(config, worktree, launched, both, capsys):
    reviewed(T, config, worktree, both, "approved", "secure", launched)
    next_(T, config, auto=True)
    payload = read_api.status_payload(T, config)
    security = next(entry for entry in payload["history"] if entry["phase"] == "security")
    assert security["duration_seconds"] == 42  # the run beside the Reviewer, not the adoption
    open_step = payload["history"][-1]
    assert (open_step["phase"], open_step["duration_seconds"]) == ("tester", None)
    assert payload["phase_seconds"]["security"] == 42
    assert set(payload["phase_seconds"]) == {"builder", "reviewer", "security"}
    assert [record["what"] for record in payload["parallel_gates"]] == ["ran", "adopted"]

    capsys.readouterr()
    commands.cmd_status(T, config)
    out = capsys.readouterr().out
    assert "-> secure (" in out and ", took 42 s)" in out
    assert "Time by phase (dispatch to report; includes any sleep noted below):" in out
    assert "    security: 42 s" in out
    assert "Security beside the Reviewer:" in out
    assert "became this step" in out


def test_durations_in_words():
    assert [timing.in_words(seconds) for seconds in (0, 59, 60, 3599, 3600, 7500)] == [
        "0 s", "59 s", "1 min", "59 min", "1 h 0 min", "2 h 5 min"]


def test_the_files_backend_has_no_timing_and_no_parallel_gate(config):
    files = dict(config, persistence_backend="files")
    assert timing.step_durations(T, files) == {}
    assert parallel_gates.read(T, files) == []
    assert parallel_gates.start_check(T, {}, files) == (None, None)
