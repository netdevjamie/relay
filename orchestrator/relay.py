#!/usr/bin/env python3
"""
Relay: a multi-agent workflow orchestrator.

Manages state, routing, artifact numbering, and agent invocation
across multiple registered repositories from a single install.

The `relay` command's argument parsing and entry point. Every command is
listed in the help text below (`relay --help`) and documented with an
example in docs/commands.md.
"""

import argparse
import difflib
import os
import re
import signal
import sys
from contextlib import nullcontext
from pathlib import Path

import audit
import dashboard_server
import db
import demo
import hub_cli
import onboarding
import proto
import resume
import running
import settings
import stop_signals
import task_lock
from doctor import run_doctor
from printable import printable
from read_api import TaskNotFound
from commands import (
    JSON_COMMANDS, cmd_abort, cmd_card, cmd_decide, cmd_gate_check, cmd_list,
    cmd_next, cmd_no_tests, cmd_note, cmd_override, cmd_profile, cmd_profile_accept, cmd_recover,
    cmd_register, cmd_resize, cmd_rollback, cmd_send_back, cmd_show, cmd_start, cmd_status,
    cmd_validate, cmd_versions, cmd_waiting, run_json_command, sanitize_task_id,
)
from settings import PIPELINE_ORDER
from version import VERSION

NOTE_COMMANDS = ("override", "send-back", "note", "decide")

# Commands with an argument parser of their own.
OWN_PARSER = {"init": onboarding.run_init, "new": onboarding.run_new, "demo": demo.run_demo,
              "dashboard": dashboard_server.run_dashboard, "hub": hub_cli.run_hub}


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------

def run_proto(args, parser) -> int:
    """`relay proto start|done|list` and `relay promote`: prototype mode
    (proto.py). Not runs of the chain, so they need no ledger."""
    try:
        if args.command == "promote":
            if not args.task_id:
                parser.error("'promote' requires the prototype's name")
            lines = proto.promote(args.task_id, args.size, args.risky, args.as_task,
                                  deploy=args.deploy)
        elif args.task_id == "list":
            lines = proto.list_lines()
        elif args.task_id in ("start", "done"):
            if not args.phase:
                parser.error(f"'proto {args.task_id}' requires the prototype's name")
            if args.task_id == "start":
                lines = proto.start(args.phase, args.repo, args.idea, args.hours)
            else:
                lines = proto.done(args.phase)
        else:
            parser.error("'proto' takes start, done or list")
    except proto.ProtoError as problem:
        print(f"Error: {problem}")
        return 1
    print("\n".join(lines))
    return 0


def exit_on_failure(exit_code: int) -> None:
    """End the process with a command's exit code when it is not 0. A
    command that succeeds returns normally."""
    if exit_code:
        sys.exit(exit_code)


class _Parser(argparse.ArgumentParser):
    """Says what is wrong in a line or two, without the whole help."""
    def error(self, message):
        unknown = re.match(r"argument command: invalid choice: '(.*?)'", message)
        if unknown:
            near = difflib.get_close_matches(unknown[1], next(a.choices for a in self._actions if a.dest == "command"), 1)
            message = f"there is no command {printable(unknown[1], 60)!r}" + (f"; did you mean '{near[0]}'?" if near else "")
        self.exit(2, f"Error: {message}\n  '{settings._CLI_CMD} --help' lists every command.\n")


