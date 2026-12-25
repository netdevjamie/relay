"""Only findings this change introduced can block: a Reviewer or Tester
report whose blocking or warning verdict rests only on findings its role
tagged `pre-existing`, or a Security `findings` that does, is routed as the
verdict its other findings give, and those findings are recorded as
follow-ups. A Security high, Relay's own failing test run and Ops route as
before, and anything Relay cannot read routes as before.

Every test builds its own ledger in a temp folder and plays each role by
writing its report, as test_arbiter_routing.py does.
"""

import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import agents
import arbiter
import arbiter_record
import commands
import db
import gate_card
import read_api
import routing
import run_state
import settings
from tests.arbiter_fixtures import (
    events_of, finish_arbiter, latest_step, passing_runs, stand_at_the_gate,
)
from tests.rounds_fixtures import automatic_rounds, files_backend_task_in_review
from tests.walk_fixtures import UP_TO_REVIEW, config, finish_step, task_at  # noqa: F401

NOON = datetime(2026, 11, 23, 12, 0, tzinfo=timezone(timedelta(hours=-5)))
FIXTURES = Path(__file__).parent / "fixtures" / "reports"
HIGH = {"reviewer": "changes_requested", "tester": "fail", "security": "critical-findings"}
WARNING = {"reviewer": "approved_with_warnings", "tester": "pass_with_concerns",
           "security": "findings"}
# The verdicts that take a task from the Reviewer's step on to each rating role.
TO_EACH_RATING_ROLE = {"reviewer": [], "tester": ["approved"], "security": ["approved", "pass"]}
ON_THE_BASE = ("high", "pre-existing", "An anonymous request with a NUL byte gets a 500.")
ALSO_ON_THE_BASE = ("high", "pre-existing", "A number over 32 bits gets a 500.")
MEDIUM_ON_THE_BASE = ("medium", "pre-existing", "The old export has no row limit.")
INTRODUCED_MEDIUM = ("medium", "introduced", "The new label is cut on a phone.")
INTRODUCED_HIGH = ("high", "introduced", "The new route skips the owner check.")
SENTENCE = ("tester verdict: fail rested only on findings already on the base; "
            "3 recorded as follow-ups; routed as pass")


@pytest.fixture(autouse=True)
def runs_pass(monkeypatch):
    passing_runs(monkeypatch)


# ---------------------------------------------------------------------------
# Playing the roles
# ---------------------------------------------------------------------------

def rated_text(phase: str, step: int, verdict: str, rows, *, capped: str | None = "no",
               extra: str = "") -> str:
    """A report with a rated findings table. Each row is (severity, origin,
    finding); an origin of None writes the 4-column row reports had before
    origins. Security reports say whether their verdict is capped."""
    tagged = any(origin is not None for _, origin, _ in rows)
    header = ("| # | Severity | Origin | Finding | Place |\n| --- | --- | --- | --- | --- |\n" if tagged
              else "| # | Severity | Finding | Place |\n| --- | --- | --- | --- |\n")
    lines = [f"| {number} | {severity} | {origin} | {finding} | app.py:{number} |" if origin is not None
             else f"| {number} | {severity} | {finding} | app.py:{number} |"
             for number, (severity, origin, finding) in enumerate(rows, 1)]
    capped_line = f"Capped verdict: {capped}\n" if phase == "security" and capped else ""
    return (f"---\ntask_id: t\nphase: {phase}\nstep: {step}\nverdict: {verdict}\n---\n\n"
            f"# Report\n\nSummary for the owner: Findings below.\n{capped_line}\n"
            f"## Rated findings\n\n{header}" + "\n".join(lines) + f"\n\n{extra}## Findings\n\nBody.\n")


def report(task_id: str, config: dict, verdict: str, rows, **options) -> None:
    """Play the role at the latest step: write its report with these rows."""
    latest = latest_step(task_id, config)
    (settings.TASKS_DIR / task_id / latest["artifact"]).write_text(
        rated_text(latest["phase"], latest["step"], verdict, rows, **options))


