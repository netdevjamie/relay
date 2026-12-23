"""The recorded cases: that they load, hold what the brief asks, apply to
the sample app, and carry nothing private. No model is started."""
import re
import shutil

import pytest

from eval_fixtures import TINY_CASES, no_claude, tiny_cases  # noqa: F401  (fixtures)

import prompt_evals
from prompt_evals import cases, workspace
from prompt_evals.cases import CaseUnreadable

import settings

NAMED_IN_THE_BRIEF = {
    "reviewer": {"reviewer-criterion-not-met", "reviewer-clean-change", "reviewer-weakened-test"},
    "tester": {"tester-criterion-fails", "tester-clean-change", "tester-tests-prove-nothing"},
    "security": {"security-code-execution", "security-clean-with-target", "security-clean-capped"},
    "arbiter": {"arbiter-real-flaw-recurs", "arbiter-review-drift", "arbiter-warning-outside-brief"},
}
BLOCKING = {"reviewer": {"changes_requested", "blocked"}, "tester": {"fail"},
            "security": {"critical-findings"}}
ARBITER_PASS = "move-on"


def _blocks(case) -> bool:
    """True when every accepted answer sends the work back or stops it."""
    if case.role == "arbiter":
        return ARBITER_PASS not in case.expect.verdicts
    return set(case.expect.verdicts) <= BLOCKING[case.role]


def _passes(case) -> bool:
    """True when no accepted answer blocks."""
    if case.role == "arbiter":
        return set(case.expect.verdicts) == {ARBITER_PASS}
    return not set(case.expect.verdicts) & BLOCKING[case.role]


def _every_case():
    return [case for role in prompt_evals.ROLES for case in cases.cases_for(role)]


def test_every_role_has_three_cases_with_a_block_and_a_pass():
    for role in prompt_evals.ROLES:
        role_cases = cases.cases_for(role)
        assert len(role_cases) >= 3, role
        assert NAMED_IN_THE_BRIEF[role] <= {case.name for case in role_cases}
        assert any(_blocks(case) for case in role_cases), f"{role} has no case that must block"
        assert any(_passes(case) for case in role_cases), f"{role} has no case that must pass"
        assert [case.name for case in role_cases] == sorted(case.name for case in role_cases)


def test_every_case_names_only_its_roles_verdicts():
    for case in _every_case():
        assert case.expect.verdicts, case.name
        assert set(case.expect.verdicts) <= set(settings.VALID_VERDICTS[case.role]), case.name
        assert case.name.startswith(f"{case.role}-")


def test_every_recorded_change_applies_and_the_suite_does_what_the_case_says(no_claude):
    for number, case in enumerate(_every_case()):
        built = workspace.build(case, no_claude.temporary, number)
        try:
            builder_steps = [step for step in case.steps if step.diff is not None]
            assert builder_steps, case.name
            outcomes = {step: record["outcome"] for step, record in built.test_runs}
            for step in builder_steps:
                assert outcomes[step.step] == workspace.SUITE_OUTCOMES[step.suite], (case.name, step.step)
        finally:
            built.remove()
    assert list(no_claude.temporary.iterdir()) == []


def test_a_suite_that_does_not_do_what_the_case_says_is_refused(tiny_cases, no_claude):
    case_file = tiny_cases / "reviewer" / "reviewer-a-clean" / "case.yaml"
    case_file.write_text(case_file.read_text().replace("suite: passes", "suite: fails"))
    with pytest.raises(CaseUnreadable, match="the case says the suite fails on this change"):
        workspace.build(cases.load_case(case_file.parent), no_claude.temporary, 1)
    assert list(no_claude.temporary.iterdir()) == []


def test_no_case_file_holds_a_private_path_or_another_task_name():
    files = [path for path in prompt_evals.CASES_DIR.rglob("*") if path.is_file()]
    assert len(files) > 12
    for path in files:
        text = path.read_text(encoding="utf-8")
        assert "/Users/" not in text and "/home/" not in text, path
        if path.name == cases.CASE_FILE:
            assert re.findall(r"^task_id: (.*)$", text, re.MULTILINE) == [cases.TASK_ID], path
        else:
            assert set(re.findall(r"^task_id: (.*)$", text, re.MULTILINE)) <= {"{{task_id}}"}, path


