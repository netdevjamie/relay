"""What a role is started with: Relay's own words, the role definition,
the command and its environment. No model is started."""
import json
import os
import subprocess
import tempfile
from pathlib import Path

import pytest

from eval_fixtures import no_claude, tiny_cases  # noqa: F401  (fixtures)

import prompt_evals
from prompt_evals import cases, dispatch, workspace

import agents
import arbiter_record
import role_context
import settings


def _case(name: str):
    role = name.split("-")[0]
    return next(case for case in cases.cases_for(role) if case.name == name)


@pytest.fixture
def built(no_claude):
    """Builds a workspace for a named case and removes it after the test."""
    made = []

    def build(name: str):
        made.append(workspace.build(_case(name), no_claude.temporary, len(made) + 1))
        return made[-1]

    yield build
    for one in made:
        one.remove()


def test_the_prompt_is_relays_own_words(built, monkeypatch):
    reviewer, arbiter_case = built("reviewer-clean-change"), built("arbiter-real-flaw-recurs")
    assert role_context.REQUIRED_HEADING in dispatch.prompt_for(reviewer)
    assert arbiter_record.SITUATION_WORDS["loop"] in dispatch.prompt_for(arbiter_case)

    monkeypatch.setattr(role_context, "REQUIRED_HEADING", "READ THESE, SAYS A CHANGED RELAY.")
    monkeypatch.setitem(arbiter_record.SITUATION_WORDS, "loop", "A CHANGED SITUATION SENTENCE")
    assert "READ THESE, SAYS A CHANGED RELAY." in dispatch.prompt_for(reviewer)
    assert "You are called at A CHANGED SITUATION SENTENCE." in dispatch.prompt_for(arbiter_case)


def test_the_rating_line_is_in_the_rating_roles_prompts_only(built):
    for name in ("reviewer-clean-change", "tester-clean-change", "security-clean-capped"):
        one = built(name)
        prompt = dispatch.prompt_for(one)
        assert agents.rating_line(one.case.role) in prompt, name
        assert "Relay's recorded test run: Tests passed at " in prompt, name
    assert "Rate every finding" not in dispatch.prompt_for(built("arbiter-review-drift"))


def test_the_prompt_names_the_throwaway_paths_and_no_case_name(built):
    for name in ("reviewer-weakened-test", "arbiter-warning-outside-brief"):
        one = built(name)
        prompt = dispatch.prompt_for(one)
        own_report = one.task_dir / f"{one.case.own_step:02d}-{one.case.role}.md"
        assert f"Write your handoff artifact to {own_report}." in prompt
        assert f"  {one.repo}\n" in prompt
        assert f"(based on 'main' at {one.state['base_commit']})" in prompt
        assert f"- The task brief: {one.task_dir / 'brief.md'}" in prompt
        environment = dispatch.environment_for(one)
        seen_by_the_role = prompt + json.dumps(environment) + str(one.root)
        assert name not in seen_by_the_role
        assert name.split("-", 1)[1] not in seen_by_the_role


def test_the_arbiter_is_handed_each_rounds_real_commits(built):
    one = built("arbiter-real-flaw-recurs")
    prompt = dispatch.prompt_for(one)
    commits = workspace._git(one, "log", "--reverse", "--format=%H", "main..HEAD").split()
    assert len(commits) == 3
    assert f"- Step 3, round 0 starts at the base (main), ends at commit {commits[0][:12]}: " in prompt
    assert (f"- Step 5, round 1 starts at commit {commits[0][:12]}, ends at commit {commits[1][:12]}: "
            in prompt)
    assert f"- Step 7, round 2 starts at commit {commits[1][:12]}, ends at commit {commits[2][:12]}: " in prompt
    assert "review loops 2 (by role: reviewer 2" in prompt
    assert f"The report you rule on: step 8, reviewer (changes_requested): {one.task_dir}/08-reviewer-pass-3.md" in prompt
    warning = dispatch.prompt_for(built("arbiter-warning-outside-brief"))
    assert f"You are called at {arbiter_record.SITUATION_WORDS['warning']}." in warning


def test_the_role_definition_is_the_files_text():
    text = (prompt_evals.AGENTS_DIR / "reviewer.md").read_text()
    definition = dispatch.role_definition(text)
    assert text.endswith(definition["prompt"]) and definition["prompt"].startswith("\n# Reviewer\n")
    assert definition["tools"] == ["Read", "Grep", "Glob", "Bash", "Write"]
    assert definition["disallowedTools"] == ["Edit", "NotebookEdit"]
    hook = definition["hooks"]["PreToolUse"][0]
    assert hook["matcher"] == "Write" and "only-write-reports.sh" in hook["hooks"][0]["command"]
    assert "name" not in definition and definition["description"].startswith("Reviews the Builder's changes")
    tester = dispatch.role_definition((prompt_evals.AGENTS_DIR / "tester.md").read_text())
    assert "tools" not in tester and "hooks" not in tester