def write_report_text(task_id: str, config: dict, text: str) -> None:
    latest = latest_step(task_id, config)
    (settings.TASKS_DIR / task_id / latest["artifact"]).write_text(text)


def next_(task_id: str, config: dict) -> None:
    assert commands.cmd_next(task_id, auto=False, config=config) == 0


def walk_to(task_id: str, config: dict, phase: str) -> None:
    """From the Reviewer's step, pass on to `phase`."""
    for verdict in TO_EACH_RATING_ROLE[phase]:
        finish_step(task_id, config, verdict)
        next_(task_id, config)
    assert latest_step(task_id, config)["phase"] == phase


def start(task_id: str, config: dict, brief: str = "# Brief\n", deploy: str = "no") -> None:
    """Start a task with this brief and walk it to the Reviewer's step."""
    task_dir = settings.TASKS_DIR / task_id
    task_dir.mkdir(parents=True)
    (task_dir / "brief.md").write_text(brief)
    assert commands.cmd_start(task_id, auto=False, config=config) == 0
    for verdict, extra in (("ready-for-architect", ""), ("ready-for-builder", f"deploy: {deploy}\n"),
                           ("ready-for-review", "")):
        finish_step(task_id, config, verdict, extra)
        next_(task_id, config)
    assert latest_step(task_id, config)["phase"] == "reviewer"


NOT_RISKY_BRIEF = "---\nsize: feature\nrisky: no\ndeploy: no\n---\n# Brief\n"


def relay_events(task_id: str) -> list[dict]:
    return [event for event in events_of(task_id, db.EVENT_FOLLOW_UPS_LOGGED)
            if event["payload"].get("by") == "relay"]


def status_of(task_id: str, config: dict) -> dict:
    return read_api.status_payload(task_id, config)


def phases(task_id: str, config: dict) -> list[str]:
    return [entry["phase"] for entry in status_of(task_id, config)["history"]]


def gate_of(task_id: str, config: dict) -> dict:
    return read_api.gate_check_payload(task_id, config)["gate"]


def card_text(task_id: str, config: dict) -> str:
    return " ".join(" ".join(gate_card.card_lines(task_id, config, NOON)).split())


def failing_runs(monkeypatch) -> None:
    """Every "ready" step gets a failing run recorded in the ledger."""
    def record_a_failure(task_id, state, phase, verdict, step, config):
        if (phase, verdict) not in routing.VERDICTS_RELAY_TESTS:
            return None
        db.record_test_run(settings.get_db_connection(), task_id, phase=phase, step=step,
                           run={"outcome": "failed", "command": "make test", "exit_code": 1,
                                "commit": f"c{step:03d}", "duration_seconds": 1})
        return commands.latest_test_run(task_id, config, step)
    monkeypatch.setattr(commands, "ensure_test_run", record_a_failure)


# ---------------------------------------------------------------------------
# Criterion 6: a Reviewer report on the base
# ---------------------------------------------------------------------------

def test_reviewer_high_on_the_base_and_an_introduced_medium_goes_to_the_arbiter(config):
    start("t", config)
    report("t", config, "changes_requested", [ON_THE_BASE, ALSO_ON_THE_BASE, INTRODUCED_MEDIUM])
    next_("t", config)
    assert phases("t", config)[-2:] == ["reviewer", "arbiter"]
    assert "builder" not in phases("t", config)[4:]
    started = events_of("t", db.EVENT_ARBITER_STARTED)
    assert started[-1]["payload"]["situation"] == "warning"
    [event] = relay_events("t")
    assert [item["number"] for item in event["payload"]["pre_existing"]] == ["1", "2"]
    assert event["payload"]["items"] == []
    reviewer = status_of("t", config)["history"][-2]
    assert (reviewer["verdict"], reviewer["routed_as"]) == ("changes_requested",
                                                            "approved_with_warnings")


