"""Tests for autocompact_pct launch configuration and CLAUDE_AUTOCOMPACT_PCT_OVERRIDE."""
import sys
import pytest

import agents


def test_autocompact_defaults_to_none_and_inherits_env():
    launch = agents.launch_settings("builder", {})
    assert launch.autocompact_pct is None
    assert launch.warnings == ()
    assert agents.role_env(launch) is None


def test_global_and_per_role_autocompact_override():
    cfg = {
        "autocompact_pct": 60,
        "roles": {"reviewer": {"autocompact_pct": 45}},
    }
    builder = agents.launch_settings("builder", cfg)
    reviewer = agents.launch_settings("reviewer", cfg)
    assert builder.autocompact_pct == 60
    assert reviewer.autocompact_pct == 45
    assert agents.role_env(builder, base_env={"PATH": "/usr/bin"})["CLAUDE_AUTOCOMPACT_PCT_OVERRIDE"] == "60"
    assert agents.role_env(reviewer, base_env={"PATH": "/usr/bin"})["CLAUDE_AUTOCOMPACT_PCT_OVERRIDE"] == "45"


@pytest.mark.parametrize("bad", [0, -10, 101, True, "60", 60.5])
def test_invalid_autocompact_warns_and_falls_back(bad):
    launch = agents.launch_settings("builder", {"autocompact_pct": bad})
    assert launch.autocompact_pct is None
    assert any("autocompact_pct" in w for w in launch.warnings)


def test_invalid_role_autocompact_falls_back_to_global():
    cfg = {"autocompact_pct": 60, "roles": {"builder": {"autocompact_pct": 200}}}
    launch = agents.launch_settings("builder", cfg)
    assert launch.autocompact_pct == 60
    assert any("roles.builder.autocompact_pct" in w for w in launch.warnings)


def test_launch_line_mentions_compact_only_when_set():
    plain = agents.launch_settings("builder", {})
    compact = agents.launch_settings("builder", {"autocompact_pct": 60})
    assert "compact at" not in agents._launch_line("builder", plain)
    assert "compact at 60%" in agents._launch_line("builder", compact)


def test_run_role_passes_autocompact_env_to_subprocess():
    launch = agents.launch_settings("builder", {"autocompact_pct": 60})
    env = agents.role_env(launch)
    code = "import os, sys; sys.exit(0 if os.environ.get('CLAUDE_AUTOCOMPACT_PCT_OVERRIDE') == '60' else 3)"
    result = agents.run_role([sys.executable, "-c", code], None, 10, env=env)
    assert result.returncode == 0 and not result.timed_out


def test_run_roles_together_passes_distinct_envs():
    l1 = agents.launch_settings("reviewer", {"roles": {"reviewer": {"autocompact_pct": 55}}})
    l2 = agents.launch_settings("security", {"roles": {"security": {"autocompact_pct": 70}}})
    c1 = [sys.executable, "-c", "import os, sys; sys.exit(0 if os.environ.get('CLAUDE_AUTOCOMPACT_PCT_OVERRIDE') == '55' else 3)"]
    c2 = [sys.executable, "-c", "import os, sys; sys.exit(0 if os.environ.get('CLAUDE_AUTOCOMPACT_PCT_OVERRIDE') == '70' else 3)"]
    r1, r2 = agents.run_roles_together([
        agents.RoleLaunch(c1, None, 10, agents.role_env(l1)),
        agents.RoleLaunch(c2, None, 10, agents.role_env(l2)),
    ])
    assert r1.returncode == 0 and r2.returncode == 0
