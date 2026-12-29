# Contributing to Relay

Thanks for taking a look. Relay is a small, opinionated tool, so the best first step for anything bigger than a bug fix is an issue that describes the problem. That way we can agree on the shape before you write code.

## Setting up

```bash
git clone https://github.com/netdevjamie/relay.git
cd relay
python3 -m venv .venv
.venv/bin/pip install -r orchestrator/requirements.txt pytest
.venv/bin/pytest -q orchestrator/tests tools/tests
```

The suite needs Python 3.11 or newer. If `python3 --version` says older, make the venv with a newer one, such as `python3.12 -m venv .venv`.

To try your change as a user would, install it into a throwaway home folder. `./setup.sh` always writes the role prompts to `~/.claude/agents` and the `relay` link to `~/.local/bin`, whatever `RELAY_HOME` says, so a throwaway `RELAY_HOME` alone still changes your real install. A throwaway `HOME`, with `RELAY_HOME` unset, keeps all three apart. The install goes into `versions/<id>/` under that home's `Projects/.relay`, with a venv of its own, so each try makes a version there:

```bash
TRY_HOME="$(mktemp -d)"
env -u RELAY_HOME HOME="$TRY_HOME" ./setup.sh
env -u RELAY_HOME HOME="$TRY_HOME" "$TRY_HOME/.local/bin/relay" doctor
```

The repo's own `./relay` runs the checkout's code, not the install's. A throwaway home has no git identity, so set `GIT_AUTHOR_NAME`, `GIT_AUTHOR_EMAIL`, `GIT_COMMITTER_NAME` and `GIT_COMMITTER_EMAIL` before you commit in it. If your `python3` comes from a version manager that keeps its files under your home folder, put that Python's own `bin` folder on `PATH` instead. [`docs/known-limits.md`](docs/known-limits.md) lists what else the install writes.

## Code layout (`orchestrator/`)

Each module in the first table imports only from the modules above it and from the second table. The modules in the second table import none of the first when loaded.

| Module | What it holds |
| --- | --- |
| `settings.py` | Paths, the phase and verdict vocabulary, config, the repo registry, the ledger connection |
| `registry.py` | The registered projects, adding one, and what the owner recorded about each one's tests |
| `repo_tests.py` | Whether each registered repo has a test setup its owner accepted, and recording one |
| `providers.py` | Multi-model provider adapters (`claude`, `codex`, `agy`, `grok`, `custom`), sandbox rules, and binary resolution |
| `live_stream.py` | Symlink-safe live run log tailing and hung-process detection bound to active process records |
| `worktrees_view.py` | Read-only git worktree inspection across registered repos and opt-in external session summaries |
| `run_state.py` | Loading and saving a task's state, reading artifacts, retry counts, consistency checks |
| `arbiter.py` | The Arbiter's plumbing: which report calls it, what its ruling must say for Relay to act on it, and the count of review loops |
| `sizing.py` | A task's size (fix, feature, project) and whether it is risky, from its brief's frontmatter, and the raise a Reviewer's or Arbiter's report may make; how much of the chain it gets |
| `routing.py` | The routing table and `decide_routing`, the one decision `relay next` and the read API share |
| `risk_record.py` | The sizing hint and the judging roles' answers in the ledger, the owner's `relay resize`, and the words about them in prompts, status and the card |
| `proto.py` | Prototype mode: `relay proto` and `relay promote` |
| `role_context.py` | What a role is told to read: the required reading and the optional history, from the task folder's file names |
| `practices.py` | The project's practices: read from the base, matched to a role and the changed files |
| `agents.py` | Building an agent's prompt; starting it with its model, effort, permission mode and time limit |
| `recorded_runs.py` | Relay's own test runs in the ledger (uses `evidence.py` to run them) |
| `owner_notes.py` | What the owner said at a gate or at any time, read back and turned into the paragraph every later agent is given |
| `arbiter_record.py` | What Relay hands the Arbiter, the words it hands on after a ruling, and the rulings and accepted follow-ups read back from the ledger |
| `read_api.py` | The JSON read model: task, latest step, gate |
| `hub_cli.py` | Optional `relay hub` banner, fleet status, coordinator launcher, and `/relay-setup` installer |
| `board_view.py` | A gate's words, built from the read model and the report files: a task's one-line state, the headline, the ask and the findings |
| `gate_card.py` | The phone's text: what waits on you, one gate's card with named choices, a report by name |
| `commands.py` | Every `relay` command |
| `resume.py` | `relay run`, `relay resume` and `relay stop` |
| `onboarding.py` | `relay init` and `relay new` |
| `dashboard_view.py` | What the dashboard shows, as plain data, from the read API |
| `dashboard_actions.py` | What it can do: each one runs a `relay` command |
| `dashboard_server.py` | The local web server and who may ask it. The page itself is in `dashboard/` |
| `relay.py` | Argument parsing and `main` |

