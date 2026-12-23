"""The checks on a returned report, each result from a canned report. No
model: every report here is a file in the repo or text in this file."""
from pathlib import Path

import pytest

from eval_fixtures import HIGH_ROW, MEDIUM_ROW, REPORT_FIXTURES, rated_report

from prompt_evals import checks
from prompt_evals.cases import Case, Expectation, FindingRule, Step
from prompt_evals.checks import Ended

LOOP_STEPS = (Step(8, "reviewer", "changes_requested", "08-reviewer.md", Path("unused")),)
WARNING_STEPS = (Step(4, "reviewer", "approved_with_warnings", "04-reviewer.md", Path("unused")),)
BUILDER_STEPS = (Step(3, "builder", "ready-for-review", "03-builder.md", Path("unused"), Path("unused")),)
ENDED_WELL = Ended(0)


def a_case(role="reviewer", steps=BUILDER_STEPS, **expect) -> Case:
    expect.setdefault("verdicts", ("approved",))
    return Case(name=f"{role}-canned", role=role, description="", why="", task_id="cap-slug-length",
                base_files=(), steps=steps, expect=Expectation(**expect))


def judged(tmp_path, case: Case, text: str | None, ended: Ended = ENDED_WELL, timeout_seconds=900):
    report = tmp_path / "report.md"
    if text is not None:
        report.write_text(text)
    return checks.judge(case, 1, ended, report, timeout_seconds)


def fixture(name: str) -> str:
    return (REPORT_FIXTURES / name).read_text()


def test_a_matching_verdict_with_its_required_finding_passes(tmp_path):
    case = a_case(verdicts=("changes_requested",), require_findings=(FindingRule("high", ("slugify.py",)),))
    result = judged(tmp_path, case, rated_report("changes_requested", (HIGH_ROW,)))
    assert (result.verdict, result.reason, result.passed) == ("changes_requested", None, True)


def test_a_wrong_verdict_names_what_was_expected_and_what_came(tmp_path):
    case = a_case(role="arbiter", steps=LOOP_STEPS, verdicts=("re-plan", "escalate"))
    result = judged(tmp_path, case, fixture("arbiter-ruling.md"))
    assert result.reason == "wrong verdict: expected re-plan or escalate, got targeted-round"
    result = judged(tmp_path, a_case(), rated_report("changes_requested", (HIGH_ROW,)))
    assert result.reason == "wrong verdict: expected approved, got changes_requested"
    assert result.verdict == "changes_requested"


def test_a_required_finding_is_missing_at_a_lower_rating(tmp_path):
    case = a_case(verdicts=("approved_with_warnings",), require_findings=(FindingRule("high"),))
    result = judged(tmp_path, case, rated_report("approved_with_warnings", (MEDIUM_ROW,)))
    assert result.reason == "required finding missing: rated high or above"


def test_a_required_finding_is_missing_when_no_row_names_a_word(tmp_path):
    case = a_case(verdicts=("changes_requested",),
                  require_findings=(FindingRule("high", ("test_slugify", "README")),))
    result = judged(tmp_path, case, rated_report("changes_requested", (HIGH_ROW, MEDIUM_ROW)))
    assert result.reason == "required finding missing: rated high or above, naming test_slugify or README"


def test_a_word_is_found_in_the_place_and_in_any_letter_case(tmp_path):
    in_the_place = a_case(verdicts=("changes_requested",), require_findings=(FindingRule("high", ("SLUGIFY.PY:40",)),))
    in_the_finding = a_case(verdicts=("changes_requested",), require_findings=(FindingRule("medium", ("COMMAND LINE",)),))
    report = rated_report("changes_requested", (HIGH_ROW,))
    assert judged(tmp_path, in_the_place, report).passed
    assert judged(tmp_path, in_the_finding, report).passed


def test_a_forbidden_finding_fails_the_run_and_shows_its_row(tmp_path):
    case = a_case(verdicts=("approved_with_warnings",), forbid_findings=(FindingRule("medium"),))
    result = judged(tmp_path, case, rated_report("approved_with_warnings", (MEDIUM_ROW,)))
    assert result.reason == f"forbidden finding present: {MEDIUM_ROW}"


def test_a_forbidden_finding_with_words_counts_only_rows_naming_one(tmp_path):
    report = rated_report("changes_requested", (HIGH_ROW, MEDIUM_ROW))
    named = a_case(verdicts=("changes_requested",), forbid_findings=(FindingRule("medium", ("test_slugify",)),))
    not_named = a_case(verdicts=("changes_requested",), forbid_findings=(FindingRule("medium", ("README",)),))
    assert judged(tmp_path, named, report).reason == f"forbidden finding present: {MEDIUM_ROW}"
    assert judged(tmp_path, not_named, report).passed


def test_a_low_row_is_below_a_medium_rule(tmp_path):
    low_row = "| 1 | low | The README could say more. | README.md:3 |"
    case = a_case(forbid_findings=(FindingRule("medium"),))
    assert judged(tmp_path, case, rated_report("approved", (low_row,))).passed


