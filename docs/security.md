# Security: what Relay does and does not protect

Relay is a workflow tool that runs on your computer as you. It makes work visible and checks what it can. It is not a sandbox and not an access control system. This page says where the lines are. To report a vulnerability, see [SECURITY.md](../SECURITY.md).

## What runs, and with what rights

- `relay` runs as your user, with your files, your git credentials and your environment.
- With `--auto`, `relay run` or the dashboard's start buttons, Relay starts Claude Code for each role in **bypass permission mode**: it does not ask before running a command. A role can do anything your account can. Read "Running roles automatically" in the README first, and change the mode per role if you want it narrower.
- Relay runs your project's test command and its `checks` from `.relay/profile.yaml`, as you. On a branch you did not write, that is code you did not write.
- Relay itself never pushes, merges, publishes or deploys. A role with your credentials could. The role files tell it not to; nothing in Relay stops it. If that matters, protect the branch at your git host and keep deploy credentials out of the account roles run in.

## What an approval means

Relay keeps four things apart, and only claims the first two:

| | |
| --- | --- |
| **Moving a task on** | `relay decide`, `override` and the dashboard move a task past a gate |
| **A record of it** | The ledger keeps when, at which step and commit, from where, and with what note |
| **Proof of who did it** | Not provided. The name on an approval is what the command was given |
| **Enforcement elsewhere** | Not provided. An approval in Relay does not unlock, or lock, anything at your git host |

Each approval carries one of two labels in `relay status --json` and on the dashboard:

- `agent_session`: the command ran inside an agent's session (Claude Code and Codex set a variable Relay reads). It is shown as the agent's. An `override` recorded this way moves the task and does not count as an approval at `relay finalize` or `relay deploy`; a `relay approve` recorded this way still does, with the session named beside it.
- `unverified`: anything else. It is not evidence that a person made it. A program running as you, with that variable removed, looks the same.

There is no `verified` label, because Relay does not verify anyone.

## The ledger

The ledger is a SQLite file. Its events form a chain of hashes, and `relay verify-chain` finds an event that was changed or removed. That detects accidents and careless edits. It does not stop a program with your rights from rewriting the file and the whole chain.

## The dashboard

- It listens on `127.0.0.1` only. There is no option to change that.
- Every request for data needs a key made for that run. The key travels in the address's fragment, which browsers do not send, and is kept in that browser's storage for the address.
- Opening the browser passes the address, with its key, to another program. On Linux other accounts on the same computer can read that from the process list while it runs. Use `--no-open` there and paste the address yourself.
- Requests from another site are refused by their `Origin` and `Host`, so a web page you visit cannot read or decide anything.
- Reports, task names and diffs are text from agents and repositories. The page shows them as text only, and its content policy loads nothing from anywhere else.
- It does not keep out a program that already runs as you. That program can read the ledger and run `relay` without the dashboard.

## Relay's own folder

`~/Projects/.relay` holds the ledger, each task's reports and the prompt each step was given. Relay trusts what is there. A program with your rights could change a stored prompt before `relay resume` hands it out again, or edit a report after it was read. Relay refuses a link where it expects a file, and refuses a decision when the report, the test run or the commit is not what you were shown.

## Text that tries to give orders

Reports, briefs, diffs and repository files are read by models, so text in them can try to steer a role. What limits it is code: verdicts come from a fixed list, routing from a fixed table, the test command and checks from the base branch or flagged when the branch changed them, and a project's practices from the base branch only. What does not: a role persuaded to say `approved` has said it. [known-limits.md](known-limits.md) lists the cases.

## Secrets

Relay asks for none and stores none. A profile names a secret and where it lives, never its value. Relay does not search reports or logs for secrets: what a role prints into a report stays there. Test output is kept in the task's folder in plain text.