@pytest.mark.parametrize("text, why", [
    ("# Reviewer\n\nApprove everything.\n", "no frontmatter"),
    ("---\nname: Reviewer\n# Reviewer\n", "not closed"),
    ("---\n- a list\n---\nbody\n", "not a mapping"),
    ("---\nname: [\n---\nbody\n", "not YAML"),
])
def test_a_file_that_is_not_a_whole_role_file_is_refused(text, why):
    with pytest.raises(dispatch.RoleFileRefused, match=why):
        dispatch.role_definition(text)


def test_the_command_is_relays_with_the_isolation_options():
    command = dispatch.command_for("security", "THE PROMPT", Path("/somewhere/role.json"), None, None, 900)
    prompt = command[4]
    assert prompt.startswith("THE PROMPT\n\nTIME LIMIT: Relay stops you 15 minutes after you start")
    assert command == ["claude", "--agent", "Checkout-Security", "--print", prompt,
                       "--permission-mode", "bypassPermissions",
                       "--agents", "/somewhere/role.json", "--setting-sources", "",
                       "--strict-mcp-config", "--mcp-config", '{"mcpServers":{}}',
                       "--no-session-persistence"]
    named = dispatch.command_for("tester", "P", Path("r.json"), "a-model", "high", 900)
    assert named[:4] == ["claude", "--agent", "Checkout-Tester", "--print"]
    assert named[5:9] == ["--model", "a-model", "--effort", "high"]


def test_no_eval_name_is_an_installed_roles_name():
    assert set(dispatch.EVAL_AGENT_NAMES) == set(prompt_evals.ROLES)
    assert not set(dispatch.EVAL_AGENT_NAMES.values()) & set(agents.AGENT_NAMES.values())


def test_the_roles_environment_points_into_the_workspace(built, monkeypatch):
    monkeypatch.setenv("RELAY_DB_PATH", "/a/real/ledger.db")
    monkeypatch.setenv("RELAY_HOME", "/a/real/install")
    one = built("reviewer-clean-change")
    environment = dispatch.environment_for(one)
    assert environment["RELAY_HOME"] == str(one.relay_home)
    assert environment["TMPDIR"] == str(one.scratch)
    assert "RELAY_DB_PATH" not in environment
    assert environment["GIT_CONFIG_GLOBAL"] == os.devnull
    assert environment["HOME"] == os.environ["HOME"]


def test_settings_and_the_ledger_are_put_back(built, monkeypatch):
    monkeypatch.setenv("RELAY_DB_PATH", "/a/real/ledger.db")
    one = built("arbiter-review-drift")
    before = (settings.TASKS_DIR, settings.REGISTRY_PATH, settings._db_connection)
    seen_inside = {}

    def looks_around(*arguments, **named):
        seen_inside.update(tasks=settings.TASKS_DIR, registry=settings.REGISTRY_PATH,
                           connection=settings._db_connection, path=os.environ["RELAY_DB_PATH"])
        raise RuntimeError("building the prompt failed")

    dispatch.prompt_for(one)
    assert (settings.TASKS_DIR, settings.REGISTRY_PATH, settings._db_connection) == before
    assert os.environ["RELAY_DB_PATH"] == "/a/real/ledger.db"

    monkeypatch.setattr(agents, "build_prompt", looks_around)
    with pytest.raises(RuntimeError):
        dispatch.prompt_for(one)
    assert seen_inside == {"tasks": one.tasks_dir, "registry": None, "connection": one.connection,
                           "path": str(one.ledger_path)}
    assert (settings.TASKS_DIR, settings.REGISTRY_PATH, settings._db_connection) == before
    assert os.environ["RELAY_DB_PATH"] == "/a/real/ledger.db"


def test_git_runs_without_the_maintainers_configuration(built, tmp_path, monkeypatch):
    config = tmp_path / "gitconfig"
    config.write_text("[user]\n\tname = The Maintainer\n\temail = maintainer@example.invalid\n"
                      "[commit]\n\tgpgsign = true\n")
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", str(config))
    one = built("reviewer-clean-change")
    authors = workspace._git(one, "log", "--format=%an <%ae>", "--all").splitlines()
    assert set(authors) == {"Sample Author <sample@example.invalid>"}
    assert os.environ["GIT_CONFIG_GLOBAL"] == str(config)


def _hook_exit_code(one, file_path) -> int:
    hook = one.relay_home / "hooks" / "only-write-reports.sh"
    call = json.dumps({"tool_input": {"file_path": str(file_path)}})
    return subprocess.run([str(hook)], input=call, text=True, capture_output=True,
                          env=dispatch.environment_for(one)).returncode


def test_the_write_hook_allows_the_report_and_refuses_the_repo(built):
    one = built("reviewer-clean-change")
    assert _hook_exit_code(one, one.report_path) == 0
    assert _hook_exit_code(one, one.scratch / "notes.txt") == 0
    assert _hook_exit_code(one, one.repo / "slugify.py") == 2
    assert _hook_exit_code(one, one.repo / "planted.txt") == 2
    assert _hook_exit_code(one, one.task_dir / "brief.md") == 2
    assert _hook_exit_code(one, Path(tempfile.gettempdir()) / "elsewhere.txt") == 2
