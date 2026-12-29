# Commands

Every `relay` command, with what it is for and an example. `relay --help` prints the same list in short. Commands that take a task id read the task folder `~/Projects/.relay/tasks/<task-id>/` and, with `persistence_backend: sqlite`, the ledger beside it.

## Everyday

### `relay demo`

Shows Relay at work in a throwaway project, with a script playing the roles. The engine, the commits and the test runs are real. It needs no Claude Code, account or network, leaves your projects and Relay's records alone, and removes itself.

```bash
relay demo
relay demo --dashboard        # four made-up projects, in the dashboard; Ctrl+C removes them
relay demo --keep             # keep the folder and say where it is
```

### `relay init`

Sets up a project: makes the ledger on a new install, works out the test command, writes `.relay/profile.yaml` and registers the repository. It asks before it uses a test command it guessed. Commit what it writes (`.relay/` and `.relay.yaml`), then accept the command with `relay profile <alias> --accept`: no task starts before that (`docs/profile.md`, "Setting up a repo's tests"). It ends by saying where the project stands and what to run next.

```bash
relay init
relay init ~/code/shop --alias shop --test-command "npm test"
relay init --yes              # take what it finds, ask nothing
```

### `relay new`

Writes a task's brief. `--start` also makes a branch and a checkout for it under `~/Projects/.relay/worktrees/` and starts the first role. Without `--risky` the task is taken to be risky. Relay never removes the checkout. `--start` makes nothing when the project's tests are not set up, and prints the command that fixes it.

```bash
relay new cap-title-length --repo shop --size fix --risky no \
  --goal "Titles longer than 80 characters are cut at a word." \
  --criterion "A title of 80 characters or less is unchanged." --start --auto
```

### `relay run`

Goes on from wherever the task stands, role after role, until it is finished or needs you. Starts each role with Claude Code, like `--auto`. It approves nothing.

```bash
relay run cap-title-length
```

### `relay resume`

Hands the open step to its role again, with the prompt it had, after a role ended with no report. It is the same step, not a new one and not an approval.

```bash
relay resume cap-title-length           # print the prompt
relay resume cap-title-length --auto    # start the role
```

### `relay stop`

Ends the role Relay is running on a task. The step stays open and its files stay as they are.

```bash
relay stop cap-title-length
```

### `relay dashboard`

Every project and task in your browser, on this computer only (switchable between Inbox and 3-pane Workbench views, with inline diff comments, live output tail, and Worktrees view). See [dashboard.md](dashboard.md).

```bash
relay dashboard
relay dashboard --read-only --port 8080 --no-open
```

### `relay hub`

Optional terminal coordinator banner and setup helper. Prints detected provider CLIs and task counts, launches Claude Code in Hub mode, or installs the optional `/relay-setup` interactive wizard into `~/.claude/commands/`.

```bash
relay hub --banner-only
relay hub --install-setup
relay hub --dash
```

## Running a task

### `relay start`

Starts a task from its brief, in the checkout you run it from (or the one `--worktree` names). That checkout must be on a branch of its own; `relay new --start` makes one for you. Prints the first role's prompt.

```bash
git switch -c add-max-length
relay start add-max-length --repo slugify
relay start add-max-length --repo slugify --worktree ../slugify-add-max-length --base main
relay start add-max-length --repo slugify --auto      # start the first role itself
```

It refuses a repo whose tests are not set up, and prints the command that fixes it (`docs/profile.md`, "Setting up a repo's tests"). `--deploy` is a first guess that the task deploys; the Architect's plan decides whether Ops runs.

### `relay next`

Reads the latest report's verdict, runs the project's tests when a Builder or Tester has finished, and either prints the next role's prompt, starts it (`--auto`), or stops for you with a gate card.

```bash
relay next add-max-length
relay next add-max-length --auto
```

### `relay status`

The task's history, sizing, the owner's notes, Relay's own test runs and the Arbiter's rulings. Each finished step shows how long it took from dispatch to report, with a total per phase, and a task that ran Security beside the Reviewer lists those runs.

```bash
relay status add-max-length
relay status add-max-length --json     # docs/json-api.md
```

### `relay list`

Every task across every registered repo, with its phase and status, then every registered repo with no test setup and the command that fixes each.

```bash
relay list
relay list --json
```

### `relay gate-check`

Says whether a task is waiting, and on whom: an agent, you, or nobody.

```bash
relay gate-check add-max-length
relay gate-check add-max-length --json
```

### `relay validate`

Checks a task's brief, run state and reports for errors: missing frontmatter, a verdict the phase does not have, a gap in the step numbers.

```bash
relay validate add-max-length
```

## Deciding at a gate

### `relay override`

