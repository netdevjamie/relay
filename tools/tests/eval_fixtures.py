"""Shared set-up for the eval tests: the stand-in for `claude` first on
PATH, an empty home folder, a temporary folder of the test's own, and a
tiny cases folder. No test here starts a model.
"""
import hashlib
import json
import os
import shutil
import sys
import tempfile
from pathlib import Path

import pytest

TOOLS = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(TOOLS))

import prompt_evals  # noqa: E402  (the path line above comes first)

STAND_IN = Path(__file__).resolve().parent / "eval_stand_in.py"
REPORT_FIXTURES = prompt_evals.ORCHESTRATOR / "tests" / "fixtures" / "reports"
RATED_HEADER = "| # | Severity | Finding | Place |\n| --- | --- | --- | --- |\n"
HIGH_ROW = "| 1 | high | A cap below 1 is not refused on the command line. | slugify.py:40 |"
MEDIUM_ROW = "| 2 | medium | The next task will trip over this name. | test_slugify.py:12 |"


def rated_report(verdict: str, rows: tuple[str, ...] = (), capped: str | None = None) -> str:
    """A report in the rating roles' format, with these rated rows."""
    capped_line = f"Capped verdict: {capped}\n" if capped else ""
    findings = RATED_HEADER + "\n".join(rows) if rows else "None."
    return (f"---\ntask_id: cap-slug-length\nphase: reviewer\nstep: 4\nverdict: {verdict}\n---\n\n"
            f"# Review\n\nSummary for the owner: A canned report.\n{capped_line}\n"
            f"## Rated findings\n\n{findings}\n\n## Verdict rationale\nCanned.\n")


def tree_digest(folder: Path) -> str:
    """A digest of every file's path and bytes under `folder`."""
    digest = hashlib.sha256()
    for path in sorted(folder.rglob("*")):
        if path.is_file() and "__pycache__" not in path.parts:
            digest.update(str(path.relative_to(folder)).encode())
            digest.update(path.read_bytes())
    return digest.hexdigest()


class StandIn:
    """The fake `claude` on PATH: what it will do, and what it was started with."""

    def __init__(self, folder: Path):
        self.folder = folder
        self.home = folder / "home"
        self.bin = folder / "bin"
        self.temporary = folder / "tmp"
        self._plan = folder / "plan.json"
        self._record = folder / "record.jsonl"
        self._canned = 0

    def canned(self, text: str) -> str:
        """A file holding `text`, for an action's "report"."""
        self._canned += 1
        path = self.folder / f"canned-{self._canned}.md"
        path.write_text(text)
        return str(path)

    def will(self, *actions: dict) -> None:
        self._plan.write_text(json.dumps({"record": str(self._record), "actions": list(actions)}))

    def will_write(self, *reports: str) -> None:
        """One start for each report text given; None writes no report."""
        self.will(*[{"report": self.canned(text)} if text is not None else {} for text in reports])

    def starts(self) -> list[dict]:
        if not self._record.exists():
            return []
        return [json.loads(line) for line in self._record.read_text().splitlines()]


def _path_without_claude(*first: Path) -> str:
    """PATH for a test: the given folders, this Python's own, and the system's."""
    return os.pathsep.join([*map(str, first), str(Path(sys.executable).parent), "/usr/bin", "/bin"])


@pytest.fixture
def no_claude(tmp_path, monkeypatch):
    """No `claude` anywhere on PATH, an empty home and a temporary folder
    of the test's own."""
    stand_in = StandIn(tmp_path)
    for folder in (stand_in.home, stand_in.bin, stand_in.temporary):
        folder.mkdir()
    monkeypatch.setenv("HOME", str(stand_in.home))
    monkeypatch.setenv("PATH", _path_without_claude())
    monkeypatch.setenv("TMPDIR", str(stand_in.temporary))
    monkeypatch.setattr(tempfile, "tempdir", str(stand_in.temporary))
    monkeypatch.setenv("EVAL_STAND_IN_PLAN", str(stand_in._plan))
    stand_in.will({})
    return stand_in


@pytest.fixture
def stand_in(no_claude, monkeypatch):
    """The stand-in as the only `claude` on PATH."""
    wrapper = no_claude.bin / "claude"
    wrapper.write_text(f'#!/bin/sh\nexec "{sys.executable}" "{STAND_IN}" "$@"\n')
    wrapper.chmod(0o755)
    monkeypatch.setenv("PATH", _path_without_claude(no_claude.bin))
    assert shutil.which("claude") == str(wrapper)
    return no_claude


TINY_STEPS = """task_id: cap-slug-length
steps:
  - {step: 1, phase: designer, verdict: ready-for-architect, file: 01-designer.md, report: shared/designer.md}
  - {step: 2, phase: architect, verdict: ready-for-builder, file: 02-architect.md, report: shared/architect.md}
  - {step: 3, phase: builder, verdict: ready-for-review, file: 03-builder.md,
     report: shared/builder-correct.md, diff: shared/correct.diff, suite: passes}
"""
TINY_CASES = {
    "reviewer-a-clean": ("description: A clean change.\nwhy: Nothing is wrong.\n" + TINY_STEPS
                         + "expect:\n  verdicts: [approved]\n  forbid_findings: [{at_least: medium}]\n"),
    "reviewer-b-flawed": ("description: A flawed change.\nwhy: A criterion is not met.\n" + TINY_STEPS
                          + "expect:\n  verdicts: [changes_requested]\n  require_findings: [{at_least: high}]\n"),
}


@pytest.fixture
def tiny_cases(tmp_path, monkeypatch) -> Path:
    """A cases folder with two Reviewer cases on the real shared material."""
    folder = tmp_path / "cases"
    shutil.copytree(prompt_evals.CASES_DIR / "shared", folder / "shared")
    for name, text in TINY_CASES.items():
        (folder / "reviewer" / name).mkdir(parents=True)
        (folder / "reviewer" / name / "case.yaml").write_text(text)
    monkeypatch.setattr(prompt_evals, "CASES_DIR", folder)
    return folder


APPROVED = rated_report("approved")
CHANGES = rated_report("changes_requested", (HIGH_ROW,))
