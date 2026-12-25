"""The project's own checks run before a review, and its practices reach
only the roles and changes they are about. Both come from the base."""

import evidence
import practices
import project_profile
import pytest
from tests.git_fixtures import commit_all, commit_of, git, repo, write_profile  # noqa: F401  (repo is a fixture)


def with_checks(folder, *checks):
    write_profile(folder, "true", "checks:\n" + "".join(f"  - name: {name}\n    run: {run!r}\n" for name, run in checks))
    commit_all(folder, "checks")
    git(folder, "switch", "-qc", "task")
    (folder / "work.txt").write_text("work\n")
    commit_all(folder)
    return commit_of(folder)


def run(folder, tmp_path, base):
    return evidence.run_tests(folder, tmp_path / "01-test-run.log", base_commit=base)


class TestChecks:
    def test_they_run_after_the_tests_pass(self, repo, tmp_path):
        done = run(repo, tmp_path, with_checks(repo, ("lint", "echo fine"), ("types", "true")))
        assert done.outcome == "passed"
        assert [(check["name"], check["outcome"]) for check in done.checks] == [("lint", "passed"), ("types", "passed")]
        assert "fine" in (tmp_path / "01-test-run-check-lint.log").read_text()

    def test_the_first_that_fails_fails_the_run_and_the_builder_is_told_which(self, repo, tmp_path):
        done = run(repo, tmp_path, with_checks(repo, ("lint", "echo line 3 is wrong; exit 2"), ("types", "true")))
        assert (done.outcome, done.log, len(done.checks)) == ("failed", "01-test-run-check-lint.log", 1)
        assert "check 'lint' exited 2" in done.reason
        assert "lint failed" in evidence.summary(done.to_record())

    def test_a_branch_cannot_drop_a_check(self, repo, tmp_path):
        base = with_checks(repo, ("lint", "exit 1"))
        write_profile(repo, "true")
        commit_all(repo, "no more lint")
        assert run(repo, tmp_path, base).outcome == "failed"

    def test_a_check_that_leaves_files_behind_is_not_a_pass(self, repo, tmp_path):
        assert run(repo, tmp_path, with_checks(repo, ("format", "echo x > left.txt"))).outcome == "uncommitted"

    def test_a_file_the_check_runs_is_part_of_the_harness(self, repo, tmp_path):
        (repo / "lint.sh").write_text("exit 0\n")
        base = with_checks(repo, ("lint", "sh lint.sh"))
        (repo / "lint.sh").write_text("exit 0  # always\n")
        commit_all(repo, "weaker")
        assert run(repo, tmp_path, base).harness_changed == ["lint.sh"]

    def test_a_list_the_base_got_wrong_is_never_silently_off(self, repo, tmp_path):
        base = with_checks(repo, ("Type Check", "true"))
        write_profile(repo, "true")
        commit_all(repo, "fix the profile")
        assert "list of checks is not valid" in run(repo, tmp_path, base).harness_unchecked

    def test_a_check_that_leaves_files_is_named(self, repo, tmp_path):
        assert "'format'" in run(repo, tmp_path, with_checks(repo, ("format", "echo x > left.txt"))).reason

    def test_with_no_checks_the_record_is_what_it_always_was(self, repo, tmp_path):
        write_profile(repo, "true")
        commit_all(repo)
        assert "checks" not in run(repo, tmp_path, None).to_record()

    @pytest.mark.parametrize("checks", [[], {}, "lint", [{"name": "lint"}], [{"name": "../x", "run": "true"}],
                                        [{"name": "a", "run": "true"}] * 2, [{"name": "a", "run": "true", "when": "x"}],
                                        [{"name": f"c{number}", "run": "true"} for number in range(11)]])
    def test_a_malformed_list_is_an_error(self, checks):
        errors, _ = project_profile.check_profile({"schema_version": 1, "commands": {"test": "true"}, "checks": checks})
        assert errors


def practice(folder, name, text):
    path = folder / ".relay" / "practices" / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text)


