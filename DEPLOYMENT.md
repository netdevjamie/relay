# Deployment

## Canonical source

This repository, wherever you cloned it, is the single canonical source for
Relay. The code, role files and templates here are what should be read,
reviewed, and modified, never the copies the install keeps under
`~/Projects/.relay/`.

## How deployment works

`./setup.sh` installs this checkout as a new **version**. It runs
`orchestrator/install.py` on the system Python, which:

1. builds `~/Projects/.relay/versions/<id>/` with this checkout's
   orchestrator, role files, hooks, templates and wrapper, and a venv of its
   own (`orchestrator/.venv`, built from its own `requirements.txt`). The
   venv is made from the interpreter the live version's venv uses (by uv
   when uv made that venv), not from whatever `python3` is first on `PATH`,
   so an install keeps the Python, and so the SQLite, Relay already runs
   on. On a fresh install, or when the live interpreter does not run, it is
   the Python that ran the installer: `python3`, or the first of `python3.14`
   to `python3.11` when `python3` is older than 3.11. The install prints which:
   "`<id>` runs on Python 3.13.15 with SQLite 3.53.1 (...), built from the
   live version's interpreter.";
2. checks that the new version starts (its `db` module imports with its own
   packages and `relay.py --help` runs), and writes `VERSION.json` last, the
   mark that the folder is complete;
3. only then makes it live by switching one link, `~/Projects/.relay/current`,
   to it in one rename;
4. puts that version's role files in `~/.claude/agents`, each one whole by
   rename;
5. removes old versions past the three kept (see "Rollback").

(`RELAY_HOME` moves all of this; it defaults to `~/Projects/.relay`.) The
version id is `<UTC time>-<12 characters of the commit>`, with `-dirty` when
the checkout had uncommitted changes and `-nogit` outside git. Every install
makes a new version, even from the same commit.

`relay` on `PATH` is `~/.local/bin/relay`, a link to
`~/Projects/.relay/relay`, which is a link to `current/relay`. The wrapper
follows those links once, to a real version folder, and runs that folder's
Python and code. So:

- **A `relay` command or role already running keeps the version it started
  on**: the code it imported and the code it imports later (a `relay next
  --auto` that runs a role for an hour included), and its version's
  dependencies.
- **A role keeps calling its own version's write guard.** Each installed role
  file names the guard as `~/Projects/.relay/versions/<id>/hooks/...`, so the
  role files in `~/.claude/agents` differ from `agents/` in this repo by that
  path.