Moves the task to a phase you name. At a gate this is your approval; `done` closes the task.

```bash
relay override add-max-length builder
relay override add-max-length done --note "Accepted; the low is for a later task."
```

### `relay send-back`

Sends the latest finished step back for another round. It is not an approval, and the count of automatic rounds for that phase starts again.

```bash
relay send-back add-max-length --note "Keep whole words when you cut."
relay send-back add-max-length --note-file note.txt
```

### `relay note`

Records a decision or a fact that every later role is given. Moves nothing.

```bash
relay note add-max-length --note "Use argparse for the command line."
```

### `relay abort`

Abandons the task. Nothing is deleted.

```bash
relay abort add-max-length
```

### `relay resize`

Changes the task's sizing either way. Only you lower one; a Reviewer or the Arbiter can only raise it. Needs a reason, and the SQLite ledger.

```bash
relay resize add-max-length --risky yes --reason "It now parses user input."
relay resize add-max-length --size fix --risky no --reason "Docs only after all."
```

## From your phone

These four commands print compact text for a phone screen. See "From your phone" in the README.

### `relay waiting`

Every task waiting on you, with why it stopped and its step.

```bash
relay waiting
```

### `relay card`

One task's gate: the report's summary line, its findings, what you are asked, and each choice by name.

```bash
relay card add-max-length
```

### `relay show`

One report, or the brief, in full, by name.

```bash
relay show add-max-length brief
relay show add-max-length 03-reviewer
```

### `relay decide`

Makes a choice from the card, but only if the task still waits at that step and that kind of gate. It runs the same command you would type (`override`, `send-back`, `abort` or `note`) and prints what was recorded.

```bash
relay decide add-max-length send-back --step 3 --gate approval --note-file note.txt
relay decide add-max-length move-to --step 3 --gate approval --to tester
```

When code was committed after you signed it off, the card offers `approve-commit`: it records your approval of the commit the card names and goes on. It needs the `--seen` value the card prints, so a commit made since then is never the one approved.

`--seen FINGERPRINT` also refuses when the step's report, its test run or the commit is not what it was when the fingerprint was taken. The dashboard sends it.

## Setting up

### `relay register`

Adds a repo to Relay's registry under an alias, and writes a `.relay.yaml` naming that alias into the repo if it has none. When the repo has no `.relay/profile.yaml`, it also looks for the likely test command and writes a draft profile that names it; it runs nothing. It ends by saying whether the repo's tests are set up, and what to do if they are not. Commit both files.

```bash
relay register ~/slugify --alias slugify
```

### `relay profile`

Checks a repo's `.relay/profile.yaml`, which tells Relay how to run its tests (`docs/profile.md`). Exits 0 only when the profile exists and has no errors.

`--accept` is the owner's yes to its test command: Relay shows the command, runs it once and records the result and the number of tests. `--no-tests` records that a repo has none on purpose. Both are refused in an agent's shell (`docs/profile.md`, "Setting up a repo's tests").

```bash
relay profile slugify
relay profile ~/slugify --json
relay profile slugify --accept
relay profile company-handbook --no-tests
```

### `relay doctor`

Says whether this machine is fit to run Relay. It checks that Python is new enough and can read XML (test results are XML), that git and Claude Code are on the PATH, that the config loads, that the live version is whole and its role files are the installed ones, that every registered repository is still there and has a test setup, that the ledger's event chain is unbroken, and that each open task still has its checkout. It changes nothing. An `ERROR` makes it exit 1; a `WARN` does not. It does not start a role or run a project's tests.

```bash
relay doctor
```

### `relay versions`

Shows which installed version the command ran on and on which Python and SQLite, the live version and the commit it came from, every version kept with its Python and SQLite version and what still uses it (a running `relay` process, or a step handed out on it in the last two hours with no report), whether the installed role files match the live version, and the ledger's version with any upgrade waiting and what holds it. Reads only.

```bash
relay versions
```

### `relay rollback`

Makes the newest kept version before the live one live again, or the kept version named: one switch of the live link, and that version's role files restored. Nothing is copied and the ledger is not touched. It refuses a version that is not kept, or one that cannot read the ledger as it is (and names the backup that version could read). Naming the live version puts its role files back without a switch. DEPLOYMENT.md, "Rollback", has the rest.

```bash
relay rollback
relay rollback 20261121T203000Z-faca3eda9e87
```

### `relay recover`

Creates and repairs the SQLite ledger. `--init` creates an empty ledger when there is none, which a new install needs once (the example config sets `persistence_backend: sqlite`). `--from-projections` compares task folders (from the files backend, or from before the ledger) with the ledger and, with `--apply`, imports them; `--decisions FILE` gives explicit choices for tasks that do not import cleanly. `--regenerate-projections` rewrites each task folder's `run.yaml` from the ledger.

