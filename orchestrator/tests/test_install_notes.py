"""The commands DEPLOYMENT.md gives for an install, run on a stand-in home.

The comparison after an install and the smoke are read out of the notes and
run as written, with HOME set to a folder the test makes, against a real
install into it (orchestrator/install.py, the dependency step replaced by
the test interpreter). The notes no longer ask the owner to check other
tabs or to back anything up by hand, and say what the versioned install,
the rollback, the kept versions, the held ledger upgrade and the move from
the old layout do. Nothing under the real home folder is read or written.
"""
import os
import subprocess
import sys
from pathlib import Path

import pytest

import agents
import install
from tests.install_fixtures import Sandbox, fake_dependencies, make_source

REPO = Path(__file__).resolve().parents[2]
INSTALL_NOTES = REPO / "DEPLOYMENT.md"
PROFILE = REPO / ".relay" / "profile.yaml"
README = REPO / "README.md"
KNOWN_LIMITS = REPO / "docs" / "known-limits.md"
ROLLBACK_HEADING = "Rollback"
NEW_CAP_SENTENCE = "nothing you found is rated medium or high"
SHARED_CONFIG = "~/Projects/.relay/config.yaml"


def notes_text() -> str:
    """The notes with their line breaks folded, so a sentence reads whole."""
    return " ".join(INSTALL_NOTES.read_text().split())


def fenced_blocks() -> list[list[str]]:
    """Every fenced block of the notes, as its lines without indentation."""
    blocks, current = [], None
    for line in INSTALL_NOTES.read_text().splitlines():
        if line.strip() == "```":
            if current is None:
                current = []
            else:
                blocks.append(current)
                current = None
        elif current is not None:
            current.append(line.strip())
    return blocks


def the_block(description: str, is_wanted) -> str:
    wanted = [block for block in fenced_blocks() if block and is_wanted(block)]
    assert len(wanted) == 1, f"DEPLOYMENT.md must give {description} once, in a code block"
    return "\n".join(wanted[0])


def comparison_block() -> str:
    return the_block("the comparison after an install",
                     lambda block: block[0].startswith("diff -rq agents ~/Projects/.relay/current/agents"))


def the_line(description: str, start: str) -> str:
    lines = [line.strip() for line in INSTALL_NOTES.read_text().splitlines()
             if line.strip().startswith(start)]
    assert len(lines) == 1, f"DEPLOYMENT.md must give {description} once"
    return lines[0]


def run_in(home: Path, script: str, stop_at_first_error: bool = True, **more_environment):
    """Run shell lines with HOME set to the stand-in, from the repo root."""
    if stop_at_first_error:
        script = "set -eu\n" + script
    environment = {"HOME": str(home), "PATH": os.environ["PATH"], **more_environment}
    return subprocess.run(["bash", "-c", script], cwd=REPO, env=environment,
                          capture_output=True, text=True, timeout=60)


def files_under(home: Path) -> dict[str, bytes]:
    return {str(path.relative_to(home)): path.read_bytes()
            for path in sorted(home.rglob("*"))
            if path.is_file() and not path.is_symlink()}


@pytest.fixture
def box(tmp_path, monkeypatch) -> Sandbox:
    """A stand-in home with this checkout installed into it."""
    monkeypatch.setattr(install, "make_dependencies", fake_dependencies)
    sandbox = Sandbox(tmp_path)
    assert install.install(make_source(tmp_path, "checkout"), sandbox.relay_home, sandbox.home,
                           out=lambda line: None) == 0
    return sandbox


def test_the_notes_no_longer_ask_to_check_other_tabs_or_back_up_by_hand():
    notes = notes_text()
    assert not [block for block in fenced_blocks() if block and block[0].startswith("BK=")], (
        "DEPLOYMENT.md still gives a hand backup before an install")
    assert not [block for block in fenced_blocks() if any(' "$BK"/' in line for line in block)], (
        "DEPLOYMENT.md still gives copy lines to roll back with")
    assert not [block for block in fenced_blocks()
                if any(line.startswith("cp -p ~/Projects/.relay/relay.db") for line in block)], (
        "DEPLOYMENT.md still gives a hand copy of the ledger")
    for gone in ("No Reviewer, Tester or Security is running now",
                 "Install when no Reviewer, Tester or Security is running",
                 "Keep one Claude Code session open that was opened before the install"):
        assert gone not in notes, f"DEPLOYMENT.md still says: {gone}"