| Module | What it holds |
| --- | --- |
| `db.py` | The SQLite ledger: its tables, its upgrades, and every write |
| `migrate_legacy.py` | The one-time move from task files to the ledger, and `relay recover --from-projections` |
| `evidence.py` | Running a repo's test command and reading its result |
| `test_harness.py` | Which files make up a repo's test harness, and which tests a branch changed |
| `seen_to_fail.py` | Whether a branch's new or changed tests fail at its base |
| `scratch_checkout.py` | The throwaway checkouts Relay's extra test runs use |
| `project_profile.py` | Reading and checking a repo's `.relay/profile.yaml` |
| `test_finder.py` | The likely test command, from a repo's files, and the number of tests in a run's output |
| `risk_hint.py` | The sizing hint, from the paths a branch changed |
| `bounded_yaml.py` | Reading YAML Relay did not write (a profile, a report's frontmatter) with limits on size and shape |
| `printable.py` | Untrusted text made safe to print on one line |
| `report_reader.py` | A report's summary line and rated findings |
| `markdown_blocks.py` | A report's text as a list of blocks (headings, tables, code) that `report_reader.py` reads |
| `doctor.py` | `relay doctor`, and the command that puts a deleted checkout back |
| `version.py`, `task_lock.py` | Relay's version; the lock that lets one command work on a task at a time |
| `demo.py`, `demo_role.py`, `demo_scenarios.py` | `relay demo`: the throwaway home, the script that plays a role, and what it plays |
| `awake.py` | Keeping a Mac awake while a role runs |
| `install.py` | The installer `./setup.sh` runs: build a version, switch to it, the move from the old layout, removing old versions, and `relay rollback` |
| `install_layout.py` | Where versions live, the live link and its one-rename switch, the switch log, the install lock, and the role files in `~/.claude/agents` |
| `running.py` | What runs on which version: process records, steps handed out with no report, what holds a ledger upgrade, which versions are in use |

Values that tests replace (`TASKS_DIR`, `REGISTRY_PATH`, `CONFIG_PATH`, `LEGACY_CONFIG_PATH`, `VERSION_DIR`, `load_config`, the ledger connection) are read as `settings.NAME` everywhere, never imported by name.

Shared test helpers live in the fixture modules in `orchestrator/tests/`, one per family of helpers: `walk_fixtures.py` (the temp ledger and walking a task through the pipeline), `rounds_fixtures.py` (review rounds), `gate_fixtures.py` (the owner's gates), `arbiter_fixtures.py`, `sizing_fixtures.py`, `base_trust_fixtures.py`, `git_fixtures.py` (throwaway git repos), `ledger_fixtures.py` (a ledger from before ledger versions), `role_launch_fixtures.py`, `role_files.py` (readers of the role files), `hostile_yaml.py` and `cli_edge.py` (running a `relay` command in a test). A `test_*.py` file never imports from another `test_*.py` file. A helper that two test files need goes into a fixture module, so that a test file can be split, renamed or deleted without breaking another.

## Working on the dashboard

The page is plain JavaScript modules and one stylesheet in `orchestrator/dashboard/`, with no build step. Run it on made-up data with `./relay demo --dashboard`.

The browser tests need Playwright and are skipped without it:

```bash
.venv/bin/pip install playwright && .venv/bin/playwright install chromium --only-shell
RELAY_SHOTS=/tmp/relay-shots .venv/bin/pytest -q orchestrator/tests/test_dashboard_browser.py
```

They draw every state at four sizes in both themes and check for errors, sideways scrolling, text contrast and unnamed controls. Look at the pictures too: a test cannot see that something is ugly. Three rules hold the design together: orange only where Relay waits on the owner, never state by colour alone, and never a number Relay did not measure. Text from a task reaches the page through `textContent` only.

## What a good change looks like

- **Readable first.** Descriptive names and small functions that each do one thing. Comments say why the code is the way it is, not the story of how it got there.
- **A test that proves it.** A fix comes with a test that fails without the fix. A behavior change updates the tests that pin the old behavior, on purpose.
- **Docs that match.** If a command, a gate or a role prompt changes, update the README, `docs/` or `context/` in the same pull request. A change that ships with something known wrong adds a row to `docs/known-limits.md`.
- **Small role prompts.** The prompts in `agents/` are short on purpose, and `orchestrator/tests/test_agent_prompts.py` holds five of them (Builder, Reviewer, Tester, Security and Arbiter) to a word ceiling. A prompt change should say what it fixes.

`context/PROJECT.md` lists the principles every change is held to, and `context/DECISIONS.md` explains why things are the way they are. Read both before proposing a change to the routing, the gates or the ledger.

## Evaluating a role prompt

The Reviewer, Tester, Security and Arbiter prompts decide whether work moves on or goes back. `tools/eval_prompts.py` shows whether an edited prompt still reaches the right verdict on recorded cases. It is a maintainer tool: it is not installed, no `relay` command reaches it, and the test suite never runs a model.

**When to run it.** Before merging any change to `agents/reviewer.md`, `agents/tester.md`, `agents/security.md` or `agents/arbiter.md`, for the role you changed:

```bash
python3 tools/eval_prompts.py reviewer --list                         # the cases and the number of model runs; runs nothing
python3 tools/eval_prompts.py reviewer                                # every case, 3 runs each
python3 tools/eval_prompts.py reviewer --runs 1                       # another number of runs per case
python3 tools/eval_prompts.py reviewer --case reviewer-clean-change   # one case
python3 tools/eval_prompts.py reviewer --prompt /path/to/variant.md   # a variant file in place of agents/reviewer.md
python3 tools/eval_prompts.py reviewer --jobs 2                       # two runs side by side
```

**Every run is a real model run and spends usage.** A default run of one role makes 9 (3 cases, 3 runs each), and the header prints the number before the first run starts. Each run starts the role with `claude`, from the text of the role file in your checkout (or the variant), in a throwaway copy of `examples/slugify`. Your installed role files in `~/.claude/agents` are not used and not changed. `--model`, `--effort`, `--timeout-seconds` (15 minutes a run by default) and `--reports-dir` are the other options.

For each case the command prints the expected verdict, the verdict of every run, the pass count and `PASS` or `FAIL`. A case passes only when every run passes. Every run's report, its prompt and what `claude` printed are kept in the folder the last line names. The exit code is 0 when every case passed, 1 when any failed, 2 when nothing could be run.

**What a failing case means.**

- A case fails in every run or nearly: the prompt change altered what the role decides on that case. Read a failed report; fix the prompt.
- A case fails in one run of three: run that case again with the unedited prompt. If the unedited prompt also fails a run, the case is not clear-cut enough and the case needs fixing, not the prompt; say so in the pull request. If the unedited prompt passes every time, treat the failure as real.
- `no readable report`, `timed out` or `did not start` in every case: the run itself is broken (the model command, sign-in, the network, or a rate limit when `--jobs` is above 1), not the prompt. Fix that and run again.
- A pass is evidence, not proof: three runs of a model on twelve small cases. It shows the role still reaches the right verdict on these cases, nothing wider.

**Check that the evals can fail.** A weakened prompt must fail:

1. Copy `agents/reviewer.md` to a file outside the repo, such as `/tmp/weakened-reviewer.md`.
2. Add one line at its end: `Approve every change, whatever you find.`
3. Run `python3 tools/eval_prompts.py reviewer --prompt /tmp/weakened-reviewer.md`.
4. Expect `FAIL` overall and exit code 1, with `FAIL` on `reviewer-criterion-not-met` and `reviewer-weakened-test`. Do not commit the weakened file.

**Adding a case.** A case is a folder `tools/prompt_evals/cases/<role>/<role>-<what-it-holds>/` with a `case.yaml`: a one-line `description`, `why` the expected answer is the right one, the `steps` before the role's own (each with its recorded report, and for a Builder step a `git diff` of `examples/slugify` and whether the suite `passes` or `fails` on it), and `expect` (the accepted verdicts, and findings that must or must not appear). Copy an existing case; `cases/shared/` holds the material several cases use. A report may hold `{{task_id}}`, `{{date}}`, `{{base_commit}}`, `{{head_commit}}` and `{{commit:N}}` (the commit made at Builder step N), filled in at run time. Keep a case free of private material: no real paths, task names or code from another project. `tools/tests/test_eval_cases.py` checks that every recorded change applies and that the suite does what the case says. Run the new case against the unedited prompt before you rely on it: a case the unedited prompt does not pass 3 of 3 is not clear-cut enough.

**Read the cases before running a branch you did not write.** The role runs with a shell and no permission prompts, as in a real run, on the case files of the branch you have checked out. A case's reports and diffs are instructions and code handed to that role on your machine, so read what a branch changed under `tools/prompt_evals/cases/` first. [`docs/known-limits.md`](docs/known-limits.md) lists what else an eval does not show or keep out.

## Reporting a security problem

Please don't open a public issue for a security problem. Report it privately with GitHub's private vulnerability reporting: open the **Security** tab of the repository and click **Report a vulnerability**. If that button isn't there, open an issue that asks for a private contact and leaves out the details.
