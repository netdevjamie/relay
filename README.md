<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="docs/brand/relay-lockup-dark.svg">
    <source media="(prefers-color-scheme: light)" srcset="docs/brand/relay-lockup-light.svg">
    <img alt="Relay" src="docs/brand/relay-lockup-light.svg" height="64">
  </picture>
</p>

[![tests](https://github.com/netdevjamie/relay/actions/workflows/test.yml/badge.svg)](https://github.com/netdevjamie/relay/actions/workflows/test.yml)
[![license: MIT](https://img.shields.io/badge/license-MIT-blue.svg)](LICENSE)
[![python: 3.11+](https://img.shields.io/badge/python-3.11%2B-blue.svg)](https://www.python.org/downloads/)

**Relay runs coding agents through a build, a review and your own tests, and stops when a decision is yours.**

An agent that says "done, all tests pass" is making a claim. Relay checks it. It takes a task from role to role (Builder, Reviewer, and more when the work calls for them), runs your tests itself at the commit after each build, sends failures back, and keeps a record of who said what and what was true. You see every project on one page and answer the questions that need you.

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/images/overview-dark.png">
  <img alt="The Relay dashboard: five tasks waiting for a decision, each with its question and the steps it went through" src="docs/images/overview-light.png">
</picture>

It runs on your computer, on top of [Claude Code](https://code.claude.com/docs/en/overview). There is no service and no account of its own.

## See it work first

You need macOS or Linux, git, and Python 3.11 or newer. Setup downloads one Python package (PyYAML) from PyPI.

```bash
git clone https://github.com/netdevjamie/relay.git
cd relay
./setup.sh
relay demo
```

`./setup.sh` puts Relay in `~/Projects/.relay` (its config is `~/Projects/.relay/config.yaml`), the role prompts in `~/.claude/agents`, and the `relay` command in `~/.local/bin`. `relay versions` shows what is installed.

If `relay` is not found, run `export PATH="$HOME/.local/bin:$PATH"` and add it to your shell's profile.

The demo needs no Claude Code, no account and no network, and takes under a minute. A script plays the roles in a throwaway project. The rest is real: Relay's engine, the git commits and the test runs. The scripted Builder commits a bug and says it is finished. Relay runs the tests, catches it, and sends it back.

`relay demo --dashboard` fills four made-up projects and opens the dashboard on them. Nothing it does touches your own projects or Relay's records, and Ctrl+C removes it.

## Your first task

You need Claude Code installed and signed in.

```bash
cd ~/code/my-project
relay init                          # finds your test command, registers the project
git add .relay.yaml .relay && git commit -m "Set up Relay"

relay new cap-title-length --repo my-project --size fix --risky no \
  --goal "Titles longer than 80 characters are cut at a word." \
  --criterion "A title of 80 characters or less is unchanged." \
  --start --auto

relay dashboard
```

`relay new` writes the brief, makes a branch in a checkout of its own beside your work, and starts the first role. `relay run cap-title-length` then goes on, role after role, until the task is finished or needs you. The dashboard does all of this with buttons.

When it is done the work is on a branch in your repository. Relay does not push it, merge it or deploy it.

**Before `--auto`, know this:** it starts Claude Code with permission prompts turned off, as you, on your computer. [Running roles automatically](#running-roles-automatically) says what that means and how to narrow it. Without `--auto`, Relay prints each prompt and you run it in a session of your own.

## How a task runs

```mermaid
flowchart TD
    brief([Your brief]) -->|size: fix| B[Builder]
    brief -->|size: feature or project| D[Designer]
    D --> G1{{You approve the brief}}
    G1 -->|project, or the structure changes| A[Architect]
    G1 -->|feature| B
    A --> G2{{You approve the plan}}
    G2 --> B
    B --> T[[Relay runs the tests]]
    T -->|fail| B
    T -->|pass| R[Reviewer]
    R -->|changes requested| B
    R -->|approved, risky| Te[Tester]
    R -->|approved, not risky| X{Deploys?}
    Te -->|fail| B
    Te -->|pass| T2[[Relay runs the tests]]
    T2 -->|fail| B
    T2 -->|pass| S[Security]
    S -->|critical findings| B
    S -->|secure| X
    X -->|yes| O[Ops]
    X -->|no| done([Done])
    O --> G3{{You run the deploy}}
    G3 --> done

    R -. a high after 1 fix round .-> Ar{Arbiter}
    Te -. a fail after 1 fix round .-> Ar
    S -. findings, or critical after 1 fix round .-> Ar
    Ar -->|move on| next2([the next step])
    Ar -->|targeted round| B
    Ar -->|re-plan| A
    Ar -->|re-plan| D
    Ar -->|escalate| G4{{You decide}}
```

Hexagons are your gates. The diagram leaves out the rarer stops: a role that asks for you, a verdict Relay can't read, the limit on rounds nobody chose, a role that runs past its time limit, and the backstops on the Arbiter below.

- **The brief sizes the chain.** A short header in the brief gives `size`, `risky` and `deploy`. A `fix` goes straight to the Builder and ends at the Reviewer. A `feature` starts with the Designer and calls the Architect only when the structure changes. A `project` always gets both. `risky: yes` (auth, input handling, money, production data) adds the Tester and Security. `deploy: yes` adds Ops. A brief Relay can't read gets the full chain.
- **The sizing can grow.** After each Builder round Relay lists which risk categories the changed paths look like they touch: a hint from file names, never a rule. The Reviewer judges the diff against the sizing and may raise it, which takes effect at once; on a `risky: no` task whose hint matched, it must answer raise or keep, with a reason. The Arbiter may raise it too. Only you lower a sizing, with `relay resize`.
- **Relay runs the tests.** After each Builder step and each Tester pass, Relay runs the project's test command in the task's checkout, at its commit, and records the result. It refuses a checkout with uncommitted changes. A failing run goes back to the Builder whatever the role said. A passing run stops for you when the branch changed the test command or a file the tests run on (the harness), or when fewer tests ran than before. (Relay counts tests from the JUnit file `test_report` names. `relay init` sets one up for pytest. Without one it can say that the tests passed and not how many ran.) When the branch added or changed tests, Relay also runs them over the base's code and records which of them failed there ("seen to fail"), so a test that could never fail shows up on the gate.
- **The Arbiter decides Security's findings and the long loops.** Security findings, and a high-rated finding that is still there after one automatic fix round on the same plan, go to the Arbiter: a read-only role that reads the whole loop with fresh eyes and rules move on, a targeted round, a re-plan, or escalate to you. A pass with warnings from the Reviewer or the Tester goes on, with the warnings in the next role's reading. `arbiter_on_warnings` and `review_loops_before_arbiter` in Relay's config change both. Relay acts only on the ruling in its report's header, and code fences it: a move on stops for you while Security has reported a high since the latest build or Relay's latest test run did not pass, and before it would close the task or reach Ops; a second re-plan stops for you; a ruling Relay can't act on exactly stops and moves nothing.
- **Every step is a file.** Each role writes a numbered Markdown report that starts with its verdict. Relay routes on that verdict from a fixed table ([`orchestrator/routing.py`](orchestrator/routing.py)), not on a reading of the prose.
- **You decide at the gates.** Relay stops for you after the Designer's brief, after the Architect's plan, when the Arbiter escalates, and before anything deploys. You approve, send it back with a note, move it to another phase, or abort. Notes go to every later role.
- **Nothing ships on its own.** Ops prepares the deploy, the smoke test and the rollback. You run the deploy.

## The roles

Each role is a short prompt in [`agents/`](agents/) with a fixed list of verdicts.

| Role | Job | Verdicts |
| --- | --- | --- |
| [Designer](agents/designer.md) | Turns your request into a brief: what to build and why | `ready-for-builder`, `ready-for-architect`, `needs-human-input`, `recommend-no-build` |
| [Architect](agents/architect.md) | Writes a file-level plan. Writes no code | `ready-for-builder`, `needs-designer`, `needs-human-input` |
| [Builder](agents/builder.md) | Writes the code and tests that fail without the change | `ready-for-review`, `needs-architect`, `blocked` |
| [Reviewer](agents/reviewer.md) | Reviews the change against the brief and the plan; judges the sizing | `approved`, `approved_with_warnings`, `changes_requested`, `blocked` |
| [Tester](agents/tester.md) | Tries to break the change and records the exact commands | `pass`, `pass_with_concerns`, `fail` |
| [Security](agents/security.md) | Attacks the change in a local or test environment | `secure`, `findings`, `critical-findings` |
| [Ops](agents/ops.md) | Checks the change is safe to ship and writes the deploy, smoke test and rollback | `deploy-ready`, `not-ready`, `needs-manual-steps` |
| [Arbiter](agents/arbiter.md) | Reads a warning verdict or a long loop and rules what happens next. Read-only | `move-on`, `targeted-round`, `re-plan`, `escalate` |

A legacy `pentest` phase still loads from old tasks; nothing routes into it.

## Running roles automatically

With `--auto` or `relay run`, and from the dashboard, Relay starts each role itself with `claude --agent <Role> --print <prompt>`. What each role runs with is Relay's own config, `~/Projects/.relay/config.yaml`, which every installed version shares (every setting is shown in [`orchestrator/config.example.yaml`](orchestrator/config.example.yaml)). A repo's profile cannot set any of it, so a task's branch cannot change how its own roles run.

- **Permission mode.** Every role's call says `--permission-mode bypassPermissions`, because a permission prompt under `--print` cannot be answered from anywhere. The roles that only write reports (Designer, Architect, Reviewer, Security, Ops, Arbiter) keep Bash, to run tests and git; the hook in their role files fences only Write, so under bypass only the role files' words keep them read-only through the shell. Change one role's mode under `roles:`, for example `roles: {ops: {permission_mode: dontAsk}}`; a mode Claude Code does not accept is warned about and the default is used.
- **Security beside the Reviewer.** On a risky task, `--auto` starts Security with the Reviewer on the Builder's commit. A Reviewer pass makes Security's report the next step; a Security pass is not repeated after the Tester unless the branch has moved. `parallel_gates: false` turns it off.
- **Time limit.** A role still running after `agent_timeout_seconds` (7200, two hours; per role, `roles.<role>.timeout_seconds`) is stopped with every process in its group, and Relay prints how long it ran and which setting to raise. The task stops for you with the choices start it again, move it to a phase, or abort. Nothing the stopped role left is routed on.
- **Model and effort.** `model:` and `effort:` apply to every role; `roles.<role>.model` and `roles.<role>.effort` override them for one role. Unset means Claude Code's own default.

Without `--auto`, Relay prints the prompt and you run the role in a session of your own, with that session's permissions, model and effort, and no time limit.

## From your phone

Every gate fits on a phone screen. When Relay stops for you, `relay card <task>` prints the gate: the report's summary line, its findings by rating, what you are asked, and each choice by name with what it does.

| Command | What it does |
| --- | --- |
| `relay waiting` | Lists every task waiting on you, with why it stopped |
| `relay card <task>` | Prints that task's gate: the report's summary, its findings, and each choice in words |
| `relay show <task> <report>` | Prints one report, or the brief, in full |
| `relay decide <task> <choice> --step N --gate KIND` | Makes the choice, but only if the task still waits at that step and gate |

To use these away from your desk, turn on [Remote Control](https://code.claude.com/docs/en/remote-control) for the Claude Code session that drives Relay, and turn on push notifications in `/config`. The phone talks to that session, and your computer opens no port; nothing reaches the phone while the computer sleeps. `relay decide` runs the same commands you'd type at the keyboard, so the ledger records the same events either way, and two decides on one gate at the same moment cannot both apply.

## Prototypes

When the question is "is this worth building at all?", sketch it first instead of running the chain:

```bash
relay proto start checkin --repo my-app --idea "What it is, who it's for, what wow looks like." --hours 4
# build on the proto/checkin branch, save screenshots in the evidence folder
relay proto done checkin
relay promote checkin --size feature --risky no
```

Relay records a time box of at most 8 hours, prints the `proto/` branch to build on, and tells the session to use demo data only and never touch production; nothing enforces those last two. Its code is never merged: `relay start` refuses a `proto/` branch. `relay promote` writes the brief for the real task and attaches the prototype's screenshots as its spec.

## What a run costs

No figure has been measured yet, so this section gives none. What drives the cost of a task, in tokens and time:

- **How many roles run.** The sizing decides it: a `fix` runs the Builder and the Reviewer; a `feature` adds the Designer, and the Architect when the structure changes; `risky: yes` adds the Tester and Security; `deploy: yes` adds Ops. A raise mid-run adds roles.
- **How many rounds.** Each send-back or high-rated finding is another Builder step and another review. Each warning verdict and each long loop is an Arbiter step.
- **What each role reads.** Every role reads the brief and the latest report of each role that has run; the Arbiter reads the whole loop. Long reports make every later step cost more.
- **Model and effort.** Under `--auto`, `model` and `effort` in Relay's config (per role under `roles:`) choose them; by hand, the session you paste into does.

Relay's own test runs cost no tokens: they run your test command on your machine.

## What Relay is not

- **Not autopilot.** It stops for you on purpose, and nothing deploys unless you run it.
- **Not a sandbox, and not access control.** Roles run with the permissions they are given, and Relay cannot prove who made a decision. [`docs/security.md`](docs/security.md) says exactly what it does and does not protect.
- **Not a general agent framework.** The roles and the routing are fixed. You can edit the prompts, but the shape of the chain is the point.
- **Not for a one-line change you could make yourself.** Extra roles cost time and tokens. Use it on work you would want a second look at.
- **Not finished.** It is for one person on one computer. What is missing or known to be wrong is in [`docs/known-limits.md`](docs/known-limits.md).

## Documentation

| | |
| --- | --- |
| [Dashboard](docs/dashboard.md) | What each page and state means |
| [Commands](docs/commands.md) | Every `relay` command, with an example |
| [Project profile](docs/profile.md) | Your test command, your own checks, and practices given to the roles |
| [Troubleshooting](docs/troubleshooting.md) | What a message means and what to do; how to take Relay out |
| [Install, upgrade, roll back](DEPLOYMENT.md) | Run `./setup.sh` again to upgrade; `relay rollback` goes back |
| [Security](docs/security.md) | What runs with what rights, and what an approval proves |
| [Architecture](docs/architecture.md) | How the pieces fit |
| [Integrations](docs/integrations.md) | Other agents, git hosts, CI, and building on Relay |
| [JSON API](docs/json-api.md) | Reading Relay's state from a program |
| [Known limits](docs/known-limits.md) | What is missing or wrong today |
| [Changelog](CHANGELOG.md), [Contributing](CONTRIBUTING.md) | |

## What it runs on

The tests run in CI on Linux and macOS with Python 3.11, 3.12 and 3.13. Windows is not supported; WSL has not been tried.

## License

MIT. See [LICENSE](LICENSE).