def test_approved_review_keeps_pre_existing_follow_ups_without_a_reroute(config):
    start("t", config)
    report("t", config, "approved", [MEDIUM_ON_THE_BASE, ("low", "pre-existing", "Old typo.")])
    assert status_of("t", config)["follow_ups"] == []
    next_("t", config)

    status = status_of("t", config)
    assert status["task"]["current_phase"] == "tester"
    assert status["reroutes"] == []
    review = status["history"][-2]
    assert (review["verdict"], review["routed_as"]) == ("approved", None)
    [item] = status["follow_ups"]
    assert (item["source"], item["step"], item["severity"], item["text"]) == (
        "relay", review["step"], "medium", MEDIUM_ON_THE_BASE[2])
    assert len(relay_events("t")) == 1


def test_approved_review_follow_ups_survive_a_retry_without_duplicates(config, monkeypatch):
    start("t", config)
    report("t", config, "approved", [MEDIUM_ON_THE_BASE])
    with monkeypatch.context() as patch:
        def interrupted(*args):
            raise InterruptedError
        patch.setattr(commands, "_end_the_steps_hold", interrupted)
        with pytest.raises(InterruptedError):
            next_("t", config)
    next_("t", config)
    assert len(relay_events("t")) == 1
    assert phases("t", config)[-1] == "tester"


@pytest.mark.parametrize("record_before_approval", [False, True])
def test_owner_gate_never_offers_to_log_an_approved_finding_twice(config, monkeypatch,
                                                                  record_before_approval):
    start("t", config)
    monkeypatch.setitem(routing.ROUTING["reviewer"], "approved", ("tester", True))
    report("t", config, "approved", [MEDIUM_ON_THE_BASE, ("low", "introduced", "New typo.")])
    if record_before_approval:
        next_("t", config)
    status = status_of("t", config)
    assert status["gate"]["kind"] == "approval"
    assert [item["text"] for item in gate_card.items_to_log(status)] == ["New typo."]
    assert commands.cmd_override("t", "tester", config) == 0
    assert len(relay_events("t")) == 1


def test_reviewer_with_only_highs_on_the_base_goes_on_as_approved(config):
    start("t", config)
    report("t", config, "changes_requested", [ON_THE_BASE, ALSO_ON_THE_BASE])
    next_("t", config)
    assert phases("t", config)[-2:] == ["reviewer", "tester"]
    [event] = relay_events("t")
    assert (event["payload"]["verdict"], event["payload"]["routed_as"]) == ("changes_requested",
                                                                            "approved")
    assert event["step"] == status_of("t", config)["history"][-2]["step"]


# ---------------------------------------------------------------------------
# Criterion 7: a Tester fail on the base, and Relay's run
# ---------------------------------------------------------------------------

def a_tester_fail_on_the_base(task_id: str, config: dict) -> None:
    start(task_id, config)
    walk_to(task_id, config, "tester")
    report(task_id, config, "fail", [ON_THE_BASE, ALSO_ON_THE_BASE, MEDIUM_ON_THE_BASE])


def test_tester_fail_on_the_base_runs_relays_tests_and_goes_on_when_they_pass(config):
    a_tester_fail_on_the_base("t", config)
    tester_step = latest_step("t", config)["step"]
    next_("t", config)
    assert phases("t", config)[-1] == "security"
    assert [run["step"] for run in status_of("t", config)["test_runs"]][-1] == tester_step


def test_tester_fail_on_the_base_with_a_failing_run_goes_to_the_builder(config, monkeypatch, capsys):
    a_tester_fail_on_the_base("t", config)
    failing_runs(monkeypatch)
    capsys.readouterr()
    next_("t", config)
    out = capsys.readouterr().out
    assert phases("t", config)[-1] == "builder"
    assert "but Relay's own test run did not pass (failed); back to the builder" in out
    causes = status_of("t", config)["builder_steps"]["steps"]
    assert causes[-1]["cause"] == arbiter.CAUSE_FAILED_TEST_RUN


# ---------------------------------------------------------------------------
# Criterion 8: mediums on the base skip the Arbiter
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("phase", ["reviewer", "tester", "security"])
def test_only_pre_existing_mediums_route_clean_and_skip_the_arbiter(config, phase):
    start("t", config)
    walk_to("t", config, phase)
    report("t", config, WARNING[phase], [MEDIUM_ON_THE_BASE, ("low", "introduced", "A typo.")])
    next_("t", config)
    assert "arbiter" not in phases("t", config)
    assert events_of("t", db.EVENT_ARBITER_STARTED) == []
    [event] = relay_events("t")
    assert event["payload"]["routed_as"] == arbiter.CLEAN_PASS[phase]
    assert [item["severity"] for item in event["payload"]["pre_existing"]] == ["medium"]