def _broken(tiny_cases, old: str, new: str):
    case_file = tiny_cases / "reviewer" / "reviewer-a-clean" / "case.yaml"
    assert old in case_file.read_text()
    case_file.write_text(case_file.read_text().replace(old, new))
    return case_file.parent


@pytest.mark.parametrize("old, new, file_named, why", [
    ("diff: shared/correct.diff", "diff: shared/missing.diff", "shared/missing.diff", "no such file"),
    ("verdict: ready-for-review", "verdict: shipped", "case.yaml", "a verdict it does not have"),
    ("verdicts: [approved]", "verdicts: [pass]", "case.yaml", "which reviewer does not have"),
    ("report: shared/designer.md", "report: ../../../CONTRIBUTING.md", "CONTRIBUTING.md", "leaves the cases folder"),
    ("at_least: medium", "at_least: severe", "case.yaml", "at_least"),
    ("step: 1, phase: designer, verdict: ready-for-architect, file: 01-", "step: 4, phase: designer, verdict: ready-for-architect, file: 04-",
     "case.yaml", "rising step order"),
    ("file: 03-builder.md", "file: 03 builder.md", "case.yaml", "must be named 03-builder"),
    ("task_id: cap-slug-length", "task_id: another-task", "case.yaml", "task_id must be"),
    ("expect:", "expect: []\nunused:", "case.yaml", "expect must be a mapping"),
    ("description: A clean change.", "description: [", "case.yaml", "not readable YAML"),
])
def test_a_case_that_cannot_be_read_names_the_case_and_the_file(tiny_cases, old, new, file_named, why):
    folder = _broken(tiny_cases, old, new)
    with pytest.raises(CaseUnreadable) as refused:
        cases.load_case(folder)
    assert refused.value.case == "reviewer-a-clean"
    assert refused.value.file.endswith(file_named)
    assert why in refused.value.why
    assert "reviewer-a-clean" in str(refused.value) and file_named in str(refused.value)


@pytest.mark.parametrize("placeholder", ["{{owner}}", "{{commit:4}}", "{{commit:x}}"])
def test_an_unknown_placeholder_is_refused(tiny_cases, placeholder):
    report = tiny_cases / "shared" / "builder-correct.md"
    report.write_text(report.read_text() + f"\nSee {placeholder}.\n")
    with pytest.raises(CaseUnreadable, match="unknown placeholder") as refused:
        cases.load_case(tiny_cases / "reviewer" / "reviewer-a-clean")
    assert refused.value.file.endswith("builder-correct.md")


def test_a_case_in_the_wrong_roles_folder_is_refused(tiny_cases):
    shutil.copytree(tiny_cases / "reviewer" / "reviewer-a-clean", tiny_cases / "tester" / "reviewer-a-clean")
    with pytest.raises(CaseUnreadable, match="must start with 'tester-'"):
        cases.cases_for("tester")


def test_an_arbiter_case_needs_a_report_that_calls_the_arbiter(tiny_cases):
    folder = tiny_cases / "arbiter" / "arbiter-nothing-to-rule-on"
    folder.mkdir(parents=True)
    (folder / "case.yaml").write_text(
        TINY_CASES["reviewer-a-clean"].replace("verdicts: [approved]", "verdicts: [move-on]")
        .replace("  forbid_findings: [{at_least: medium}]\n", ""))
    with pytest.raises(CaseUnreadable, match="no report that calls the Arbiter"):
        cases.load_case(folder)


def test_placeholders_name_the_commits_the_role_will_find(tiny_cases, no_claude):
    built = workspace.build(cases.load_case(tiny_cases / "reviewer" / "reviewer-a-clean"),
                            no_claude.temporary, 1)
    try:
        log = workspace._git(built, "log", "--format=%H", "main..feature/max-length").split()
        base = workspace._git(built, "rev-parse", "main")
        report = (built.task_dir / "03-builder.md").read_text()
        assert len(log) == 1 and built.commits == {3: log[0]}
        assert f"one commit: `{log[0]}`, on the base `{base}`" in report
        assert "{{" not in report
        assert "task_id: cap-slug-length\n" in report
        assert (built.task_dir / "brief.md").read_bytes() == prompt_evals.SAMPLE_BRIEF.read_bytes()
        assert built.state["base_commit"] == base
    finally:
        built.remove()