- **The next command uses the new version.**
- **Shared files stay shared.** The ledger (`relay.db`, with `-wal`, `-shm`
  and its backups), `tasks/`, `locks/`, `registry.yaml` and the config,
  `~/Projects/.relay/config.yaml`, sit beside `versions/`. No install or
  rollback copies, changes or restores them; an install only makes a config
  from `orchestrator/config.example.yaml` and an empty registry when there is
  none. (A rollback, and an install that removes an old version, read the
  ledger's version; like any read of the ledger, that updates SQLite's own
  index file `relay.db-shm`, and never what the ledger holds. When another
  SQLite has removed `relay.db-wal` and `relay.db-shm` on its last close,
  and this SQLite cannot open the ledger read-only without them, as macOS's
  own cannot, the read opens it read-write with every statement that would
  change it refused, and SQLite makes the two side files again, empty. On
  Python 3.12 and later that connection also never folds other commands'
  writes from `relay.db-wal` into `relay.db` when it closes; on 3.11 it may,
  which changes `relay.db`'s bytes but not what the ledger holds.)

An install that fails before the switch (its dependencies do not install, the
new version does not start, or it is killed) changes nothing that is live and
leaves `~/.claude/agents` alone. It says "Nothing went live", and the next
install removes the half-built folder. A second install while one runs is
refused: "Another install or rollback is under way".

`relay versions` shows which version a command ran on and on which Python
and SQLite, the live version and the commit it came from, every version kept
with its Python and SQLite and what still uses it, whether
`~/.claude/agents` holds the live version's role files, and the ledger's
version and any upgrade waiting.

**Rule: after any change to `orchestrator/*.py` (or `agents/*.md`,
`hooks/`, `templates/`, `requirements.txt` or the `relay` wrapper), re-run
`./setup.sh` before treating the change as live.** It is safe to run at any
time, with roles running in other sessions: nothing running is disturbed.

**The backend, new and upgraded.** A new install's config is a copy of
`orchestrator/config.example.yaml`, which sets `persistence_backend: sqlite`,
and `relay init` creates the ledger the first time (README), as `relay recover --init` does alone. An
install whose config has no `persistence_backend` line, such as one copied
from an older example, stays on the legacy files backend after `./setup.sh`:
Relay's own default is still `files`, and no install replaces the config. To
move such an install, add `persistence_backend: sqlite`, run
`relay recover --init`, then `relay recover --from-projections` to see what
importing its tasks would do, and the same with `--apply` to import the clean
ones (a flagged task needs `--decisions FILE`).

## The ledger's version, and the upgrade that waits

The ledger records its own version in SQLite's `user_version`. A Relay that
knows a later version upgrades the ledger the first time a command opens it
for writing: under the write lock it copies it to
`~/Projects/.relay/relay.db.backup-v{from}-{UTC time}`, checks the copy, and
applies the upgrade. It then prints one line on stderr:

```
Relay upgraded the ledger from version 0 to 1. The backup taken first is at ...
```

**The upgrade waits while anything runs that it could disturb**: a `relay`
process still running on a version other than the live one, or a step handed
out in the last two hours whose report is not written yet (any version). While
it waits, a command that writes goes on at the old ledger version when the
pending upgrade leaves the ledger readable and writable as it is (today's
upgrade, 0 to 1, changes no table and does), and is refused, with nothing
changed and the holders named, when it does not. `relay versions` says
whether an upgrade is pending and what holds it. There is no command to force
it: a step stops counting two hours after it was handed out, or as soon as its
report is written, and a process when it ends, however it ends.

Read-only commands (`relay status|list|gate-check --json`, which the board
reads, and `relay waiting`, `relay card`, `relay show`, `relay versions`)
never upgrade.

## The first install with versions: the move from the old layout

Before versions, `./setup.sh` copied the code straight into
`~/Projects/.relay/orchestrator`, and the config sat there too. The first
install with this change moves such a home to the versioned layout, safely
while old commands and roles run:

- It copies the old code into a version of its own,
  `versions/<when it was installed>-in-place/`, with the new wrapper and a
  fresh venv, so `relay rollback` can go back to it. It prints "Kept the code
  installed in place as version ...".
- Both that venv and the new version's are made from the interpreter of the
  old install's own venv (`orchestrator/.venv`), by uv when uv made it: the
  Python and SQLite the old code and every role started on it run on. So
  the move changes the code, not the interpreter, and a rollback to the
  in-place version runs the old code on the interpreter it always ran on.
- It moves the config to `~/Projects/.relay/config.yaml` and leaves a link at
  the old path, `orchestrator/config.yaml`, so both read the same file. It
  prints "Your config is now ~/Projects/.relay/config.yaml (the old path links
  to it)." If both paths already hold different files it stops before anything
  goes live: keep one and run `./setup.sh` again.
- The old files at the top of `~/Projects/.relay` (`orchestrator/*.py`, its
  `.venv`, `agents/`, `hooks/`, `templates/`) stay, so a command or role started
  on them keeps them. They are removed with the in-place version, once three
  newer versions are kept and no process runs the old code.

Each step leaves `relay` working; if the move is cut short, run `./setup.sh`
again and it finishes. Processes started on the old layout write no record, so
the ledger upgrade cannot see them: that is safe only because this change
brings no ledger upgrade of its own.

**After the move, never run `./setup.sh` from a checkout older than this
change.** It would copy old role files into `~/.claude/agents` and old code to
the top of `~/Projects/.relay`, then stop at the read-only wrapper. `relay
versions` then reports that the role files do not match, and `relay rollback
<live id>` puts them back.

## Role files and Claude Code sessions: what an install cannot version