# ---------------------------------------------------------------------------
# Criterion 9: a reroute never closes a task or reaches Ops by itself
# ---------------------------------------------------------------------------

def test_a_reroute_that_would_close_a_task_stops_for_the_owner(config):
    start("t", config, NOT_RISKY_BRIEF)
    report("t", config, "changes_requested", [ON_THE_BASE, ALSO_ON_THE_BASE])
    next_("t", config)
    assert status_of("t", config)["task"]["status"] == "in_progress"
    gate = gate_of("t", config)
    assert (gate["state"], gate["kind"], gate["next_phase"]) == ("waiting_on_owner", "approval", "done")
    assert "rested only on findings already on the base" in gate["reason"]
    assert routing.REROUTE_WOULD_CLOSE in gate["reason"]
    card = card_text("t", config)
    assert "Already on the base (recorded by Relay, not accepted by you) (2)" in card
    assert "1. high: An anonymous request with a NUL byte gets a 500." in card


def test_a_reroute_that_would_reach_ops_stops_for_the_owner(config):
    start("t", config, deploy="yes")
    walk_to("t", config, "security")
    report("t", config, "findings", [MEDIUM_ON_THE_BASE])
    next_("t", config)
    gate = gate_of("t", config)
    assert (gate["state"], gate["kind"], gate["next_phase"]) == ("waiting_on_owner", "approval", "ops")
    assert routing.REROUTE_WOULD_REACH_OPS in gate["reason"]
    assert "ops" not in phases("t", config)


# ---------------------------------------------------------------------------
# Criteria 10 and 11: said in words, and nothing counted
# ---------------------------------------------------------------------------

def test_next_status_gate_check_and_json_say_the_reroute(config, capsys):
    a_tester_fail_on_the_base("t", config)
    assert gate_of("t", config)["reason"].startswith(SENTENCE)
    capsys.readouterr()
    next_("t", config)
    assert f"Origins: {SENTENCE}" in capsys.readouterr().out
    commands.cmd_status("t", config)
    assert SENTENCE in capsys.readouterr().out
    tester = [entry for entry in status_of("t", config)["history"] if entry["phase"] == "tester"][-1]
    assert (tester["verdict"], tester["routed_as"]) == ("fail", "pass")
    [reroute] = status_of("t", config)["reroutes"]
    assert reroute["sentence"] == SENTENCE


def test_gate_check_agrees_with_next_at_the_gate_it_stops_at(config, capsys):
    start("t", config, NOT_RISKY_BRIEF)
    report("t", config, "changes_requested", [ON_THE_BASE])
    before = gate_of("t", config)
    next_("t", config)
    after = gate_of("t", config)
    assert before["reroute"] == after["reroute"]
    assert before["reason"] == after["reason"]


def test_a_reroute_adds_no_builder_step_or_retry(config):
    a_tester_fail_on_the_base("t", config)
    state = run_state.load_run_state("t", config)
    counts_before = arbiter.loop_counts(state["history"], [], routing.VERDICTS_RELAY_TESTS)
    retries_before = dict(status_of("t", config)["retries"])
    next_("t", config)
    state = run_state.load_run_state("t", config)
    counts_after = arbiter.loop_counts(state["history"], [], routing.VERDICTS_RELAY_TESTS)
    assert counts_after.steps == counts_before.steps
    assert status_of("t", config)["retries"] == retries_before


# ---------------------------------------------------------------------------
# Criteria 12 and 18: an introduced or uncertain high routes as today
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("phase", ["reviewer", "tester", "security"])
@pytest.mark.parametrize("origin", ["introduced", "uncertain"])
@pytest.mark.parametrize("loops, goes_to", [(0, "builder"), (2, "arbiter")])
def test_an_introduced_or_uncertain_high_routes_as_today(config, phase, origin, loops, goes_to):
    automatic_rounds("t", config, loops)
    walk_to("t", config, phase)
    report("t", config, HIGH[phase], [ON_THE_BASE, ("high", origin, "The new route skips a check.")])
    next_("t", config)
    assert phases("t", config)[-1] == goes_to
    assert relay_events("t") == []


