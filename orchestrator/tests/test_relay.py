"""Tests for orchestrator/relay.py — routing, state, frontmatter, naming, registry."""

import tempfile
from pathlib import Path

import pytest
import sys

# Add orchestrator to path so we can import relay
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import settings
from settings import (
    VALID_PHASES,
    VALID_VERDICTS,
    DEFAULT_CONFIG,
    load_yaml,
    dump_yaml,
    _resolve_repo_path,
    _CLI_CMD,
    RELAY_HOME,
)
from run_state import (
    parse_frontmatter,
    init_run_state,
    record_phase,
    save_run_state,
    load_run_state,
    check_state_consistency,
)
from routing import ROUTING, determine_next
from agents import artifact_name
import commands
from commands import cmd_register
from tests.cli_edge import run_relay
from tests.walk_fixtures import config as send_back_config  # noqa: F401  (a fixture)
from tests.hostile_yaml import (  # noqa: F401  (nothing_composed is a fixture)
    BAD_VALUE_NAMES, BAD_VALUES, SECURITYS_MERGE_KEYS, nothing_composed,
)


# ---------------------------------------------------------------------------
# determine_next — the routing brain
# ---------------------------------------------------------------------------

class TestDetermineNext:
    """Every phase/verdict combo in ROUTING must produce the correct result."""

    @pytest.fixture
    def config(self):
        return dict(DEFAULT_CONFIG)

    # The id of each row is the name of the test that held it before the
    # routes were gathered into one table.
    @pytest.mark.parametrize("phase, verdict, next_phase, asks_the_owner", [
        pytest.param("architect", "needs-human-input", None, True, id="architect_needs_human_input"),
        pytest.param("architect", "needs-designer", "designer", False, id="architect_needs_designer"),
        pytest.param("builder", "ready-for-review", "reviewer", False, id="builder_ready_for_review"),
        pytest.param("builder", "blocked", None, True, id="builder_blocked"),
        pytest.param("builder", "needs-architect", "architect", False, id="builder_needs_architect"),
        pytest.param("reviewer", "approved", "tester", False, id="reviewer_approved"),
        pytest.param("reviewer", "approved_with_warnings", "tester", True,
                     id="reviewer_approved_with_warnings"),
        pytest.param("reviewer", "changes_requested", "builder", False, id="reviewer_changes_requested"),
        pytest.param("reviewer", "blocked", None, True, id="reviewer_blocked"),
        # The Tester runs before Security.
        pytest.param("tester", "pass", "security", False, id="tester_pass"),
        pytest.param("tester", "fail", "builder", False, id="tester_fail"),
        pytest.param("tester", "pass_with_concerns", "security", True, id="tester_pass_with_concerns"),
        pytest.param("security", "secure", "ops", False, id="security_secure"),
        pytest.param("security", "findings", "ops", True, id="security_findings"),
        pytest.param("security", "critical-findings", "builder", False, id="security_critical_findings"),
        # Ops prepare: nothing ships without the owner.
        pytest.param("ops", "deploy-ready", None, True, id="ops_deploy_ready_waits_for_owner"),
        pytest.param("ops", "not-ready", None, True, id="ops_not_ready"),
        pytest.param("ops", "needs-manual-steps", None, True, id="ops_needs_manual_steps"),
        # Ops execute.
        pytest.param("ops", "deployed", None, False, id="ops_deployed_completes"),
        # The Designer is the first phase, and its brief waits for the owner by default.
        pytest.param("designer", "ready-for-architect", "architect", True,
                     id="designer_ready_for_architect_gates_by_default"),
    ])
    def test_each_route(self, config, phase, verdict, next_phase, asks_the_owner):
        routed_to, human, _ = determine_next(phase, verdict, config)
        assert routed_to == next_phase
        assert human is asks_the_owner

    # -- the Architect's plan: the gate follows the config --

    def test_architect_ready_for_builder(self, config):
        phase, human, _ = determine_next("architect", "ready-for-builder", config)
        assert phase == "builder"

    def test_architect_ready_for_builder_gate(self, config):
        config["human_gates"]["after_architect"] = True
        _, human, _ = determine_next("architect", "ready-for-builder", config)
        assert human is True

    def test_architect_ready_for_builder_no_gate(self, config):
        config["human_gates"]["after_architect"] = False
        _, human, _ = determine_next("architect", "ready-for-builder", config)
        assert human is False

    # -- pentest is legacy: no routes, never routed into --

    @pytest.mark.parametrize("verdict", ["secure", "findings", "vulnerable"])
    def test_a_legacy_pentest_verdict_has_no_route_so_the_owner_decides(self, config, verdict):
        assert determine_next("pentest", verdict, config) == (
            None, True, f"Unknown verdict '{verdict}' from pentest. Human must decide.")

    def test_nothing_routes_into_pentest(self):
        from routing import ROUTING
        destinations = {next_phase for routes in ROUTING.values()
                        for next_phase, _ in routes.values()}
        assert "pentest" not in destinations

    # -- ops execute problems --

    @pytest.mark.parametrize("verdict", ["not-executed", "rolled-back", "deploy-failed"])
    def test_ops_execute_problems_go_to_owner(self, config, verdict):
        phase, human, _ = determine_next("ops", verdict, config)
        assert phase is None
        assert human is True

    # -- the Designer's brief --

    def test_designer_gate_can_be_turned_off(self, config):
        config["human_gates"] = {**config["human_gates"], "after_designer": False}
        phase, human, _ = determine_next("designer", "ready-for-architect", config)
        assert phase == "architect"
        assert human is False

    @pytest.mark.parametrize("verdict", ["needs-human-input", "recommend-no-build"])
    def test_designer_owner_decisions(self, config, verdict):
        phase, human, _ = determine_next("designer", verdict, config)
        assert phase is None
        assert human is True

    def test_unknown_verdict(self, config):
        phase, human, reason = determine_next("builder", "yolo", config)
        assert phase is None
        assert human is True
        assert "Unknown verdict" in reason

    def test_unknown_phase(self, config):
        phase, human, reason = determine_next("nonexistent", "pass", config)
        assert phase is None
        assert human is True