Claude Code reads `~/.claude/agents/*.md` and finds a role by the `name:` line
in its frontmatter, so there is one file per role there, not one per version.
An install replaces Relay's role files there at the moment of the switch, each
whole, by rename, so no reader sees half a file; a rollback puts back the
rolled-back version's files. A role file the outgoing version shipped and the
incoming one does not is removed only if it is unchanged; an agent that is not
Relay's is never touched.

What that cannot do:

- A role already running keeps the text it was given when it was dispatched.
- A Claude Code session opened before the install may give the next role
  either the old or the new text. So every install ends with: "A Claude Code
  session opened before this install may give the next role the old or the
  new role text. Dispatch the next role from a new session." This is advice;
  the install does not wait on it. Whether a running session takes the new
  text is not known:
  - On 2026-10-04 roles dispatched from such a session still ran the earlier
    text. The cause was not checked.
  - Claude Code's documentation
    (https://code.claude.com/docs/en/sub-agents, read 2026-10-13) says an
    edited file in `~/.claude/agents` is picked up: "Claude Code detects the
    change within a few seconds and the next delegation uses the updated
    definition, with no restart needed", with three exceptions it lists.
  - Which of the two an install gives was not tried: trying it means writing
    under `~/.claude/agents`. It stays an open experiment
    (`docs/known-limits.md`, "Running agents").
- Relay cannot see a Claude Code session it did not start. Under `--auto` a
  role is a child of a `relay` process and is seen exactly; a role run by hand
  counts as running for two hours after its step was handed out, and not
  after.

### Copies of the role files in project folders

A project-level `.claude/agents` folder at or above the folder a session
starts in is never written by `./setup.sh`, and a role defined in it is used
in place of the one in `~/.claude/agents`. What makes a file there a Relay
role is the `name:` line in its frontmatter, not what the file is called, and
the folder is read with its sub-folders. An old copy renamed `builder-old.md`,
or moved into `.claude/agents/backup/`, still says `name: Builder` and is
still the Builder every session started there gets. This is per the same page
of the documentation, not tried here: "Claude Code scans `.claude/agents/`
and `~/.claude/agents/` recursively", and "identity comes only from the
`name` frontmatter field".

So before and after an install, look for the names, not the file names. There
are two searches. The first is for the one folder above a session started in
the workspace root, `~/Projects`:

```
grep -rliE "^name:[[:space:]]*[\"']?(designer|architect|builder|reviewer|tester|security|ops|arbiter)[\"']?[[:space:]]*$" ~/Projects/.claude/agents
```

The second is for every project-level folder under the workspace, that one
included, because each repo, and each worktree of it, can hold its own:

```
find ~/Projects -maxdepth 5 -type d -path '*/.claude/agents' -exec grep -rliE "^name:[[:space:]]*[\"']?(designer|architect|builder|reviewer|tester|security|ops|arbiter)[\"']?[[:space:]]*$" {} +
```

Expect no line from the first. A line from the second names a file that, per
the documentation and not tried here, takes a role's place for a session
started in the repo or worktree that holds it. A project's own agents under
other `name:` values are not listed and can stay.

Old role files that another repo tracks in git are in every checkout and
every worktree of that repo, so the second search lists them again in each,
and no install changes them. Taking them out, or giving them other `name:`
values, means commits in that repo: that is the owner's call there, and not
part of an install. Until it is done, start the session that dispatches Relay
roles in the workspace root, `~/Projects`, where the first search is the one
that counts.

What the two searches list is a plain file, in a plain folder, whatever it is
called and however deep, that has a line `name: Role`, quoted or not, in any
case. A file with that line in its body only is listed too, though it is no
role. What they do not list:

- a file that is a symlink, or a file in a sub-folder that is a symlink;
- anything, when the `.claude/agents` folder is itself a symlink: the first
  search then prints nothing, the same as "no line", and the second does not
  search it;
- other ways YAML can write the same name: `name : Builder`, a comment after
  the name, every key indented, the name on the next line, a folded scalar,
  a quoted key;
- for the second search, a folder more than five levels under `~/Projects`,
  or outside it.

Whether Claude Code follows such a link or reads such a line as the role's
name was not tried.

No command is known here that shows, in the installed Claude Code, which file
each role comes from. Per the same page of the documentation, and not tried
here: "Running `/agents` prints a reminder to ask Claude or edit
`.claude/agents/` and `~/.claude/agents/` directly". It opened a wizard with
a library of them only "On Claude Code v2.1.197 and earlier", and the page
does not say that the wizard named the file a role came from.
`claude --version` gave 2.1.296 on 2026-10-13. What a person can do in its
place is check 7 below, which shows less, and says what it does not show.

What a task already in flight sees when the origin rule of 2026-11-23 is
installed: nothing already routed changes. A step `relay next` routed
before the install is never read again for its origins, and a gate left
standing at such a step reads as before. Its next report, written by a
role started after the install, carries origin tags and follows the rule;
a report without them (written before the install, or by a session still
on the old role text) routes on its verdict as before. An open fix round
runs as it is; stop it with the usual commands if it is chasing findings
already on the base.

## Install checks, in order

An install no longer needs you to look in other tabs, back anything up, or
wait for roles to finish. What it still needs from you:

Before the install:

1. The first search above: expect no line.
2. The second search above. For each file it lists, the owner decides what to
   do in the repo that holds it; that is not part of this install. Until they
   are gone, start the dispatching session in `~/Projects`.
3. In the root of the checkout the install will be run from,
   `git status --short` prints nothing and `git rev-parse HEAD` prints the
   approved commit. `./setup.sh` installs the files of the folder the script
   is in, as they are on disk, whatever commit that checkout is at.

The install: `./setup.sh`, run from the root of the checkout of check 3, by
the owner, or by Ops on the owner's recorded approval. It can run at any time.

After the install:

4. `relay versions`: the live version's commit is the one
   `git rev-parse HEAD` printed in check 3, with no "uncommitted changes".
   Then, from the root of that checkout, compare it with what the live
   version installed:

   ```
   diff -rq agents ~/Projects/.relay/current/agents
   for module in orchestrator/*.py; do diff -q "$module" ~/Projects/.relay/current/orchestrator; done
   diff -rq ~/Projects/.relay/current/claude-agents ~/.claude/agents
   ```

   No line for a role file or a Python file. The last line compares the role
   files as installed (with the version's own hook path) with
   `~/.claude/agents`; an "Only in ~/.claude/agents" line for an agent that is
   not Relay's is fine. The templates and the wrapper are not compared.
5. Checks 1 and 2 again: the same answers as before.
6. The smoke. `relay list && relay doctor && relay list --json && relay versions`,
   the smoke in the profile, shows only that the installed code runs. For the
   install that brings the rating line and the role files that go with it, two
   more lines show the change:

   ```
   cd /tmp && ~/Projects/.relay/current/orchestrator/.venv/bin/python3 -B -c "import sys; sys.path.insert(0, '$HOME/Projects/.relay/current/orchestrator'); import agents; print(agents.rating_line('security')); print(repr(agents.rating_line('builder')))"
   grep -c "nothing you found is rated medium or high" ~/.claude/agents/security.md
   ```

   Expect "Rate every finding `high`, `medium` or `low`, as your agent
   definition defines them, and tag its origin `introduced`, `pre-existing` or
   `uncertain` against the base. The highest rating among your `introduced` and
   `uncertain` findings decides your verdict, except where your agent definition
   says otherwise.", then `''`, then `1`. On the code from before that install
   the first line fails with "module 'agents' has no attribute
   'rating_line'", and on the role file from before it the second prints
   `0`. The two lines print no task's prompt and open no ledger. They do not
   show which file a session gives a role: that is check 7.
7. Optional, after an install that changed role files: start a new session in
   `~/Projects` and ask it two things.
    - To list the eight roles with the description it holds for each. Each
      is, word for word, the `description:` line of that role's file in
      `agents/`. This shows a copy whose description differs, and not a copy
      with the same description and other text.
    - To dispatch Security and ask it to quote its cap sentence. "nothing you
      found is rated medium or high" is the new text, "you found nothing to
      fix" the old. This shows the text one role was given, not the other
      seven. It was not tried.

    Neither shows which file a role comes from, and neither is a full check
    of what the searches miss. Dispatch the next role from that session.

## Rollback

```
relay rollback            # back to the newest kept version before the live one
relay rollback <id>       # to a kept version by its id (relay versions lists them)
```

A rollback is one switch of the `current` link, by rename, plus the
rolled-back version's role files put back in `~/.claude/agents`. Nothing is
copied, no version folder changes, and the ledger, `tasks/`, `locks/`,
`registry.yaml` and the config are not touched. A command or role running on
the version you roll away from finishes on it; the next command runs the
rolled-back version. `relay rollback <live id>` puts the live version's role
files back without switching, for example when `relay versions` reports they
do not match.

If the live version's own code will not start, run the same command with any
kept version's wrapper: `~/Projects/.relay/versions/<id>/relay rollback <id>`.
The in-place version's code has no `rollback`, so you roll forward from it the
same way, with a newer kept version's wrapper.

**Refused rollbacks.** A version that is not kept is refused. So is a version
that cannot read the ledger as it is now (after a later upgrade that changes
the tables): the ledger is untouched and the message names the newest backup
that version could read. Restoring a backup is your call, never part of a
rollback, because it loses everything Relay recorded since.

**Never restore `relay.db` or `tasks/`**, and never `locks/`, the config or
`registry.yaml`: neither an install nor a rollback changes them.

**What is kept.** Three versions: the live one and the two before it. Each
install removes older ones, oldest first, never the live one and never one a
running `relay` process or a step handed out on it in the last two hours
still uses (it says "Kept ...: in use by ..." and a later install removes it
once it is free). When Relay cannot tell what is in use, it removes nothing
that time. Ledger backups are never removed.

What a rollback does not put back or undo:

- The merge on `main`. That is a `git revert` there, and rolling back the
  install does not need it.
- Reports that roles wrote under the new text.
- A role file you changed by hand that the rolled-back version does not ship:
  it is left and named.
- A task stopped at a gate that Relay's check of a report made (a failed
  check, or a low marked "fix now"). Code from before the checks works a
  gate out from the verdict alone, so to it that task reads `ready` and
  `relay next` moves it on. Before rolling back, settle each such gate
  with `relay send-back` or `relay override`.
- The test setups the owner accepted, kept in `registry.yaml` under
  `test_setups`. Code from before them leaves them in the file and does not
  read them, so it starts a task in a repo with no test setup.
- A repo whose `.relay/profile.yaml` holds `test_files` or
  `known_flaws_doc`. Code from before the checks reads either as an
  unknown key, which is an error in the profile. Take both lines out of
  such a profile before rolling back.
- A task whose history holds an Arbiter step. Code from before the
  Arbiter does not know the `arbiter` phase, and it checks every step of
  a task's history on every save, so it refuses every save of that task,
  an abort included. Close such a task before rolling back, or reinstall.
- A report Relay routed on its introduced findings alone (since
  2026-11-23: its blocking findings were all tagged `pre-existing`). Code
  from before reads no `routed_as`: it routes such a step on the role's
  own verdict, so a task whose rerouted Tester `fail` was followed by
  Security is sent back to the Tester, and an Arbiter open on a rerouted
  report reads it as a loop. It reads the rated table's fifth column as an
  unreadable row ("Not rated" on the card), and it reads only `items` of
  Relay's `follow_ups_logged` records, which Relay leaves empty, so the
  recorded findings show nowhere rather than as the owner's. Finish or
  override such tasks before rolling back.

What the searches found and what they miss is recorded in
`docs/known-limits.md` under "Running agents".

## Why this file exists

Once, the installed `relay.py` drifted from this repository: a whole
subsystem existed only in the deployed copy and was never committed here,
and it took a reconciliation to bring it back. `./setup.sh` already did the
right thing; it just was not run consistently, and edits were made in the
install. This file is the rule that keeps that from happening again.

## What NOT to do

Never hand-edit any file under `~/Projects/.relay/versions/` (or anywhere
under `~/Projects/.relay/` apart from the config and the registry). Any Relay
behavior change belongs in this repository, deployed via `./setup.sh`.
