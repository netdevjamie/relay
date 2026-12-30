<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="docs/brand/relay-lockup-dark.svg">
    <source media="(prefers-color-scheme: light)" srcset="docs/brand/relay-lockup-light.svg">
    <img alt="Relay" src="docs/brand/relay-lockup-light.svg" height="64">
  </picture>
</p>

<p align="center">
  <a href="https://github.com/netdevjamie/relay/actions/workflows/test.yml"><img alt="tests" src="https://github.com/netdevjamie/relay/actions/workflows/test.yml/badge.svg"></a>
  <a href="CHANGELOG.md"><img alt="version: 0.5.0" src="https://img.shields.io/badge/release-v0.5.0-f97316.svg"></a>
  <a href="https://www.python.org/downloads/"><img alt="python: 3.11+" src="https://img.shields.io/badge/python-3.11%2B-blue.svg"></a>
  <img alt="dependencies: PyYAML" src="https://img.shields.io/badge/deps-PyYAML%20only-22c55e.svg">
  <a href="LICENSE"><img alt="license: MIT" src="https://img.shields.io/badge/license-MIT-64748b.svg"></a>
</p>

> **On 0.4.0?** It could mark a task completed without passing tests on its final code. 0.5.0 fixes that. Update with `git pull` and `./setup.sh`. [Details](https://github.com/netdevjamie/relay/issues/7)

```text
RELAY(1)                    Local Agent Orchestrator                   RELAY(1)
```

## NAME

**relay** - commit-pinned, multi-model gate runner for coding agents

## SYNOPSIS

```bash
relay init [REPO]                                  # detect tests, register repo, create ledger
relay new <id> --repo <alias> --size fix|feature|project --risky yes|no --goal "..." --start --auto
relay run <id>                                     # advance role-to-role until done or owner gate
relay waiting | relay card <id> | relay decide <id> <choice> --step N --gate KIND
relay dashboard [--read-only] [--port N]           # optional localhost Inbox / 3-pane Workbench
relay hub [--banner-only | --install-setup]        # optional terminal banner & /relay-setup wizard
relay demo [--dashboard]                           # offline scripted run, zero accounts, zero cleanup
```

## DESCRIPTION

An agent saying *"done, all tests pass"* is a claim, not evidence. **Relay verifies it.**

Relay routes a task across isolated git worktrees and distinct roles (**Designer**, **Architect**, **Builder**, **Reviewer**, **Tester**, **Security**, **Ops**, **Arbiter**), runs your test command itself at the exact commit after every build, runs new or modified tests against the base branch (*seen to fail*), records every verdict and test run in a SHA-256 hash-chained SQLite ledger, and halts whenever a decision belongs to you.

- **Local and terminal-first.** One Python package, one dependency (`PyYAML`), zero accounts, zero hosted services.
- **Mix-and-match providers.** Run `claude` by default, or assign any role to sandboxed `codex` (`-s read-only`), Antigravity (`agy`), `grok`, or a `custom` CLI in `config.yaml`.
- **Never pushes, merges, or deploys.** Finished work sits on a branch in its own worktree for you to inspect and land.

```text
█▀▀▄ █▀▀ █   █▀▀█ █  █
█▄▄▀ █▀▀ █   █▄▄█ █▄▄█
▀  ▀ ▀▀▀ ▀▀▀ ▀  ▀ ▄▄▄█
HUB v0.5.0  (~/Projects/.relay)
Fleet: ● claude  ● codex  ● agy  ● grok
Tasks: 8 total, 2 waiting on you, 1 in flight
```

## QUICKSTART

Requires macOS or Linux, `git`, and Python 3.11+. Run the offline demo first (no agent CLI, no account, no network):

```bash
git clone https://github.com/netdevjamie/relay.git
cd relay
./setup.sh
relay demo
```

The scripted Builder commits a broken change and claims it is finished. Relay runs the real test suite at that commit, rejects the claim, and routes it back. Pass `relay demo --dashboard` to inspect four throwaway repos in the local web UI; `Ctrl+C` deletes the temp workspace cleanly.

Run your first real task:

```bash
cd ~/code/my-project
relay init                          # finds test command, writes .relay/profile.yaml
git add .relay.yaml .relay && git commit -m "Configure Relay"

relay new cap-title-length --repo my-project --size fix --risky no \
  --goal "Titles longer than 80 characters are cut at a word." \
  --criterion "A title of 80 characters or less is unchanged." \
  --start --auto

relay waiting                       # stay in the terminal
relay dashboard                     # or open the optional localhost viewer
```

> **Note on `--auto`:** automatic dispatch launches agents non-interactively as your user (see [Security & Verification](#guarantees)). Omit `--auto` to print each role prompt and run it manually in any session you control.

## HELP SHAPE RELAY

Agents can write a lot of code. Knowing whether to believe them is the part nobody has finished. Relay has working answers to some of it and open questions about the rest.

A few that are open now:

- **What counts as proof?** Relay checks the commit, the count and whether a new test fails without the change. A branch can still swap a real test for an empty one, and Relay's own check passes.
- **When is a review still good?** One extra commit makes Relay ask for the review again, even if that commit only added a test.
- **How do you know a reviewer is any good?** There are twelve recorded cases. Real failures would make better ones.
- **How long should an instruction last?** A note the owner leaves on a task reaches every later role until the task ends. A later note can overrule it, but nothing can withdraw it.

The routing table is one file, the ledger is SQLite, there is one dependency, and [what is wrong with it](docs/known-limits.md) is written down. A failure you can reproduce, an experiment that did not work, or a good argument against a design is as useful here as a patch.

1. Run `relay demo` and watch a false claim get caught.
2. Read [`routing.py`](orchestrator/routing.py), then [how it is built](docs/architecture.md).
3. Take an [open issue](https://github.com/netdevjamie/relay/issues), or tell us which part of the approach is wrong.

[CONTRIBUTING.md](CONTRIBUTING.md) has a first change you can finish in one sitting. [docs/vision.md](docs/vision.md) has the longer questions.

## INTERFACES

Relay is CLI-first. Every UI layer is strictly optional and shells out to the same `relay` commands so ledger records are identical.

| Mode | Entrypoint | Best for |
| --- | --- | --- |
| **Pure CLI** | `relay waiting`, `relay card`, `relay decide` | Fast terminal workflows, SSH, scripts, phone gates via Remote Control |
| **Terminal Hub** | `relay hub [--banner-only \| --install-setup]` | Multi-repo coordinator banner, fleet check, optional `/relay-setup` wizard |
| **Inbox Dashboard** | `relay dashboard` (`View: Inbox`) | Clean localhost queue of what needs a decision across all repos |
| **3-Pane Workbench** | `relay dashboard` (`View: Workbench`) | Reviewing multi-file diffs with `+` inline line comments, risk badges, live log tail, hung-process alerts, and `#/worktrees` |

<p align="center">
  <img alt="Relay 3-pane Workbench: task rail, diff with risk tags and line-comment controls, and sticky decision panel" src="docs/images/workbench-dark.png" width="900">
</p>

## MULTI-MODEL FLEET

Configure providers once in `~/Projects/.relay/config.yaml` (never controllable by a task's branch). Full reference in [`orchestrator/config.example.yaml`](orchestrator/config.example.yaml).

```yaml
provider: claude          # default for all roles

roles:
  builder:
    provider: claude
    model: sonnet
  reviewer:
    provider: codex       # defaults to -s read-only -o <artifact>
    sandbox: read-only
  security:
    provider: grok        # runs in parallel beside Reviewer on risky tasks
  arbiter:
    provider: codex
    sandbox: read-only
```

| Provider | Adapter behavior | Sandboxing & isolation |
| --- | --- | --- |
| `claude` | `claude --agent <Role> --print` | Configurable `permission_mode`, `model`, `effort`, `autocompact_pct` |
| `codex` | `codex exec --ephemeral -o <artifact>` | Enforced `-s read-only` on review/security/arbiter/plan roles; `--ignore-user-config --ignore-rules`; refuses branch-local `.codex/` overrides; Builder requires explicit `danger-full-access` |
| `agy` | Antigravity CLI adapter | Enforced `--sandbox` where supported; recorded in SQLite v2 step events |
| `grok` | Grok CLI adapter | Prompt + artifact capture; provenance tagged with `RELAY_SESSION` |
| `custom` | User-defined argv list | Executable resolved strictly against absolute `PATH` directories (no relative `./` binaries) |

```mermaid
flowchart LR
    you([Owner]) --> cli[relay CLI / hub]
    you -. optional localhost UI .-> ui["Dashboard (Inbox or Workbench)"]
    ui -->|reads| api[Read API, live output, worktrees]
    ui -->|runs relay commands| cli
    cli --> route[Deterministic Routing Table]
    cli --> ledger[(SHA-256 SQLite Ledger)]
    cli --> verify[Commit-Pinned Tests, Checks, Seen-to-Fail]
    verify --> door[Proof Before a Close or Ops]
    door --> ledger
    cli --> adapters["Role Adapters: claude | codex | agy | grok | custom"]
    adapters --> report[/Markdown Verdict Report/]
    report --> cli
    api --> ledger
```

## PIPELINE

Each role writes a numbered Markdown report starting with a structured verdict header. Relay routes strictly from [`orchestrator/routing.py`](orchestrator/routing.py), never by guessing from prose.

```mermaid
flowchart TD
    brief([Your brief]) -->|size: feature or project| D[Designer]
    D --> G1{{Owner approves brief}}
    G1 -->|project, or structure changes| A[Architect]
    A --> G2{{Owner approves plan}}
    G2 --> B[Builder]
    G1 -->|feature| B
    brief -->|size: fix| B
    B --> T[[Relay runs tests, then checks]]
    T -->|fail| B
    T -->|pass| R[Reviewer]
    R -->|high finding| B
    R -->|passes, risky| Te[Tester]
    R -->|passes, not risky| P
    Te -->|fail| B
    Te -->|passes| T2[[Relay runs tests, then checks]]
    T2 -->|fail| B
    T2 -->|pass| P
    S -->|high finding| B
    P[[Relay checks the proof on the final commit]] -->|Security has not seen it| S[Security]
    S -->|secure| P
    P -->|tests fail there| B
    P -->|another review has not seen it| again[That role reviews it] --> P
    P -->|proven| X{Deploys?}
    X -->|no| done([Done on branch])
    X -->|yes| O[Ops prepares]
    O --> G3{{Owner deploys and closes}}
    G3 --> done

    R -. high, after a fix round on this plan .-> Ar{Arbiter}
    Te -. fail, after a fix round on this plan .-> Ar
    S -. findings, or high after a fix round .-> Ar
    Ar -->|move on| next2([next step])
    Ar -->|targeted round| B
    Ar -->|re-plan, on a loop| A
    Ar -->|re-plan, on a loop| D
    Ar -->|escalate, or a move on that needs you| G4{{Owner decides}}
```

This is the main path with the settings a new install gets. Hexagons are owner gates. On `risky: yes` tasks under `--auto`, **Security** runs in parallel beside **Reviewer** on the same commit (even on a different model provider).

- **Dynamic risk sizing.** After each Builder round, Relay flags risk categories matched against trusted `risk_paths` from the base branch. Reviewer or Arbiter can raise sizing mid-run; only the owner can lower it (`relay resize`).
- **Commit-pinned verification.** Relay refuses dirty worktrees, runs your test command at `HEAD`, checks test counts via JUnit XML when configured, halts if a branch altered the test command or test harness, and runs new/changed tests against `base` (*seen to fail*) in a throwaway clone.
- **No close without proof.** A task closes as completed, or goes into Ops, only when Relay's own tests passed on the exact final commit and every required review judged that commit and said what it found. Only you can close one without that, and it shows as **closed, not verified**. [What this cannot stop](docs/security.md#what-only-you-can-do)
- **Bounded loops.** The read-only **Arbiter** breaks repeated fix loops or warning verdicts and is hard-fenced by code: it can never approve past a high finding from any review, a failed test run, or into Ops/completion without your gate.

## ROLES

Prompts live in [`agents/`](agents/). Each role has a fixed verdict enum.

| Role | Responsibility | Verdicts |
| --- | --- | --- |
| [Designer](agents/designer.md) | Scopes request into a brief: what to build and why | `ready-for-builder`, `ready-for-architect`, `needs-human-input`, `recommend-no-build` |
| [Architect](agents/architect.md) | File-level implementation plan (no code edits) | `ready-for-builder`, `needs-designer`, `needs-human-input` |
| [Builder](agents/builder.md) | Writes code and tests that fail against base | `ready-for-review`, `needs-architect`, `blocked` |
| [Reviewer](agents/reviewer.md) | Audits diff against brief, plan, and risk sizing | `approved`, `approved_with_warnings`, `changes_requested`, `blocked` |
| [Tester](agents/tester.md) | Adversarial testing with reproducible commands | `pass`, `pass_with_concerns`, `fail` |
| [Security](agents/security.md) | Attacks the change locally in test scope | `secure`, `findings`, `critical-findings` |
| [Ops](agents/ops.md) | Deploy, smoke test, and rollback runbook | `deploy-ready`, `not-ready`, `needs-manual-steps` |
| [Arbiter](agents/arbiter.md) | Read-only tie-breaker on warning verdicts and loops | `move-on`, `targeted-round`, `re-plan`, `escalate` |

## GUARANTEES

What Relay enforces in code (details in [`docs/security.md`](docs/security.md)):

- **Tamper-evident ledger & receipts.** Every state transition is hash-chained in `relay.db` (`relay verify-chain`). Export auditable PR receipts with optional OpenSSH signing (`relay receipt <task> --sign`).
- **Commit-bound approvals.** `relay decide --seen` rejects stale decisions if the step, report, or branch `HEAD` moved since you read it; `relay finalize` refuses commits landed after sign-off.
- **Trusted base config.** `checks`, `risk_paths`, `practices`, and test harness definitions are always read from the pinned `base` commit, never from the untrusted feature branch.
- **Filesystem & git hardening.** Report, live-log, setup-command, and external-session reads walk directory descriptors with `O_NOFOLLOW` + `O_NONBLOCK` + `S_ISREG` checks. Worktree status skips `git status` (fail-closed) when clean/smudge/process filters are configured and passes `--ignore-submodules=all` and `core.fsmonitor=false`.
- **Provider provenance.** Every step logs its `provider`, `model`, and enforced `sandbox` in the ledger; non-Claude providers always receive `RELAY_SESSION` so agent-run commands are never misrecorded as human approvals.
- **Versioned installs & 1-step rollback.** `./setup.sh` installs each release into its own directory and switches a symlink atomically; active runs finish on the version they started with, `relay versions` lists kept versions, and `relay rollback` reverts immediately.

## REMOTE GATES

Every gate fits cleanly on a phone screen:

```bash
relay waiting                                      # tasks blocked on you
relay card <task>                                  # summary, rated findings, named choices
relay show <task> <report>                         # full report or brief
relay decide <task> <choice> --step N --gate KIND  # atomic, race-safe decision
```

Drive these away from your desk over [Claude Code Remote Control](https://code.claude.com/docs/en/remote-control) without opening a single port on your machine.

## PROTOTYPES

Time-box throwaway spikes before committing to a full chain:

```bash
relay proto start checkin --repo my-app --idea "Quick spike idea" --hours 4
relay proto done checkin
relay promote checkin --size feature --risky no
```

`relay start` refuses `proto/` branches so prototype code never leaks into production; `relay promote` carries screenshots and notes into a clean task brief.

## FILES

```text
~/Projects/.relay/
  config.yaml                 Shared providers, role models, timeouts, watchdog threshold
  registry.yaml               Registered repository aliases and paths
  relay.db                    SHA-256 hash-chained SQLite ledger (schema v2)
  tasks/<task-id>/            Brief, numbered role reports, test logs
  worktrees/                  Isolated per-task git worktrees
  logs/                       Detached run logs bound to active process records
<repo>/.relay/
  profile.yaml                Repo test command, checks, risk_paths, test_harness
  practices/*.md              Scoped engineering practices injected into role prompts
```

## NON-GOALS

- **Not autopilot.** Stops for you at design, plan, escalation, and deploy gates by design.
- **Not a code editor.** Use your editor and terminal; Relay owns verification, routing, and review state.
- **Not a sandbox for untrusted code.** Roles run with the permissions you grant their CLI. Read [`docs/security.md`](docs/security.md) before turning on `--auto`.
- **Not worth it for a 1-line typo.** Multi-role verification costs time and tokens; use it on changes that deserve a real review.
- **Single-user local tool.** macOS and Linux. Every change is tested on Linux with Python 3.11, 3.12 and 3.13; macOS is tested before a release. Windows is unsupported.

## SEE ALSO

| Document | Contents |
| --- | --- |
| [`docs/commands.md`](docs/commands.md) | Full command reference with examples |
| [`docs/dashboard.md`](docs/dashboard.md) | Inbox, 3-pane Workbench, Worktrees, and `--read-only` options |
| [`docs/profile.md`](docs/profile.md) | Test commands, checks, `risk_paths`, and `.relay/practices/` |
| [`docs/security.md`](docs/security.md) | Threat model, permissions, and approval provenance |
| [`docs/architecture.md`](docs/architecture.md) | Module boundaries, ledger design, and step lifecycle |
| [`docs/json-api.md`](docs/json-api.md) | Read API contract (`schema_version` 6) |
| [`docs/integrations.md`](docs/integrations.md) | Custom agents, git hosts, and CI |
| [`docs/troubleshooting.md`](docs/troubleshooting.md) | Error recovery and clean uninstall |
| [`docs/known-limits.md`](docs/known-limits.md) | Honest list of current limits |
| [`DEPLOYMENT.md`](DEPLOYMENT.md) | Versioned installs, upgrades, and `relay rollback` |
| [`docs/vision.md`](docs/vision.md) | What Relay does today, what will not change, and the open questions |
| [`CHANGELOG.md`](CHANGELOG.md), [`CONTRIBUTING.md`](CONTRIBUTING.md) | Release history and contributor guide |

## LICENSE

MIT. See [LICENSE](LICENSE).