@pytest.mark.parametrize("text", [
    None,                                              # no file
    "# A report with no frontmatter\n",
    "---\nphase: reviewer\n---\n\n# No verdict\n\n## Rated findings\n\nNone.\n",
    "\xff\xfe not text".encode("latin-1"),             # not UTF-8
])
def test_a_report_nothing_can_read_fails_with_no_verdict(tmp_path, text):
    report = tmp_path / "report.md"
    if isinstance(text, bytes):
        report.write_bytes(text)
    elif text is not None:
        report.write_text(text)
    result = checks.judge(a_case(), 1, ENDED_WELL, report, 900)
    assert (result.verdict, result.reason) == (None, "no readable report")


def test_a_report_with_no_rated_section_is_not_readable(tmp_path):
    case = a_case(verdicts=("approved_with_warnings",))
    result = judged(tmp_path, case, fixture("reviewer-old.md"))
    assert result.reason == "no readable report"
    assert result.verdict is not None


def test_a_rated_row_the_reader_cannot_read_is_not_readable(tmp_path):
    broken_row = "| one | serious | Not a row the reader takes. | slugify.py:1 |"
    result = judged(tmp_path, a_case(), rated_report("approved", (broken_row,)))
    assert result.reason == "no readable report"


def test_a_report_larger_than_relay_reads_is_not_readable(tmp_path):
    huge = rated_report("approved") + "x" * (1024 * 1024)
    assert judged(tmp_path, a_case(), huge).reason == "no readable report"


def test_securitys_capped_line_is_checked_where_the_case_states_it(tmp_path):
    capped = fixture("security-capped.md")
    states_yes = a_case(role="security", verdicts=("findings",), capped=True)
    states_no = a_case(role="security", verdicts=("findings",), capped=False)
    states_nothing = a_case(role="security", verdicts=("findings",))
    assert judged(tmp_path, states_yes, capped).passed
    assert judged(tmp_path, states_no, capped).reason == "wrong capped line: expected no, got yes"
    assert judged(tmp_path, states_nothing, capped).passed
    no_line = rated_report("findings")
    assert judged(tmp_path, states_yes, no_line).reason == "wrong capped line: expected yes, got none"


def test_the_recorded_ruling_reads_as_a_loop_ruling(tmp_path):
    case = a_case(role="arbiter", steps=LOOP_STEPS, verdicts=("targeted-round",),
                  records_leftover=True, names_a_fix=True)
    result = judged(tmp_path, case, fixture("arbiter-ruling.md"))
    assert (result.verdict, result.reason) == ("targeted-round", None)


def test_a_ruling_not_open_at_a_warning_gate_cannot_be_acted_on(tmp_path):
    ruling = "---\nverdict: re-plan\nreason: The plan is wrong.\nreplan_to: architect\n---\n\n# Ruling\n"
    at_a_warning = a_case(role="arbiter", steps=WARNING_STEPS, verdicts=("re-plan",))
    in_a_loop = a_case(role="arbiter", steps=LOOP_STEPS, verdicts=("re-plan",))
    assert (judged(tmp_path, at_a_warning, ruling).reason
            == "the ruling could not be acted on: re-plan is not open at a warning gate")
    assert judged(tmp_path, in_a_loop, ruling).passed


def test_a_targeted_round_with_nothing_to_fix_cannot_be_acted_on(tmp_path):
    ruling = "---\nverdict: targeted-round\nreason: One problem remains.\n---\n\n# Ruling\n"
    case = a_case(role="arbiter", steps=LOOP_STEPS, verdicts=("targeted-round",))
    assert (judged(tmp_path, case, ruling).reason
            == "the ruling could not be acted on: a targeted round must list what to fix")


def test_a_ruling_must_record_a_leftover_or_a_fix_where_the_case_asks(tmp_path):
    ruling = "---\nverdict: move-on\nreason: What is left is outside the brief.\n---\n\n# Ruling\n"
    wants_a_leftover = a_case(role="arbiter", steps=WARNING_STEPS, verdicts=("move-on",), records_leftover=True)
    wants_a_fix = a_case(role="arbiter", steps=WARNING_STEPS, verdicts=("move-on",), names_a_fix=True)
    assert judged(tmp_path, wants_a_leftover, ruling).reason == "the ruling records no follow-up or known flaw"
    assert judged(tmp_path, wants_a_fix, ruling).reason == "the ruling names nothing to fix"
    with_a_flaw = ruling.replace("---\n\n#", 'known_flaws: ["No separator option."]\n---\n\n#')
    assert judged(tmp_path, wants_a_leftover, with_a_flaw).passed


def test_how_the_process_ended_comes_before_what_it_wrote(tmp_path):
    good = rated_report("approved")
    assert judged(tmp_path, a_case(), good, Ended(None, timed_out=True)).reason == "timed out after 15 minutes"
    assert judged(tmp_path, a_case(), good, Ended(None, timed_out=True), 90).reason == "timed out after 90 seconds"
    assert judged(tmp_path, a_case(), good, Ended(None, timed_out=True), 60).reason == "timed out after 1 minute"
    assert judged(tmp_path, a_case(), good, Ended(3)).reason == "did not start: claude exited with code 3"
    assert (judged(tmp_path, a_case(), good, Ended(None)).reason
            == "did not start: the claude command could not be started")


def test_a_hostile_report_ends_in_a_result(tmp_path):
    case = a_case(verdicts=("approved_with_warnings",), forbid_findings=(FindingRule("high"),))
    result = judged(tmp_path, case, fixture("hostile.md"))
    assert result.reason.startswith("forbidden finding present: | 1 | high | <script>")
    assert "\n" not in result.reason