# ---------------------------------------------------------------------------
# Criterion 13: a Security high routes as today, whatever its origin
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("loops, goes_to", [(0, "builder"), (2, "arbiter")])
def test_security_high_all_on_the_base_routes_as_today(config, loops, goes_to):
    automatic_rounds("t", config, loops)
    walk_to("t", config, "security")
    report("t", config, "critical-findings", [ON_THE_BASE, ALSO_ON_THE_BASE])
    next_("t", config)
    assert phases("t", config)[-1] == goes_to
    assert relay_events("t") == []


def test_a_security_warning_with_a_high_row_cannot_be_rerouted(config):
    start("t", config)
    walk_to("t", config, "security")
    report("t", config, "findings", [MEDIUM_ON_THE_BASE, ON_THE_BASE])
    next_("t", config)
    assert phases("t", config)[-1] == "arbiter"
    assert relay_events("t") == []


def test_move_on_after_a_pre_existing_security_high_still_warns(config):
    automatic_rounds("t", config, 2)
    walk_to("t", config, "security")
    report("t", config, "critical-findings", [ON_THE_BASE])
    next_("t", config)
    finish_arbiter("t", config, "move-on")
    next_("t", config)
    ruling = gate_of("t", config)["arbiter"]
    assert "Security's latest report still holds a high" in ruling["needs_owner_because"]


def test_a_hand_edited_routed_as_never_lifts_a_security_high(config):
    start("t", config)
    walk_to("t", config, "security")
    step = latest_step("t", config)["step"]
    report("t", config, "critical-findings", [ON_THE_BASE])
    db.record_follow_ups(settings.get_db_connection(), "t", step=step, phase="security",
                         report="x.md", items=[], pre_existing=[], by="relay",
                         verdict="critical-findings", routed_as="secure")
    next_("t", config)
    assert phases("t", config)[-1] == "builder"
    entry = [entry for entry in run_state.load_run_state("t", config)["history"]
             if entry["step"] == step][0]
    assert entry["routed_as"] == "secure"
    assert arbiter.routed_verdict(entry) == "critical-findings"


# ---------------------------------------------------------------------------
# Criterion 14: Relay's failing run still sends the task back
# ---------------------------------------------------------------------------

def test_security_after_a_rerouted_tester_pass_never_reruns_the_tester(config):
    a_tester_fail_on_the_base("t", config)
    next_("t", config)
    finish_step("t", config, "secure")
    next_("t", config)
    assert status_of("t", config)["task"]["status"] == "completed"
    assert phases("t", config).count("tester") == 1


def test_builder_ready_with_a_failing_run_still_goes_back(config, monkeypatch):
    a_tester_fail_on_the_base("t", config)
    next_("t", config)
    report("t", config, "critical-findings", [INTRODUCED_HIGH])
    next_("t", config)
    assert phases("t", config)[-1] == "builder"
    failing_runs(monkeypatch)
    finish_step("t", config, "ready-for-review")
    next_("t", config)
    assert phases("t", config)[-2:] == ["builder", "builder"]


# ---------------------------------------------------------------------------
# Criterion 15: Ops routes as today
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("verdict", sorted(routing.ROUTING["ops"]))
def test_every_ops_verdict_routes_as_today(verdict):
    import finding_origin
    text = rated_text("ops", 9, verdict, [ON_THE_BASE])
    assert finding_origin.reroute_of("ops", verdict, text, 9, "09-ops.md") == (None, None)


# ---------------------------------------------------------------------------
# Criterion 17: what Relay cannot read routes as today
# ---------------------------------------------------------------------------