class TestRoutingTableCompleteness:
    """Verify ROUTING covers every phase and every verdict is listed."""

    # The Arbiter routes on its ruling (routing._arbiter_ruling), never on the
    # table, so like a legacy phase it has no row.
    NO_ROUTES = settings.LEGACY_PHASES + [settings.ARBITER]

    def test_all_phases_have_routes_and_legacy_phases_none(self):
        for phase in VALID_PHASES:
            if phase in self.NO_ROUTES:
                assert phase not in ROUTING, f"Phase {phase} must not be in ROUTING"
            else:
                assert phase in ROUTING, f"Phase {phase} missing from ROUTING"

    def test_all_verdicts_have_routes(self):
        for phase, verdicts in VALID_VERDICTS.items():
            if phase in self.NO_ROUTES:
                continue
            for verdict in verdicts:
                assert verdict in ROUTING[phase], (
                    f"Verdict '{verdict}' for phase '{phase}' missing from ROUTING"
                )


# ---------------------------------------------------------------------------
# parse_frontmatter
# ---------------------------------------------------------------------------

def report_file(folder: Path, content: str) -> Path:
    path = folder / "report.md"
    path.write_text(content)
    return path


class TestParseFrontmatter:
    @pytest.mark.parametrize("content, frontmatter", [
        pytest.param("---\ntask_id: test\nphase: builder\nverdict: ready-for-review\n---\n\n# Body\n",
                     {"task_id": "test", "phase": "builder", "verdict": "ready-for-review"},
                     id="valid_frontmatter"),
        pytest.param("# Just a markdown file\nNo frontmatter here.\n", {}, id="missing_frontmatter"),
        pytest.param("", {}, id="empty_file"),
        pytest.param("---\ntask_id: test\nphase: builder\n", {}, id="no_closing_delimiter"),
        pytest.param("---\ntask_id: test\nverdict: pass\n---\n\nLots of body content here.\n\n"
                     "## Section\nMore stuff.\n",
                     {"task_id": "test", "verdict": "pass"},
                     id="frontmatter_with_extra_content"),
    ])
    def test_a_plain_file_gives_its_frontmatter_or_nothing(self, tmp_path, content, frontmatter):
        assert parse_frontmatter(report_file(tmp_path, content)) == frontmatter

    def test_nonexistent_file(self):
        fm = parse_frontmatter(Path("/nonexistent/file.md"))
        assert fm == {}

    @pytest.mark.parametrize("hostile", [SECURITYS_MERGE_KEYS, *BAD_VALUES, "phase: [unclosed\n"],
                             ids=["Security's merge keys", *BAD_VALUE_NAMES, "not YAML"])
    def test_a_frontmatter_that_cannot_be_read_is_none(self, nothing_composed, tmp_path, hostile):
        """YAML's whole loader built the merge keys and raised its own
        errors on the rest, out of every caller."""
        p = report_file(tmp_path, f"---\ntask_id: test\nverdict: pass\n{hostile}---\n\n# Body\n")
        assert parse_frontmatter(p) == {}

    def test_a_frontmatter_that_is_not_a_mapping_is_none(self, tmp_path):
        """YAML's whole loader gave the list as it was, and every caller
        asks a frontmatter for a key."""
        p = report_file(tmp_path, "---\n- task_id\n- verdict\n---\n\n# Body\n")
        assert parse_frontmatter(p) == {}


