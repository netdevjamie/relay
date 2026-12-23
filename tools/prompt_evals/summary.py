"""The printed lines. Pure: values in, lines out."""

from collections import Counter

from prompt_evals.cases import Case
from prompt_evals.checks import RunResult

GAP = "    "
NO_VERDICT = "none"


def header_lines(role: str, prompt_file: str, model: str | None, effort: str | None,
                 runs_per_case: int, case_count: int) -> list[str]:
    return [GAP.join([f"Role: {role}", f"Prompt: {prompt_file}", f"Model: {model or 'default'}",
                      f"Effort: {effort or 'default'}"]),
            GAP.join([f"Runs per case: {runs_per_case}", f"Model runs: {case_count * runs_per_case}"]),
            ""]


def expected_words(case: Case) -> str:
    return " or ".join(case.expect.verdicts)


def verdict_counts(results: list[RunResult]) -> str:
    """`approved x2, changes_requested x1`: most frequent first, then by
    name, with runs that gave no verdict last."""
    counts = Counter(result.verdict or NO_VERDICT for result in results)
    ordered = sorted(counts, key=lambda verdict: (verdict == NO_VERDICT, -counts[verdict], verdict))
    return ", ".join(f"{verdict} x{counts[verdict]}" for verdict in ordered)


def case_passed(results: list[RunResult]) -> bool:
    """A case passes only when every one of its runs passed."""
    return bool(results) and all(result.passed for result in results)


def case_lines(case: Case, results: list[RunResult], name_width: int) -> list[str]:
    """The case's line, then one line for each failed run."""
    passed = sum(result.passed for result in results)
    line = GAP.join([case.name.ljust(name_width), f"expected {expected_words(case)}",
                     f"got {verdict_counts(results)}",
                     f"{passed} of {len(results)}  {'PASS' if case_passed(results) else 'FAIL'}"])
    return [line] + [f"  run {result.number}: {result.reason}" for result in results if not result.passed]


def result_lines(cases_passed: int, cases_run: int, cases_selected: int, reports_dir) -> list[str]:
    """The last lines. The whole run passes only when every selected case
    ran to its end and passed."""
    overall = "PASS" if cases_passed == cases_run == cases_selected else "FAIL"
    return ["", f"Result: {cases_passed} of {cases_run} cases passed. {overall}", f"Reports: {reports_dir}"]


def interrupted_line(runs_made: int, runs_planned: int) -> str:
    return f"Interrupted: {runs_made} of {runs_planned} model runs made."


def list_lines(selected: list[Case], runs_per_case: int) -> list[str]:
    width = max(len(case.name) for case in selected)
    lines = [GAP.join([case.name.ljust(width), f"expected {expected_words(case)}", case.description])
             for case in selected]
    total = len(selected) * runs_per_case
    return lines + ["", f"A full run makes {total} model runs "
                        f"({len(selected)} cases x {runs_per_case} runs)."]
