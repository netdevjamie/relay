# Changelog

## 0.3.0

### Added

- **A dashboard.** `relay dashboard` opens every project and task in your browser: what needs you, what is stuck and why, what each role claimed beside what Relay saw. Decide, leave notes, start and stop roles, create tasks and add projects there. It listens on this computer only and needs no account. `--read-only` shows and changes nothing. See `docs/dashboard.md`.
- **A demo.** `relay demo` runs a task through the real engine in a throwaway project, with a script playing the roles: no Claude Code, no account, no network. `relay demo --dashboard` fills four made-up projects to look around in.
- **A shorter start.** `relay init` finds a project's test command, writes its profile, makes the ledger and registers it. `relay new` writes the brief and, with `--start`, makes the branch and checkout and starts the task.
- `relay run` goes on role after role until the task is finished or needs you. `relay resume` hands an unfinished step to its role again with the same prompt. `relay stop` ends a role Relay is running and leaves the step open.
- `checks` in a project's profile: commands such as a linter or type checker that Relay runs after the tests pass and before a review. The list is read from the base branch.
- Practices: Markdown files in `.relay/practices/`, given only to the roles and the changes they are about, read from the base branch.
- `relay decide --seen` refuses a decision when the step, its report or the commit changed since it was read.
- `relay doctor` checks the machine, the install, the registered projects and the ledger. For each open task whose checkout is gone it says whether the work is still on the branch and the command that brings it back. In 0.2.0 it was a placeholder.
- New documents: the security model, the architecture, integrations and troubleshooting, with how to remove Relay.

### Changed

- Two commands cannot work on the same task at once. The second is refused.
- An approval says where it came from: an agent's session, or `unverified`. Receipts list "Recorded approvals", not "Human sign-offs", because Relay does not check who ran a command.
- The ledger records when a role's process ended, so a role that stopped without a report shows as stopped and not as running.
- The JSON API's approvals gain `commit`, `actor`, `agent_session`, `via` and `provenance`; `relay.profile` gains `practices`; a test run with checks gains `checks`. The schema version is still 5.

### Fixed

- The README said `--auto` goes on until a gate. It runs one role. `relay run` is the command that goes on.
- The ledger check no longer reports a healthy ledger as damaged while another Relay process is writing.

- Every task with a brief or plan you had approved stopped for good at its last step: that approval was tied to the commit it was given at, and the Builder then moved the branch. Approving a brief or a plan is no longer a sign-off on code. An approval of code that is out of date now stops the task with a question, `approval_outdated`, and an answer, where it used to be a dead end. `relay finalize` and `relay deploy` still refuse one.
- An aborted task stays closed. A role that was still running could reopen it.
- `relay stop` during Relay's own test run ends the tests too.
- `relay audit --exceptions` and receipts no longer list an approved brief or plan as an outdated approval.
- Stopping two roles on a Mac could fail halfway when one had just ended.
- `relay card` and `relay waiting` say when a role ended without a report or a checkout is gone, and the card shows Relay's own test result when that is why the task stopped.
- `relay status` for a task that does not exist fails, with exit code 1.
- `./setup.sh` looks past a `python3` that is too old, such as the one that comes with macOS, for a newer one, and says so when there is none.
- `relay doctor` no longer calls a new install broken for having no ledger yet.
- A mistyped command gets one line, not the whole help.

### Upgrading

Run `./setup.sh` from the new version. The ledger's version does not change, so `relay rollback` to 0.2.0 works. A 0.2.0 install does not know `checks` in a profile and calls it an unknown key.

## 0.2.0

### Added