def main():
    if sys.argv[1:2] and sys.argv[1] in audit.COMMANDS:
        sys.exit(audit.run(sys.argv[1:]))
    if sys.argv[1:2] == ["--version"]:
        print(f"relay {VERSION}")
        return
    if sys.argv[1:2] and sys.argv[1] in OWN_PARSER:
        exit_on_failure(OWN_PARSER[sys.argv[1]](sys.argv[2:]))
        return
    parser = _Parser(
        description="Runs coding agents through a build, a review and your own tests, and stops when a decision is yours",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""
Commands:
  demo     [--dashboard]             See Relay work in a throwaway project: no AI model, no account
  init     [path]                    Set up a project: ledger, test command, registration
  new      <task-id> --repo <alias> --goal TEXT [--start [--auto]]
                                      Write a task's brief; --start gives it a branch and starts it
  dashboard [--read-only] [--port N]  Every project and task in your browser, on this computer only
  hub      [--banner-only] [--dash]   Optional Hub banner, fleet status, and Claude Code launcher
  start    <task-id> --repo <alias>  Start a new task in the current checkout (or --worktree PATH),
                                      which must be on a branch of its own; Relay makes no worktree
  next     <task-id>                 Parse latest artifact and advance workflow
  run      <task-id>                 Go on from here, role after role, until it needs you
  resume   <task-id> [--auto]        Hand the open step to its role again (it ended with no report)
  stop     <task-id>                 End the role Relay is running; the step stays open
  status   <task-id> [--json]        Show task status and history
  list     [--json]                  List all tasks across all repos
  gate-check <task-id> [--json]      Say whether a task is waiting, and on whom
  profile  <repo> [--json]           Check a repo's project profile (.relay/profile.yaml)
  profile  <repo> --accept           Accept its test command: Relay runs it once and records the result
  profile  <repo> --no-tests         Record that the repo has no tests, on purpose
  validate <task-id>                 Check brief, run state, and artifacts for errors
  send-back <task-id> [--note TEXT]  Return the latest step for fixes (not an approval)
  note     <task-id> --note TEXT     Record a decision or a fact for later agents; moves nothing
  override <task-id> <phase>         Manually set next phase (human override)
  abort    <task-id>                 Abort a task run
  waiting                            List every task waiting on you (phone-sized)
  card     <task-id>                 One task's gate card: the gate in words, named choices
  show     <task-id> <report>        Print a report or the brief whole, by name
  decide   <task-id> <choice> --step N --gate KIND [--to PHASE] [--note TEXT]
                                      Make a choice from the card, for that step only
  resize   <task-id> [--size S] [--risky yes|no] --reason TEXT
                                      Change a task's sizing, either way (only the owner lowers one)
  register <path> [--alias <name>]   Register a repo with relay, and propose its test command
  proto start <name> --repo <alias> --idea TEXT [--hours N]
                                      Prototype: build a sketch fast on proto/<name>, no chain
  proto done <name>                  The prototype is ready to show (needs a screenshot)
  proto list                         Every prototype and where it went
  promote <name> --size feature|project --risky yes|no [--deploy] [--as <task-id>]
                                      Turn a shown prototype into a real task; its code is never merged
  doctor                             Check Python, the install, config, registry and ledger; changes nothing
  audit [--repo NAME] [--exceptions]  Search changes and approvals
  verify-chain                       Check the ledger event hashes
  receipt <task-id>                  Export a JSON and Markdown receipt
  approve <task-id>                  Record an approval of the current commit (who ran it is not verified)
  finalize <task-id>                 Record the merged PR and commit
  deploy <task-id>                   Record the deployed commit
  versions                           The live version, the versions kept, what uses each,
                                      and whether a ledger upgrade waits
  rollback [<version>]               Make the version before the live one (or the one named)
                                      live again; nothing is copied
  recover  [--init | --from-projections [--decisions FILE] [--apply] | --regenerate-projections [task-id]]
                                      Sqlite-backend recovery/reconciliation (see below)
        """,
    )
    parser.add_argument("command", choices=["start", "next", "run", "resume", "stop", "status", "list", "gate-check", "profile", "validate", "send-back", "override", "note", "abort", "waiting", "card", "show", "decide", "resize", "register", "doctor", "recover", "proto", "promote", "versions", "rollback"])
    parser.add_argument("task_id", nargs="?", help="Task ID, repo path (register), repo alias or path "
                                                   "(profile), or version (rollback)")
    parser.add_argument("phase", nargs="?", help="Phase for override; report name for show; choice for decide")
    parser.add_argument("--step", type=int, help="decide: the step the card was for")
    parser.add_argument("--gate", dest="gate_kind", help="decide: the kind of gate the card was for")
    parser.add_argument("--seen", metavar="FINGERPRINT",
                        help="decide: refuse if the gate changed since this fingerprint was read (the dashboard sends it)")
    parser.add_argument("--to", choices=PIPELINE_ORDER + ["done"], dest="to_phase",
                        help="decide move-to: the phase to move to")
    parser.add_argument("--auto", action="store_true", help="Auto-invoke agents via claude CLI")
    parser.add_argument("--deploy", action="store_true", help="Initial deploy guess; the Architect's plan decides whether Ops runs")
    parser.add_argument("--repo", help="Target repo alias for task")
    parser.add_argument("--base", help="start: the branch the task is based on (default: the repo's default branch)")
    parser.add_argument("--worktree", metavar="PATH",
                        help="start: the checkout the task builds in (default: the current folder)")
    parser.add_argument("--alias", help="Alias for register command")
    parser.add_argument("--accept", action="store_true",
                        help="profile: accept the repo's test command, run it once and record the result")
    parser.add_argument("--no-tests", action="store_true", dest="no_tests",
                        help="profile: record that the repo has no tests on purpose")
    parser.add_argument("--idea", help="proto start: one paragraph: what it is, who it is for, what 'wow' looks like")
    parser.add_argument("--hours", type=float, help="proto start: the timebox in hours (default 4, at most 8)")
    parser.add_argument("--size", help="promote: how big the real build is: feature or project; "
                                       "resize: the task's new size: fix, feature or project")
    parser.add_argument("--risky", help="promote, resize: yes for auth, input handling, money or "
                                        "production data; else no")
    parser.add_argument("--reason", help="resize: why the sizing changes (required, one line)")
    parser.add_argument("--as", dest="as_task", metavar="TASK_ID",
                        help="promote: the real task's id (default <name>-build)")
    parser.add_argument("--note", help="override, send-back, note: what the owner decided or wants changed; "
                                       "recorded in the ledger and given to every later agent")
    parser.add_argument("--note-file", metavar="FILE", help="the same, read from a file (for a longer note)")
    parser.add_argument("--json", action="store_true", dest="as_json",
                        help="status, list, gate-check, profile: print JSON (see docs/json-api.md)")
    parser.add_argument("--init", action="store_true", help="recover: create a fresh canonical database if none exists")
    parser.add_argument("--from-projections", action="store_true",
                         help="recover: report (or, with --apply, import) reconciliation against Markdown/YAML projections")
    parser.add_argument("--apply", action="store_true", help="recover: actually write the --from-projections import, not just report it")
    parser.add_argument("--decisions", metavar="FILE",
                         help="recover --from-projections: YAML file of explicit migration decisions")
    parser.add_argument("--regenerate-projections", action="store_true",
                         help="recover: regenerate run.yaml for one task_id, or all tasks if omitted")

    args = parser.parse_args()
    if args.note and args.note_file:
        parser.error("give --note or --note-file, not both")
    if args.note_file:
        try:
            args.note = Path(args.note_file).read_text()
        except OSError as problem:
            parser.error(f"--note-file could not be read: {problem}")
    if args.note is not None and args.command not in NOTE_COMMANDS:
        parser.error("--note and --note-file are for override, send-back, note and decide")
    if (args.step is not None or args.gate_kind or args.to_phase or args.seen) and args.command != "decide":
        parser.error("--step, --gate, --to and --seen are for decide")
    if args.command == "decide" and (args.step is None or not args.gate_kind or not args.phase):
        parser.error("'decide' requires a task id, a choice, --step and --gate (the card gives all four)")
    if args.worktree and args.command != "start":
        parser.error("--worktree is for start")
    if args.command == "show" and not args.phase:
        parser.error("'show' requires a task id and a report name, such as brief or 03-builder")
    if args.as_json and args.command not in JSON_COMMANDS + ("profile",):
        parser.error(f"--json is only available for: {', '.join(JSON_COMMANDS)}, profile")
    if (args.accept or args.no_tests) and args.command != "profile":
        parser.error("--accept and --no-tests are for profile")
    if args.accept + args.no_tests + args.as_json > 1 and args.command == "profile":
        parser.error("give one of --accept, --no-tests and --json")
    # Before the config is read, so a config that no longer loads cannot
    # stop a rollback.
    if args.command == "versions":
        sys.exit(cmd_versions())
    if args.command == "rollback":
        sys.exit(cmd_rollback(args.task_id))
    if args.command == "doctor":
        sys.exit(run_doctor())
    config = settings.load_config()

    if config.get("auto_invoke"):
        args.auto = True

    if args.command == "profile":
        # Needs neither the ledger nor a task.
        if not args.task_id:
            parser.error("'profile' requires a repo alias or path")
        if args.accept:
            sys.exit(cmd_profile_accept(args.task_id, config))
        if args.no_tests:
            sys.exit(cmd_no_tests(args.task_id))
        sys.exit(cmd_profile(args.task_id, args.as_json))

    proto_only = {"--idea": args.idea, "--hours": args.hours}
    promote_only = {"--as": args.as_task}
    promote_or_resize = {"--size": args.size, "--risky": args.risky}
    for flag, value in proto_only.items():
        if value is not None and args.command != "proto":
            parser.error(f"{flag} is for proto start")
    for flag, value in promote_only.items():
        if value is not None and args.command != "promote":
            parser.error(f"{flag} is for promote")
    for flag, value in promote_or_resize.items():
        if value is not None and args.command not in ("promote", "resize"):
            parser.error(f"{flag} is for promote and resize")
    if args.reason is not None and args.command != "resize":
        parser.error("--reason is for resize")

    if args.command in ("proto", "promote"):
        sys.exit(run_proto(args, parser))

    if args.command == "register":
        if not args.task_id:
            parser.error("'register' requires a repo path")
        exit_on_failure(cmd_register(args.task_id, alias=args.alias))
        return

    if args.command == "recover":
        exit_on_failure(cmd_recover(config, task_id=args.task_id, init=args.init,
                                    from_projections=args.from_projections, apply=args.apply,
                                    regenerate_projections=args.regenerate_projections,
                                    decisions_path=args.decisions))
        return

    if args.command == "waiting" and args.task_id:
        parser.error("'waiting' takes no task id: it lists every task waiting on you")
    if args.command not in ("list", "waiting") and not args.task_id:
        parser.error(f"Command '{args.command}' requires a task_id")

    if args.as_json:
        sys.exit(run_json_command(args.command, args.task_id, config))

    exit_code = 0
    try:
        with _task_held(args.command, args.task_id):
            exit_code = run_task_command(args, config, parser)
    except task_lock.TaskBusy:
        print(f"Not run: another relay command is working on {args.task_id}. "
              f"Nothing was read or recorded. Try again when it has finished.")
        sys.exit(1)
    except db.TaskAborted:
        print(f"\nStopped: {args.task_id} was aborted while this command was working on it. "
              f"Nothing more was recorded or started.")
        sys.exit(1)
    except TaskNotFound as e:
        print(f"Error: {e}")
        sys.exit(1)
    except db.DatabaseUnavailable as e:
        # Fail closed, cleanly -- never a raw traceback, and never a
        # silent fallback to the files backend or to projection data.
        print(f"Error: {e}")
        sys.exit(1)
    exit_on_failure(exit_code)


def _task_held(command: str, task_id: str | None):
    """The task's lock, for a command that moves a task. An id that could
    not be a task's is left for the command itself to refuse."""
    if command not in task_lock.MOVING_COMMANDS:
        return nullcontext()
    try:
        sanitize_task_id(task_id)
    except ValueError:
        return nullcontext()
    return task_lock.held(settings.TASKS_DIR.parent, task_id)


def run_task_command(args, config: dict, parser) -> int:
    """Run one command that reads or moves tasks. Returns its exit code."""
    exit_code = 0
    if args.command == "list":
        cmd_list(config)
        return 0
    if args.command == "waiting":
        cmd_waiting(config)
        return 0

    if args.command == "start":
        exit_code = cmd_start(args.task_id, args.auto, config, deploy_intent=args.deploy,
                              repo=args.repo, base=args.base, worktree=args.worktree)
    elif args.command == "next":
        exit_code = cmd_next(args.task_id, args.auto, config)
    elif args.command == "resume":
        exit_code = resume.cmd_resume(args.task_id, config, args.auto)
    elif args.command == "stop":
        exit_code = resume.cmd_stop(args.task_id, config)
    elif args.command == "run":
        exit_code = resume.cmd_run(args.task_id, config)
    elif args.command == "status":
        cmd_status(args.task_id, config)
    elif args.command == "gate-check":
        cmd_gate_check(args.task_id, config)
    elif args.command == "validate":
        exit_code = cmd_validate(args.task_id, config)
    elif args.command == "send-back":
        exit_code = cmd_send_back(args.task_id, config, args.auto, note=args.note)
    elif args.command == "override":
        if not args.phase:
            parser.error("'override' requires a phase argument")
        exit_code = cmd_override(args.task_id, args.phase, config, args.auto, note=args.note)
    elif args.command == "note":
        exit_code = cmd_note(args.task_id, config, args.note)
    elif args.command == "abort":
        exit_code = cmd_abort(args.task_id, config)
    elif args.command == "card":
        cmd_card(args.task_id, config)
    elif args.command == "show":
        exit_code = cmd_show(args.task_id, args.phase, config)
    elif args.command == "resize":
        exit_code = cmd_resize(args.task_id, config, args.size, args.risky, args.reason)
    elif args.command == "decide":
        exit_code = cmd_decide(args.task_id, args.phase, args.step, args.gate_kind, args.to_phase,
                               args.note, config, args.auto, seen=args.seen)
    return exit_code


if __name__ == "__main__":
    # Only the command line records the process (running.py), so an install
    # or a ledger upgrade knows it runs; tests that call main() record nothing.
    try:
        with running.this_process_recorded(settings.RELAY_HOME, settings.VERSION_ID, sys.argv[1:3]):
            main()
    except stop_signals.RelayStopped as stopped:
        # What was running is stopped and tidied up. End by the signal, as Relay was asked to.
        signal.signal(stopped.signal_number, signal.SIG_DFL)
        os.kill(os.getpid(), stopped.signal_number)