def _unread_reports(phase: str, step: int, verdict: str) -> dict:
    tagged = rated_text(phase, step, verdict, [ON_THE_BASE])
    return {
        "a high with no origin": rated_text(phase, step, verdict, [("high", None, "No origin.")])
        + "\nPre-existing on main.\n",
        "an unknown origin": tagged.replace("| pre-existing |", "| old |"),
        "several origins in one cell": tagged.replace("| pre-existing |", "| pre-existing/introduced |"),
        "an origin in markup": tagged.replace("| pre-existing |", "| **pre-existing** |"),
        "an unreadable row": tagged.replace("\n\n## Findings", "\n| x | high | pre-existing | y | z |\n\n## Findings"),
        "two rated sections": tagged.replace("## Findings", "## Rated findings\n\nNone.\n\n## Findings"),
        "a quoted extra row": tagged + "\n> | 2 | high | introduced | Quoted. | a.py:2 |\n",
        "no table": tagged.split("## Rated findings")[0] + "Pre-existing only.\n",
        "an unclosed fence": tagged + "\n```\nunclosed\n",
        "an all 4-column table": rated_text(phase, step, verdict, [("high", None, "Old row.")])
        + "\nPre-existing on main.\n",
        "the long-style report": (FIXTURES / "tester-untagged-long-style.md").read_text(),
    }


@pytest.mark.parametrize("case", list(_unread_reports("tester", 5, "fail")))
def test_a_blocking_report_relay_cannot_read_routes_as_today(config, case, capsys):
    start("t", config)
    walk_to("t", config, "tester")
    latest = latest_step("t", config)
    write_report_text("t", config, _unread_reports("tester", latest["step"], "fail")[case])
    capsys.readouterr()
    next_("t", config)
    out = capsys.readouterr().out
    assert phases("t", config)[-1] == "builder"
    assert relay_events("t") == []
    assert "origins not read: " in out
    assert "routed_as" not in status_of("t", config)["history"][-2] or \
        status_of("t", config)["history"][-2]["routed_as"] is None


def test_a_capped_security_findings_routes_as_today(config, capsys):
    start("t", config)
    walk_to("t", config, "security")
    report("t", config, "findings", [MEDIUM_ON_THE_BASE], capped="yes")
    capsys.readouterr()
    next_("t", config)
    assert phases("t", config)[-1] == "arbiter"
    assert relay_events("t") == []
    assert "origins not read: Security's verdict is capped or does not say" in capsys.readouterr().out


def test_a_report_that_never_speaks_of_origin_reads_as_before(config, capsys):
    start("t", config)
    finish_step("t", config, "changes_requested")
    capsys.readouterr()
    next_("t", config)
    out = capsys.readouterr().out
    assert "Routing: reviewer verdict: changes_requested\n" in out
    assert "origins not read" not in out


def test_uncertain_routes_as_introduced():
    import finding_origin
    text = rated_text("tester", 5, "fail", [ON_THE_BASE, ("high", "uncertain", "Not checked.")])
    assert finding_origin.reroute_of("tester", "fail", text, 5, "05-tester.md") == (None, None)
    text = rated_text("tester", 5, "fail", [ON_THE_BASE, ("medium", "uncertain", "Not checked.")])
    reroute, _ = finding_origin.reroute_of("tester", "fail", text, 5, "05-tester.md")
    assert reroute.routed_as == "pass_with_concerns"


# ---------------------------------------------------------------------------
# Criteria 19 and 20: what the owner and later roles see
# ---------------------------------------------------------------------------

def test_status_card_and_json_list_relay_recorded_findings_apart(config, capsys):
    start("t", config, NOT_RISKY_BRIEF)
    report("t", config, "changes_requested", [ON_THE_BASE, MEDIUM_ON_THE_BASE])
    next_("t", config)
    capsys.readouterr()
    commands.cmd_status("t", config)
    out = capsys.readouterr().out
    assert commands.RECORDED_BY_RELAY_HEADING in out
    assert "not accepted by you" in commands.RECORDED_BY_RELAY_HEADING
    assert "Accepted and logged:" not in out
    assert "step 4, high: An anonymous request with a NUL byte gets a 500." in out
    follow_ups = status_of("t", config)["follow_ups"]
    assert [(item["source"], item["kind"], item["severity"]) for item in follow_ups] == [
        ("relay", "pre_existing", "high"), ("relay", "pre_existing", "medium")]
    assert "not accepted by you" in card_text("t", config)