def test_the_notes_describe_versions_rollback_retention_the_held_upgrade_and_the_migration():
    notes = notes_text()
    for said in ("relay versions", "relay rollback", "relay rollback <id>", "Three versions",
                 SHARED_CONFIG, install.NEW_SESSION_NOTE, "The upgrade waits while anything runs",
                 "in the last two hours", "-in-place", "Nothing went live",
                 "Another install or rollback is under way", "cannot read the ledger",
                 "never run `./setup.sh` from a checkout older than this change"):
        assert said in notes, f"DEPLOYMENT.md does not say: {said}"
    assert install.VERSIONS_KEPT == 3


def test_the_comparison_after_an_install_names_a_changed_file_in_each_place(box):
    """Nothing is printed for an install that equals the checkout, and a
    changed file is named in each of the three places."""
    comparison = comparison_block()
    same = run_in(box.home, comparison, stop_at_first_error=False)
    assert same.stdout == "" and same.stderr == "", (
        "the comparison in DEPLOYMENT.md prints a line for an install that equals the checkout")
    live = box.version(box.live())
    for changed in (box.agents / "security.md", live / "agents" / "security.md",
                    live / "orchestrator" / "agents.py", live / "claude-agents" / "builder.md"):
        as_installed = changed.read_bytes()
        changed.write_bytes(as_installed + b"\nchanged\n")
        differs = run_in(box.home, comparison, stop_at_first_error=False)
        changed.write_bytes(as_installed)
        as_named = str(changed).replace(str(live), str(box.relay_home / "current"))
        assert as_named in differs.stdout, (
            f"the comparison in DEPLOYMENT.md does not name a changed {changed.relative_to(box.home)}")


def test_the_smoke_for_the_rating_line_tells_the_new_code_from_the_old(box):
    """On the installed code the smoke prints the line the three rating
    phases are given and nothing for the Builder. On code with no rating
    line it fails."""
    smoke = the_line("the smoke that prints the rating line",
                     "cd /tmp && ~/Projects/.relay/current/orchestrator/.venv/bin/python3")
    as_installed = files_under(box.home)
    new_code = run_in(box.home, smoke)
    assert new_code.stdout.splitlines() == [agents.rating_line("security"), "''"], new_code.stderr
    assert files_under(box.home) == as_installed, "the smoke wrote or changed a file under the home folder"
    assert f'"{agents.rating_line("security")}"' in notes_text(), (
        "the line DEPLOYMENT.md says to expect is not the one the code prints")

    (box.version(box.live()) / "orchestrator" / "agents.py").write_text('"""The code before the rating line."""\n')
    old_code = run_in(box.home, smoke)
    assert old_code.returncode != 0 and "has no attribute 'rating_line'" in old_code.stderr


def test_the_smoke_for_the_role_text_tells_the_new_security_file_from_the_old(box):
    count = the_line("the count of the new cap sentence in the installed Security file",
                     f'grep -c "{NEW_CAP_SENTENCE}"')
    assert run_in(box.home, count).stdout.strip() == "1"
    installed_role = box.agents / "security.md"
    installed_role.write_text(installed_role.read_text().replace(NEW_CAP_SENTENCE, "you found nothing to fix"))
    assert run_in(box.home, count).stdout.strip() == "0"


def test_the_profile_rollback_names_relay_rollback_and_what_never_to_restore():
    rollback = [line.split("rollback:", 1)[1] for line in PROFILE.read_text().splitlines()
                if line.strip().startswith("rollback:")]
    assert len(rollback) == 1, "the profile must name one rollback"
    assert f"## {ROLLBACK_HEADING}" in INSTALL_NOTES.read_text().splitlines(), (
        "DEPLOYMENT.md has no section with the rollback")
    assert "relay rollback" in rollback[0], "the profile's rollback does not name relay rollback"
    assert f'"{ROLLBACK_HEADING}" in DEPLOYMENT.md' in rollback[0], (
        "the profile's rollback does not name the section of DEPLOYMENT.md that has the steps")
    assert "Never restore relay.db or tasks/" in rollback[0], (
        "the profile's rollback does not say never to restore the ledger or the tasks")


def test_the_readme_install_lines_match_the_notes():
    readme = " ".join(README.read_text().split())
    for said in ("relay rollback", "relay versions", SHARED_CONFIG):
        assert said in readme, f"README does not say: {said}"
    assert "`orchestrator/config.yaml` in the install" not in readme


def test_known_limits_no_longer_say_to_install_only_when_no_role_runs():
    limits = KNOWN_LIMITS.read_text()
    assert "Install when no Reviewer, Tester or Security is running" not in limits
    assert "is not in the repo (left over from an older version?)" not in limits, (
        "known-limits still describes the warning the old setup.sh printed")
