"""Shared walks for tests of the owner's gates: one helper per gate kind
that walks a task there, and the table of the choices each kind's card
offers.

Every walk works on the temp ledger of the `config` fixture
(walk_fixtures.py).
"""

import run_state
from tests.arbiter_fixtures import stand_at_the_gate
from tests.rounds_fixtures import automatic_rounds, next_, reviewer_asks_for_changes
from tests.walk_fixtures import UP_TO_REVIEW, finish_step, task_at


SECURITY_DONE = UP_TO_REVIEW + [("approved", ""), ("pass", "")]


def deploying(walk):
    return [(verdict, extra.replace("deploy: no", "deploy: yes")) for verdict, extra in walk]


# A warnings verdict goes to the Arbiter since 2026-11-20. These two gates
# are where a `relay next` from before then stopped, left standing; the
# Arbiter's own gates are walked to in test_arbiter_routing.py.
def at_approval(task_id, config):
    task_at(task_id, config, UP_TO_REVIEW)
    finish_step(task_id, config, "approved_with_warnings")
    stand_at_the_gate(task_id, config)


def at_accept_close(task_id, config):
    task_at(task_id, config, SECURITY_DONE)
    finish_step(task_id, config, "findings")
    stand_at_the_gate(task_id, config)


def at_deploy(task_id, config):
    task_at(task_id, config, deploying(SECURITY_DONE) + [("secure", "")])
    finish_step(task_id, config, "deploy-ready")
    next_(task_id, config)


def at_deploy_flag_missing(task_id, config):
    task_at(task_id, config, [("ready-for-architect", ""), ("ready-for-builder", "")])


def at_owner_decision(task_id, config):
    task_at(task_id, config, [("needs-human-input", "")])


def at_retry_limit(task_id, config):
    config["max_retries"] = 2
    automatic_rounds(task_id, config, 2)
    reviewer_asks_for_changes(task_id, config)


def at_fix_rounds(task_id, config):
    """A fix_rounds gate left standing from before the Arbiter: two fix
    rounds, then a high the old `relay next` stopped at."""
    automatic_rounds(task_id, config, 2)
    finish_step(task_id, config, "changes_requested")
    stand_at_the_gate(task_id, config)


def at_paused(task_id, config):
    task_at(task_id, config, UP_TO_REVIEW)
    finish_step(task_id, config, "changes_requested")
    state = run_state.load_run_state(task_id, config)
    state["status"] = "blocked"
    run_state.save_run_state(task_id, state, config)


TAIL = ["move-to", "abort", "note"]


GATES = {   # each gate kind: how to walk there, and the choice names its card offers
    "approval": (at_approval, ["approve", "send-back"] + TAIL),
    "approval to done": (at_accept_close, ["accept-close", "send-back"] + TAIL),
    "deploy_approval": (at_deploy, ["deploy-done"] + TAIL),
    "deploy_flag_missing": (at_deploy_flag_missing, TAIL),
    "owner_decision": (at_owner_decision, ["send-back"] + TAIL),
    "retry_limit": (at_retry_limit, ["send-back"] + TAIL),
    "fix_rounds": (at_fix_rounds, ["send-back"] + TAIL),
    "blocked": (at_paused, TAIL),
}
