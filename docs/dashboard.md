# The dashboard

```bash
relay dashboard               # your projects
relay demo --dashboard        # made-up ones, to look around in
```

It opens in your browser and shows every project and task Relay knows. It needs no account, no build step and no network: the server is part of Relay, listens on `127.0.0.1` only, and stops with Ctrl+C. Roles that are running go on without it.

![One task waiting for a decision: the question, the finding behind it, and what each answer does](images/decision-light.png)

## What the pages are for

| Page | What it answers |
| --- | --- |
| **Tasks** | What needs you, what is stuck and why, what is running (with a `Possibly hung` badge if a bound live log goes silent past `stale_output_minutes`), what closed. Search, and filter by project or state |
| **Needs you** | Only the decisions, longest wait first |
| **A task** | The question and every answer with what it does; what each role said beside what Relay saw for itself; per-step provider/model/sandbox badges, live run output tail, inline diff line comments (`+` on any diff line) with trusted risk badges, findings, test runs with their commits, the brief, and the full record |
| **Projects** | Every registered repository. Add one here |
| **Worktrees** | Every git worktree across registered repos (branch, dirty count or `status unavailable` when git filters are configured, linked Relay task, safe per-worktree remove command for clean closed worktrees), plus opt-in local Claude Code sessions when `show_external_sessions: true` |
| **Activity** | What happened across all of them, by day. Each line is marked *Said by a role*, *Seen by Relay* or *Decided* |
| **System** | The checks of `relay doctor`, the installed version, what can be rolled back to, and the settings in use beside their defaults |

Toggle **View: Inbox** / **View: Workbench** in the top bar at any time to switch between the classic single-column view and a 3-pane layout with a filterable task rail and sticky decision bar. Orange means one thing: it is waiting on you.

## The states of a task

| State | What Relay knows |
| --- | --- |
| Needs you | It stopped at a decision |
| Working | A Relay process on this computer is running the role now |
| Handed out | The prompt was given out. Relay did not start the role, so it cannot see whether anyone is working |
| Report in | The role has written its report; run the task to go on |
| Stopped | The role ended with no report, or the task's checkout is gone. The page says which, and how to go on |
| Quiet | Handed out more than two hours ago, and nothing since |
| Done, Abandoned | Closed |

There is no progress bar, no cost and no token count, because Relay does not measure them.

## Changing things

Every change on the page runs the same `relay` command you could type, with the same checks, and is recorded the same way. The page never writes to the ledger itself. You can decide at a gate, leave a note, start or stop a role, abort, create a task, and add a project. Accepting a project's test command is done in a terminal (`relay profile <alias> --accept`), and no task starts in the project before that.

- **A decision is for what you saw.** If the step, its report or the commit changed after the page was drawn, Relay refuses the answer and shows you the new state.
- **Approving is not deploying.** Relay never pushes, merges or deploys, from the page or anywhere else.
- **Who decided is not verified.** The record says a decision came from the dashboard. Relay cannot tell who clicked. See [security.md](security.md).

`relay dashboard --read-only` shows everything and changes nothing.

## Options

| Option | |
| --- | --- |
| `--read-only` | Offer no changes, and refuse them |
| `--port N` | Use this port. Without it, 7373, or a free one if that is taken |
| `--no-open` | Print the address and leave the browser alone. On a computer other people use, choose this: opening the browser puts the address, key and all, in the list of running programs for a moment |

The address holds a key made for this run, and only a page with that key gets an answer. If a page says it has no key, open the address the command printed. After a restart the key is new.

Keys: `/` to search, `j` and `k` to move down and up the list, Enter to open.

## From another device

The dashboard cannot be reached from another device, on purpose. To decide from a phone, use `relay card` and `relay decide` through Claude Code's Remote Control, as the README describes.
