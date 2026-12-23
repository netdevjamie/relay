"""Tests for config-driven tighter fix-loop limits and warning routing:
- review_loops_before_arbiter
- arbiter_on_warnings: "security_only"
"""

import copy
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import arbiter
import evidence
import routing
import settings
import sizing as sizing_module


def _fast_config(**overrides) -> dict:
    cfg = copy.deepcopy(settings.DEFAULT_CONFIG)
    cfg["max_retries"] = 2
    cfg["review_loops_before_arbiter"] = 1
    cfg["arbiter_on_warnings"] = "security_only"
    cfg["human_gates"]["reviewer_approved_with_warnings"] = False
    cfg["human_gates"]["tester_pass_with_concerns"] = False
    cfg.update(overrides)
    return cfg


def _base_state(history, retries=None):
    return {
        "task_id": "t-fast",
        "phase": history[-1]["phase"],
        "status": "in_progress",
        "deploy": False,
        "history": history,
        "retries": retries or {},
    }


def test_review_loops_before_arbiter_1_calls_arbiter_after_single_fix_round():
    cfg = _fast_config()
    # First review asks for changes: 0 review loops so far -> 1 automatic builder round.
    h0 = [
        {"step": 1, "phase": "designer", "verdict": "ready-for-architect"},
        {"step": 2, "phase": "architect", "verdict": "ready-for-builder"},
        {"step": 3, "phase": "builder", "verdict": "ready-for-review"},
        {"step": 4, "phase": "reviewer", "verdict": "changes_requested"},
    ]
    d0 = routing.decide_routing(_base_state(h0), "reviewer", "changes_requested", cfg)
    assert d0.outcome == routing.ROUTE_ADVANCE
    assert d0.next_phase == "builder"

    # Second review still asks for changes: 1 review loop completed -> calls Arbiter immediately.
    h1 = h0 + [
        {"step": 5, "phase": "builder", "verdict": "ready-for-review"},
        {"step": 6, "phase": "reviewer", "verdict": "changes_requested"},
    ]
    d1 = routing.decide_routing(_base_state(h1, retries={"builder": 1}), "reviewer", "changes_requested", cfg)
    assert d1.outcome == routing.ROUTE_ADVANCE
    assert d1.next_phase == settings.ARBITER
    assert d1.arbiter_situation == arbiter.SITUATION_LOOP


def test_security_only_advances_reviewer_and_tester_warnings_without_arbiter():
    cfg = _fast_config()
    h_rev = [
        {"step": 1, "phase": "designer", "verdict": "ready-for-architect"},
        {"step": 2, "phase": "architect", "verdict": "ready-for-builder"},
        {"step": 3, "phase": "builder", "verdict": "ready-for-review"},
        {"step": 4, "phase": "reviewer", "verdict": "approved_with_warnings"},
    ]
    d_rev = routing.decide_routing(
        _base_state(h_rev), "reviewer", "approved_with_warnings", cfg,
        sizing=sizing_module.FULL_CHAIN,
    )
    assert d_rev.outcome == routing.ROUTE_ADVANCE
    assert d_rev.next_phase == "tester"

    # Non-risky task with no deploy completes cleanly straight from reviewer approved_with_warnings.
    d_rev_small = routing.decide_routing(
        _base_state(h_rev), "reviewer", "approved_with_warnings", cfg,
        sizing=sizing_module.Sizing(size="small", risky=False),
    )
    assert d_rev_small.outcome == routing.ROUTE_COMPLETE_SKIPPING_OPS

    # Tester pass_with_concerns advances straight to security.
    h_test = h_rev + [{"step": 5, "phase": "tester", "verdict": "pass_with_concerns"}]
    d_test = routing.decide_routing(
        _base_state(h_test), "tester", "pass_with_concerns", cfg,
        sizing=sizing_module.FULL_CHAIN,
    )
    assert d_test.outcome == routing.ROUTE_ADVANCE
    assert d_test.next_phase == "security"


def test_security_only_still_sends_security_findings_to_arbiter():
    cfg = _fast_config()
    h_sec = [
        {"step": 1, "phase": "designer", "verdict": "ready-for-architect"},
        {"step": 2, "phase": "architect", "verdict": "ready-for-builder"},
        {"step": 3, "phase": "builder", "verdict": "ready-for-review"},
        {"step": 4, "phase": "reviewer", "verdict": "approved"},
        {"step": 5, "phase": "tester", "verdict": "pass"},
        {"step": 6, "phase": "security", "verdict": "findings"},
    ]
    d_sec = routing.decide_routing(
        _base_state(h_sec), "security", "findings", cfg,
        sizing=sizing_module.FULL_CHAIN,
    )
    assert d_sec.outcome == routing.ROUTE_ADVANCE
    assert d_sec.next_phase == settings.ARBITER
    assert d_sec.arbiter_situation == arbiter.SITUATION_WARNING


def test_security_only_still_respects_failing_tests_and_explicit_human_gate():
    cfg = _fast_config()
    h_rev = [
        {"step": 1, "phase": "designer", "verdict": "ready-for-architect"},
        {"step": 2, "phase": "architect", "verdict": "ready-for-builder"},
        {"step": 3, "phase": "builder", "verdict": "ready-for-review"},
        {"step": 4, "phase": "reviewer", "verdict": "approved_with_warnings"},
    ]
    # Failing Relay test run still overrides tester pass_with_concerns.
    h_test = h_rev + [{"step": 5, "phase": "tester", "verdict": "pass_with_concerns"}]
    d_fail = routing.decide_routing(
        _base_state(h_test), "tester", "pass_with_concerns", cfg,
        test_run={"outcome": evidence.OUTCOME_FAILED},
    )
    assert d_fail.outcome == routing.ROUTE_ADVANCE
    assert d_fail.next_phase == "builder"

    # Explicit human gate true stops for owner instead of auto-advancing or calling Arbiter.
    cfg_gated = _fast_config()
    cfg_gated["human_gates"]["reviewer_approved_with_warnings"] = True
    d_gate = routing.decide_routing(
        _base_state(h_rev), "reviewer", "approved_with_warnings", cfg_gated,
        sizing=sizing_module.FULL_CHAIN,
    )
    assert d_gate.outcome == routing.ROUTE_OWNER_GATE
    assert d_gate.next_phase == "tester"