# ---------------------------------------------------------------------------
# State round-trip: init → record → save → load
# ---------------------------------------------------------------------------

class TestStateRoundTrip:
    def test_init_state_has_required_fields(self):
        state = init_run_state("test-task")
        assert state["task_id"] == "test-task"
        assert state["status"] == "in_progress"
        assert state["current_phase"] == "designer"
        assert state["deploy_intent"] is False
        assert isinstance(state["history"], list)
        assert state["next_step"] == 1
        assert state["schema_version"] == 1
        assert "repo" in state
        assert state["repo"] is None

    def test_save_and_load_round_trip(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            # Monkey-patch HANDOFFS_DIR temporarily
            orig = settings.TASKS_DIR
            settings.TASKS_DIR = Path(tmpdir)
            try:
                state = init_run_state("round-trip-test")
                record_phase(state, "architect", 1, verdict="ready-for-builder")
                assert len(state["history"]) == 1
                assert state["history"][0]["phase"] == "architect"
                assert state["history"][0]["verdict"] == "ready-for-builder"
                assert state["history"][0]["step"] == 1
                save_run_state("round-trip-test", state)
                loaded = load_run_state("round-trip-test")
                assert loaded["task_id"] == "round-trip-test"
                assert loaded["status"] == "in_progress"
                assert len(loaded["history"]) == 1
                assert loaded["history"][0]["verdict"] == "ready-for-builder"
            finally:
                settings.TASKS_DIR = orig

    def test_load_nonexistent_returns_none(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            orig = settings.TASKS_DIR
            settings.TASKS_DIR = Path(tmpdir)
            try:
                assert load_run_state("does-not-exist") is None
            finally:
                settings.TASKS_DIR = orig


# ---------------------------------------------------------------------------
# artifact_name — base and retry variants
# ---------------------------------------------------------------------------

class TestArtifactName:
    def test_base_names(self):
        state = {"retries": {"builder": 0, "reviewer": 0}}
        assert artifact_name("architect", 1, state) == "01-architect.md"
        assert artifact_name("builder", 2, state) == "02-builder.md"
        assert artifact_name("reviewer", 3, state) == "03-reviewer.md"
        assert artifact_name("security", 4, state) == "04-security.md"
        assert artifact_name("tester", 5, state) == "05-tester.md"
        assert artifact_name("ops", 6, state) == "06-ops.md"

    def test_a_builder_fix_is_numbered_by_the_builder_steps_before_it(self):
        """Not by the count of automatic rounds: a send-back sets that to zero."""
        state = {"retries": {"builder": 0, "reviewer": 0},
                 "history": [{"phase": "builder", "step": 2}, {"phase": "reviewer", "step": 3}]}
        assert artifact_name("builder", 4, state) == "04-builder-fix-1.md"
        state["history"] += [{"phase": "builder", "step": 4}, {"phase": "reviewer", "step": 5}]
        assert artifact_name("builder", 6, state) == "06-builder-fix-2.md"
        # A step already in the history keeps the name it was given.
        assert artifact_name("builder", 4, state) == "04-builder-fix-1.md"
        assert artifact_name("builder", 2, state) == "02-builder.md"

    def test_reviewer_retry_names(self):
        state = {"retries": {"builder": 0, "reviewer": 1}}
        assert artifact_name("reviewer", 5, state) == "05-reviewer-pass-2.md"

    def test_tester_retry_names(self):
        state = {"retries": {"builder": 0, "reviewer": 0, "tester": 1}}
        assert artifact_name("tester", 6, state) == "06-tester-pass-2.md"


# ---------------------------------------------------------------------------
# check_state_consistency — warn but don't crash
# ---------------------------------------------------------------------------

class TestStateConsistency:
    def test_no_crash_on_empty_state(self, capsys):
        with tempfile.TemporaryDirectory() as tmpdir:
            orig = settings.TASKS_DIR
            settings.TASKS_DIR = Path(tmpdir)
            try:
                task_dir = Path(tmpdir) / "test-task"
                task_dir.mkdir()
                state = {"current_phase": "builder", "history": []}
                # Should not raise
                check_state_consistency("test-task", state, "architect", 1)
            finally:
                settings.TASKS_DIR = orig

    def test_phase_mismatch_warns(self, capsys):
        with tempfile.TemporaryDirectory() as tmpdir:
            orig = settings.TASKS_DIR
            settings.TASKS_DIR = Path(tmpdir)
            try:
                task_dir = Path(tmpdir) / "test-task"
                task_dir.mkdir()
                state = {"current_phase": "builder", "history": []}
                check_state_consistency("test-task", state, "reviewer", 3)
                captured = capsys.readouterr()
                assert "STATE WARNINGS" in captured.out
                assert "run.yaml current_phase is 'builder'" in captured.out
            finally:
                settings.TASKS_DIR = orig


# ---------------------------------------------------------------------------
# YAML round-trip
# ---------------------------------------------------------------------------

class TestYaml:
    def test_round_trip(self):
        data = {"key": "value", "nested": {"a": 1, "b": [1, 2, 3]}}
        text = dump_yaml(data)
        loaded = load_yaml(text)
        assert loaded == data

    def test_empty_string(self):
        assert load_yaml("") == {}

    def test_none_string(self):
        assert load_yaml("null") is None or load_yaml("null") == {}


# ---------------------------------------------------------------------------
# Registry and relay-specific features
# ---------------------------------------------------------------------------

class TestResolveRepoPath:
    @pytest.fixture
    def registry(self, tmp_path, monkeypatch):
        """A registry file that settings reads for the length of one test."""
        def write(repos: dict) -> None:
            path = tmp_path / "registry.yaml"
            path.write_text(dump_yaml({"repos": repos}))
            monkeypatch.setattr(settings, "REGISTRY_PATH", path)
        return write

    def test_returns_none_without_registry(self, monkeypatch):
        monkeypatch.setattr(settings, "REGISTRY_PATH", None)
        assert _resolve_repo_path("anything") is None

    def test_returns_none_for_missing_alias(self, registry):
        registry({"existing": "/some/path"})
        assert _resolve_repo_path("nonexistent") is None

    def test_returns_path_for_valid_alias(self, registry):
        registry({"my-repo": "/tmp/my-repo"})
        assert _resolve_repo_path("my-repo") == Path("/tmp/my-repo")


class TestModeAwareConstants:
    def test_cli_cmd_is_string(self):
        assert isinstance(_CLI_CMD, str)
        assert len(_CLI_CMD) > 0


class TestCmdRegister:
    def test_register_creates_registry(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            orig_reg = settings.REGISTRY_PATH
            settings.REGISTRY_PATH = Path(tmpdir) / "registry.yaml"
            # Create a fake repo dir
            repo_dir = Path(tmpdir) / "my-repo"
            repo_dir.mkdir()
            try:
                assert cmd_register(str(repo_dir), alias="test-repo") == 0
                assert settings.REGISTRY_PATH.exists()
                with open(settings.REGISTRY_PATH) as f:
                    reg = load_yaml(f.read())
                assert reg["repos"]["test-repo"] == str(repo_dir.resolve())
                # Should also create .relay.yaml in target
                assert (repo_dir / ".relay.yaml").exists()
            finally:
                settings.REGISTRY_PATH = orig_reg


class TestTheCommandLineExitsWithEachCommandsCode:
    """relay.main is the one place a command's exit code becomes the
    process's exit, and it names each command that returns one. A refusal
    from each must still exit 1 there."""

    @pytest.mark.parametrize("arguments", [
        ["start", "nope"],
        ["next", "nope"],
        ["validate", "nope"],
        ["send-back", "nope"],
        ["override", "nope", "builder"],
        ["note", "nope", "--note", "x"],
        ["abort", "nope"],
        ["decide", "nope", "approve", "--step", "1", "--gate", "approval"],
        ["register", "/nonexistent/path/that/does/not/exist"],
        ["recover", "--init", "--from-projections"],
    ], ids=lambda arguments: arguments[0])
    def test_a_refusal_exits_1(self, send_back_config, arguments):
        with pytest.raises(SystemExit) as stopped:
            run_relay(send_back_config, *arguments)
        assert stopped.value.code == 1

    def test_show_of_a_report_that_is_not_there_exits_1(self, send_back_config):
        (settings.TASKS_DIR / "shown").mkdir(parents=True)
        (settings.TASKS_DIR / "shown" / "brief.md").write_text("# Brief\n")
        assert commands.cmd_start("shown", auto=False, config=send_back_config) == 0
        with pytest.raises(SystemExit) as stopped:
            run_relay(send_back_config, "show", "shown", "07-builder")
        assert stopped.value.code == 1