```bash
relay recover --init
relay recover --from-projections
relay recover --from-projections --decisions decisions.yaml --apply
relay recover --regenerate-projections add-max-length
```

## Prototypes

### `relay proto`

A sketch to answer "is this worth building?", with no chain: `start` records a time box and prints the `proto/<name>` branch to build on, `done` marks it ready to show (it needs a screenshot in the evidence folder), and `list` shows every prototype and where it went.

```bash
relay proto start checkin --repo my-app --idea "What it is, who it is for, what wow looks like." --hours 4
relay proto done checkin
relay proto list
```

### `relay promote`

Turns a shown prototype into a real task: writes its brief, sized and with its risk set, and attaches the prototype's screenshots as its spec. The prototype's code is never merged; `relay start` refuses a `proto/` branch.

```bash
relay promote checkin --size feature --risky no
relay promote checkin --size project --risky yes --deploy --as checkin-v1
```

## Auditing a change

### `relay audit`

Lists one row per task. Filter by repo alias, a full commit ID, or activity since an ISO date or timestamp. Dates without an offset use UTC. Filters can be combined. The default output is a table.

```bash
relay audit --repo relay --since 2026-12-01 --format csv
relay audit --commit "$(git rev-parse HEAD)" --format json
relay audit --exceptions
```

The read-only SQL views are `v_change_audit`, `v_human_signoffs`, and `v_audit_exceptions`. Exceptions include overrides, logged follow-ups, and sign-offs or test results for a different commit from the last recorded checkout HEAD. The command leaves out an approval of a brief or a plan, which is not a sign-off on code; the SQL view counts it. Relay has no follow-up close event, so logged items stay open in this view. A missing commit or actor means unknown.

### `relay approve`

Records an approval of the task checkout's current commit without advancing the task. Set `RELAY_ACTOR` to name the signer. Otherwise Relay reads the Git user name and email. These values identify the recorded actor and are self-reported.

```bash
RELAY_ACTOR="Release owner" relay approve change-42
```

Run in an agent's shell (Claude Code or Codex set a variable Relay reads; `RELAY_SESSION` names any other tool), the approval also records that session, and the receipt says so. An override run there moves the task and is not an approval: it cannot stand in for `relay approve` at `finalize` or `deploy`, and the receipt lists it under "Moved on by an agent session". Like the actor, the session is self-reported.

A new commit after approval blocks closing the task or proceeding to deployment. Review the new commit and run `relay approve` again. Tasks without an earlier approval keep their existing workflow gates. The release records below need an approval of the current commit.

### `relay finalize` and `relay deploy`

Record a merge or a completed deployment after checking the task checkout against the latest approval. Supply the full commit IDs from the PR and deployment record. These commands write to the ledger. Merging, publishing, and deploying are separate operations. Timestamps record when Relay received the evidence.

```bash
relay finalize change-42 --pr-number 42 --pr-url https://github.com/org/repo/pull/42 --merge-sha "$merge_sha"
relay deploy change-42 --deployed-sha "$deployed_sha"
```

### `relay verify-chain`

Checks the SHA-256 links across all events in insertion order. A mismatch exits nonzero and identifies the first bad link. Each hash covers the event ID, task, type, phase, step, verdict, stored payload, timestamp, commit, actor, and preceding hash. The first event has a null predecessor. Keep a signed receipt separately to retain an independent record of the last hash.

```bash
relay verify-chain
```

The first writer upgrading a v1 ledger takes a backup and waits for active work to clear. The upgrade hashes existing events in order. Earlier commits and actors stay unknown unless the original record already contains them. Read-only commands never start an upgrade.

### `relay receipt`

Exports a PR Governance Receipt as `receipt.json` and `receipt.md` in a new directory. The default directory is `./relay-receipt`. The receipt contains the task's change record, sign-offs, steps, events, exceptions, and the verified ledger hash at export.

```bash
relay receipt change-42 --output-dir ./change-42
relay receipt change-42 --output-dir ./signed-42 --sign ~/.ssh/release_key --attach-git-note
ssh-keygen -Y verify -f allowed_signers -I owner -n relay-receipt -s signed-42/receipt.json.sig < signed-42/receipt.json
```

Signing produces a detached OpenSSH signature over the exact JSON bytes. Use an allowed signers file with the signer's public key. A signed Git note keeps the exact JSON text in `receipt_json` alongside the detached `signature`. The note attaches to the merge commit, or the last recorded task HEAD if no merge was recorded. It uses the local `refs/notes/relay` ref and refuses to replace an existing note.
