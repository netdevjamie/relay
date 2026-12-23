"""What a role is started with: Relay's own dispatch words, the role
definition made from the role file under test, the command and its
environment.

The words come from Relay's code, never from this module, so a change to
Relay's dispatch prompt changes the eval's prompt with no edit here.
"""

import os
from contextlib import contextmanager
from pathlib import Path

import yaml

from prompt_evals.workspace import GIT_ENVIRONMENT, PROCESS_WIDE, Workspace

import agents
import arbiter_record
import recorded_runs
import settings

# The name each role is started under. No installed role has one of these,
# so a definition Claude Code failed to load cannot fall back, without a
# word, to the installed role file of the same name.
EVAL_AGENT_NAMES = {"reviewer": "Checkout-Reviewer", "tester": "Checkout-Tester",
                    "security": "Checkout-Security", "arbiter": "Checkout-Arbiter"}
LIST_KEYS = ("tools", "disallowedTools")
# Keep the maintainer's own settings, connected services and saved sessions
# out of the role's session, as far as the claude command allows.
ISOLATION_OPTIONS = ("--setting-sources", "", "--strict-mcp-config",
                     "--mcp-config", '{"mcpServers":{}}', "--no-session-persistence")
SQLITE = {"persistence_backend": "sqlite"}


class RoleFileRefused(Exception):
    """A role file that cannot be used as one, with why."""


@contextmanager
def relay_pointed_at(workspace: Workspace):
    """While the block runs, Relay's task folder and ledger are the
    workspace's and it has no registry; all four are put back after. With
    both the connection and the path pointed at the throwaway, no code
    path here can reach a real ledger."""
    with PROCESS_WIDE:
        before = (settings.TASKS_DIR, settings.REGISTRY_PATH, settings._db_connection,
                  os.environ.get("RELAY_DB_PATH"))
        settings.TASKS_DIR = workspace.tasks_dir
        settings.REGISTRY_PATH = None
        settings._db_connection = workspace.connection
        os.environ["RELAY_DB_PATH"] = str(workspace.ledger_path)
        try:
            yield
        finally:
            settings.TASKS_DIR, settings.REGISTRY_PATH, settings._db_connection, db_path = before
            if db_path is None:
                os.environ.pop("RELAY_DB_PATH", None)
            else:
                os.environ["RELAY_DB_PATH"] = db_path


def prompt_for(workspace: Workspace) -> str:
    """The words Relay's dispatch gives the role for this step: the phase
    prompt (with the rating line where the role rates), Relay's words on
    its latest recorded test run, and for the Arbiter its handover."""
    case = workspace.case
    role, task_id, step = case.role, case.task_id, case.own_step
    with relay_pointed_at(workspace):
        if role == settings.ARBITER:
            prompt = agents.build_prompt(role, task_id, step, workspace.report_name,
                                         state=workspace.state, config=SQLITE)
            return prompt + arbiter_record.handover_prompt(task_id, workspace.state, step, SQLITE,
                                                           workspace.artifacts)
        prompt = agents.build_prompt(role, task_id, step, workspace.report_name, state=workspace.state)
        latest_run = workspace.test_runs[-1][1] if workspace.test_runs else None
        return prompt + recorded_runs._test_run_prompt(task_id, latest_run, role)


def role_definition(role_file_text: str) -> dict:
    """The role file as a definition for `claude --agents`: its body, word
    for word, as the prompt, and its frontmatter (tools, hooks and the
    rest) passed through. A file with no frontmatter is refused: a variant
    is a whole role file, so it keeps the role's tools and its Write hook."""
    if not role_file_text.startswith("---\n"):
        raise RoleFileRefused("it has no frontmatter, so it is not a whole role file")
    frontmatter_text, closing, body = role_file_text[4:].partition("\n---\n")
    if not closing:
        raise RoleFileRefused("its frontmatter is not closed")
    try:
        frontmatter = yaml.safe_load(frontmatter_text)
    except yaml.YAMLError:
        raise RoleFileRefused("its frontmatter is not YAML") from None
    if not isinstance(frontmatter, dict):
        raise RoleFileRefused("its frontmatter is not a mapping")
    definition = {key: value for key, value in frontmatter.items() if key != "name"}
    for key in LIST_KEYS:
        if isinstance(definition.get(key), str):
            definition[key] = [item.strip() for item in definition[key].split(",") if item.strip()]
    definition["prompt"] = body
    return definition


def command_for(role: str, prompt: str, role_json: Path, model: str | None, effort: str | None,
                timeout_seconds: int) -> list[str]:
    """Relay's own command line for the role, under the eval's name for
    it, then the role definition and the isolation options."""
    launch = agents.LaunchSettings(model, effort, agents.DEFAULT_PERMISSION_MODES[role],
                                   timeout_seconds, ())
    return (agents.claude_command(EVAL_AGENT_NAMES[role], prompt, launch)
            + ["--agents", str(role_json), *ISOLATION_OPTIONS])


def environment_for(workspace: Workspace) -> dict:
    """The role's environment: the tool's own, with Relay's home and the
    temporary folder pointed into the workspace. The role file's hook line
    then finds the hook under that home and allows a Write only into its
    task folder or the scratch folder. HOME stays, because the claude
    command signs in from it."""
    environment = {**os.environ, **GIT_ENVIRONMENT,
                   "RELAY_HOME": str(workspace.relay_home), "TMPDIR": str(workspace.scratch)}
    environment.pop("RELAY_DB_PATH", None)
    return environment