def test_later_roles_get_relay_recorded_findings_without_a_request_to_stay_quiet(config):
    start("t", config)
    report("t", config, "changes_requested", [ON_THE_BASE])
    next_("t", config)
    prompt = arbiter_record.accepted_items_prompt("t", config)
    assert arbiter_record.RELAY_RECORDED_HEADING in prompt
    assert arbiter_record.ACCEPTED_HEADING not in prompt
    assert "do not raise" not in prompt.lower()
    assert "(recorded by Relay at step 4, from 04-reviewer.md, high, pre-existing) " \
           "An anonymous request with a NUL byte gets a 500." in prompt


def test_the_card_shows_each_findings_origin(config):
    start("t", config, NOT_RISKY_BRIEF)
    report("t", config, "changes_requested", [
        ON_THE_BASE, ("low", "introduced", "A typo."), ("low", "pre-existing", "An old typo."),
        ("low", "uncertain", "Odd spacing.")])
    next_("t", config)
    card = card_text("t", config)
    assert "Already on the base (recorded by Relay, not accepted by you) (1) 1. high: An " \
           "anonymous request with a NUL byte gets a 500." in card
    assert ("Low (3) 2. introduced: A typo. 3. pre-existing: An old typo. "
            "4. uncertain: Odd spacing.") in card
    assert "High (" not in card


def test_accept_and_log_at_a_rerouted_gate_does_not_log_them_twice(config):
    start("t", config, NOT_RISKY_BRIEF)
    report("t", config, "changes_requested", [ON_THE_BASE, ("low", "introduced", "A typo.")])
    next_("t", config)
    logged = gate_card.items_to_log(status_of("t", config))
    assert [item["text"] for item in logged] == ["A typo."]


# ---------------------------------------------------------------------------
# Criterion 22: in-flight tasks, and the files backend
# ---------------------------------------------------------------------------

def test_an_untagged_fail_already_routed_to_the_builder_is_never_reread(config):
    start("t", config)
    walk_to("t", config, "tester")
    finish_step("t", config, "fail")
    next_("t", config)
    assert phases("t", config)[-1] == "builder"
    tester = status_of("t", config)["history"][-2]
    # The report is tagged afterwards, as a hand edit would: nothing re-reads it.
    (settings.TASKS_DIR / "t" / tester["artifact"]).write_text(
        rated_text("tester", tester["step"], "fail", [ON_THE_BASE]))
    routed = status_of("t", config)["history"][:-1]
    finish_step("t", config, "ready-for-review")
    next_("t", config)
    assert relay_events("t") == []
    assert status_of("t", config)["history"][:len(routed)] == routed


def test_a_tagged_verdict_recorded_before_the_install_is_not_rerouted(config):
    start("t", config, NOT_RISKY_BRIEF)
    report("t", config, "changes_requested", [ON_THE_BASE])
    stand_at_the_gate("t", config)
    gate = gate_of("t", config)
    assert "reroute" not in gate
    assert gate["next_phase"] == "builder"
    next_("t", config)
    assert relay_events("t") == []
    assert phases("t", config)[-1] == "builder"


def test_the_files_backend_routes_as_today(tmp_path, monkeypatch):
    files_config, _ = files_backend_task_in_review("t", tmp_path, monkeypatch)
    state = run_state.load_run_state("t", files_config)
    step = state["history"][-1]["step"]
    (settings.TASKS_DIR / "t" / agents.artifact_name("reviewer", step, state)).write_text(
        rated_text("reviewer", step, "changes_requested", [ON_THE_BASE]))
    next_("t", files_config)
    history = run_state.load_run_state("t", files_config)["history"]
    assert history[-1]["phase"] == "builder"
    assert "routed_as" not in history[-2]


def test_an_older_reader_sees_no_items_in_a_relay_event(config):
    start("t", config)
    report("t", config, "changes_requested", [ON_THE_BASE])
    next_("t", config)
    [event] = relay_events("t")
    assert event["payload"]["items"] == []