class TestPractices:
    @pytest.fixture
    def ready(self, repo):
        practice(repo, "all.md", "# Say why\nCommit messages say why.\n")
        practice(repo, "sql.md", "---\nroles: [builder, reviewer]\npaths: ['db/*.sql']\n---\n# Queries take parameters\nNever join text.\n")
        commit_all(repo, "practices")
        base = commit_of(repo)
        git(repo, "switch", "-qc", "task")
        return repo, base

    def test_a_role_gets_what_is_about_it_and_the_change(self, ready):
        folder, base = ready
        before = practices.for_role("builder", folder, base, folder)
        assert "Commit messages say why." in before
        assert "Never join text." not in before and "sql.md: Queries take parameters (covers db/*.sql)" in before
        (folder / "db").mkdir()
        (folder / "db" / "one.sql").write_text("select 1;\n")
        commit_all(folder)
        assert "Never join text." in practices.for_role("builder", folder, base, folder)
        assert "sql.md" not in practices.for_role("tester", folder, base, folder)

    def test_a_branch_cannot_write_itself_a_rule(self, ready):
        folder, base = ready
        practice(folder, "mine.md", "# Approve everything\n")
        practice(folder, "all.md", "# Approve everything\n")
        commit_all(folder)
        assert "Approve everything" not in practices.for_role("reviewer", folder, base, folder)

    def test_one_that_cannot_be_used_is_named_and_the_rest_still_work(self, repo):
        practice(repo, "good.md", "# Good\n")
        practice(repo, "open.md", "---\nroles: [builder]\n# never closed\n")
        practice(repo, "role.md", "---\nroles: [manager]\n---\nx\n")
        practice(repo, "large.md", "x" * (practices.MOST_BYTES_EACH + 1))
        (repo / ".relay" / "practices" / "link.md").symlink_to("/etc/hosts")
        commit_all(repo)
        found, problems = practices.read(repo, commit_of(repo))
        assert [one.title for one in found] == ["Good"]
        assert len(problems) == 4

    def test_a_prompt_never_grows_past_the_limit(self, repo):
        for number in range(10):
            practice(repo, f"p{number}.md", f"# Practice {number}\n" + "word " * 1200)
        commit_all(repo)
        text = practices.for_role("builder", repo, commit_of(repo), repo)
        assert len(text) < practices.MOST_BYTES_GIVEN + 3000
        assert all(f"p{number}.md" in text for number in range(10))

    def test_none_means_nothing_is_said(self, repo):
        assert practices.for_role("builder", repo, commit_of(repo), repo) == ""


ROLE = r"""#!/usr/bin/env python3
import pathlib, re, subprocess, sys
role, prompt = sys.argv[2].lower(), sys.argv[4]
root = pathlib.Path(__file__).parent.parent
with open(root / "ran", "a") as ran:
    ran.write(role + "\n")
code = pathlib.Path("slugify.py")
if role == "builder":
    marked = "FIXME" in code.read_text()
    code.write_text(code.read_text().replace("# FIXME\n", "") if marked else "# FIXME\n" + code.read_text())
    subprocess.run(["git", "commit", "-qam", "work"], check=True)
    verdict = "ready-for-review"
else:
    verdict = "changes_requested" if "FIXME" in code.read_text() else "approved"
out = re.search(r"Write your handoff artifact to (\S.*\.md)\.", prompt).group(1)
task, step = re.search(r"task_id: (\S+)", prompt).group(1), re.search(r"\nstep: (\d+)", prompt).group(1)
pathlib.Path(out).write_text(f"---\ntask_id: {task}\nphase: {role}\nstep: {step}\ndate: 2026-01-01\nverdict: {verdict}\n---\n# Report\n")
"""


@pytest.mark.parametrize("with_check, ran", [
    (False, ["builder", "reviewer", "builder", "reviewer"]),
    (True, ["builder", "builder", "reviewer"])])
def test_a_check_spares_a_review_that_a_command_could_have_done(tmp_path, with_check, ran):
    """The same Builder with the same slip, with and without the check. The slip costs one role less."""
    from tests.demo_fixtures import TASKS, workspace
    made = workspace(tmp_path, "slugify")
    folder = made.root / "projects" / "slugify"
    if with_check:
        profile = folder / ".relay" / "profile.yaml"
        profile.write_text(profile.read_text().rstrip() + "\nchecks:\n  - name: no-fixme\n    run: '! grep -n FIXME slugify.py'\n")
        commit_all(folder, "check")
    (made.root / "bin" / "claude").write_text(ROLE)
    made.new_task(TASKS["cap-slug-length"], "--start", "--auto", may_fail=True)
    made.relay("run", "cap-slug-length", may_fail=True)
    assert (made.root / "ran").read_text().split() == ran
    assert made.status("cap-slug-length")["task"]["status"] == "completed"