- Versioned installs: `./setup.sh` builds each install in its own folder and switches to it in one rename so active roles keep their version. `relay versions` lists kept versions, `relay rollback` reverts in one step, three versions are kept, ledger upgrades wait until active work finishes, and shared config moves to `RELAY_HOME/config.yaml`.
- Commit-level auditability (ledger version 2): records the checkout `head_sha` and named `actor` on steps, test runs, verdicts, approvals, and deploy decisions, chains events with SHA-256 hashes, backs up version 1 before upgrading, and blocks finalize or deploy if commits land after sign-off.
- Queryable audit views and CLI: `v_change_audit`, `v_audit_exceptions`, and `v_human_signoffs` SQL views, `relay approve`, `relay audit` (table, JSON, or CSV, with `--commit`, `--repo`, `--since`, and `--exceptions`), `relay verify-chain`, and `relay receipt` (JSON and Markdown PR receipts with optional OpenSSH signing and local Git notes).
- Parallel Security beside Reviewer under `--auto` (`parallel_gates`, on by default for risky tasks): starts Security on the same commit alongside Reviewer, records per-step and per-phase `duration_seconds`, and prints which config key stopped a timed-out role.
- Finding origin routing: distinguishes introduced findings from pre-existing ones so pre-existing findings do not force needless fix loops while preserving Security gates and logging follow-ups.
- The Arbiter, an eighth role. It is read-only and decides every pass with warnings, and any loop still finding a high-rated problem after two review loops on one plan. It rules move on, a targeted round, a re-plan or escalate to you. Code stops for you before a move on could close the task, reach Ops, or pass an open Security high or a failing test run, and a second re-plan stops for you too.
- Review loops are counted on the current plan (they start again after a re-plan), and `relay status` and the JSON API break them down by cause.
- A task's base is pinned to a commit Relay confirmed at `relay start` and checks again before every role starts. A base that no longer contains that commit stops the task.
- Relay's own test runs stop for you when the branch changed the test command or a test harness file, or when fewer tests ran than before. A run that exits 0 with no tests run counts as failed.
- Seen to fail: when a branch adds or changes tests, Relay runs them over the base's code and shows on the gate which of them failed there.
- Relay's extra test runs happen in a throwaway clone, never in your checkout.
- `test_harness` and `test_clean_checkout` in a project's profile: name extra harness files, and run Relay's tests in a fresh checkout of the commit.
- A sizing hint after each Builder round, from the paths the branch changed. The Reviewer must answer it on a task that is not risky, and the Reviewer or the Arbiter can raise the sizing mid-run.
- `relay resize`: you change a task's sizing either way, with a reason. Only you can lower one.
- `risk_paths` in a project's profile adds path patterns to the sizing hint, read from the base branch.
- Under `--auto`, every role is started with its permission mode written on the call, and stopped after a time limit (two hours unless set).
- Per-role settings under `roles:` in Relay's config: `model`, `effort`, `timeout_seconds`, `permission_mode` and `autocompact_pct` (`CLAUDE_AUTOCOMPACT_PCT_OVERRIDE`).
- Each role is handed a reading list: the brief, the latest report of each role that has run and the report the round answers, with the rest of the task folder as optional history.
- The ledger records its own version and backs itself up before an upgrade.
- A command reference (`docs/commands.md`) with an example of every command, and a quick start you can run from a fresh clone.

### Changed

- The JSON read API is at `schema_version` 5: new gate kinds for the Arbiter and the time limit, step/phase timing fields, and `parallel_gates` (see `docs/json-api.md`).
- A pass with warnings no longer stops for you on its own; it goes to the Arbiter, which escalates when the call is yours. This replaces the 0.1.0 stop after two fix rounds.

### Removed

- The legacy per-project `.workflow/` mode.
- The recorded run in `examples/`. It showed the 0.1.0 warning gate, which now goes to the Arbiter.

## 0.1.0

First public release.

- A chain of seven roles (Designer, Architect, Builder, Reviewer, Tester, Security, Ops), sized by the brief: `fix`, `feature` or `project`, with Tester and Security added for risky work and Ops only when the brief deploys.
- Relay runs the project's tests itself after each Builder step and each Tester pass, and records the result in a SQLite ledger.
- Gates you can decide from a phone: `relay waiting`, `relay card`, `relay show` and `relay decide`.
- Fix rounds stop for the owner after two rounds that still find a high-rated problem.
- Prototype mode: `relay proto` and `relay promote`.
- A JSON read API (`relay list --json`, `relay status --json`).
- `relay doctor` checks an install end to end.
- `setup.sh` warns when another `relay` on your PATH would run instead, and says which one runs.
- A security policy (`SECURITY.md`): report vulnerabilities privately through GitHub.
- A sample app, a sample brief and a recorded real run in `examples/`.
