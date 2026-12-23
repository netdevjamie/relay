"""Shared steps for tests that watch Relay start a role: a recorder that
stands in for agents.run_role, so nothing is run, and readers of the
commands it recorded.
"""

import agents


def record_commands(monkeypatch, returncode: int = 0) -> list:
    """Replace agents.run_role, the one place a role is started, with a
    recorder. Every call returns `returncode`; nothing is run."""
    ran = []

    def recorder(command, *args, **kwargs):
        ran.append(command)
        return agents.RoleRun(returncode=returncode, timed_out=False, ran_seconds=0)
    monkeypatch.setattr(agents, "run_role", recorder)
    return ran


def agent_name_in(command: list[str]) -> str:
    return command[command.index("--agent") + 1]


def claude_calls(ran: list) -> list:
    return [command for command in ran if isinstance(command, list) and command[0] == "claude"]
