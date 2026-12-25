# When something is wrong

Start with `relay doctor`. It checks Python, git, Claude Code, the config, the install, the registered projects, the ledger and every open task's checkout, says how to fix what it finds, and changes nothing. The dashboard's System page shows the same.

| What you see | What it means | What to do |
| --- | --- | --- |
| `relay: command not found` | `~/.local/bin` is not on your PATH | `export PATH="$HOME/.local/bin:$PATH"`, and add it to your shell's profile |
| `claude is not on PATH` | Relay cannot start roles itself | Install Claude Code, or give the printed prompts to an agent by hand |
| `No canonical database found` | A new install, or the ledger is missing | New: `relay init` in a project. Not new: restore `relay.db` from the backup beside it. Relay will not start an empty one over existing tasks |
| `No verdict found in 02-builder.md` | The role has not finished, or its report has no header | Wait, or `relay resume <task>` to hand out the same step again |
| A task is **Stopped** | The role ended with no report: a closed terminal, a restart, a lost connection | `relay run <task>` |
| `The task's checkout is gone` | Its folder was deleted. Committed work is still on the branch | Run the `git worktree add` command it prints, then `relay resume <task>` |
| The tests pass for you and fail for Relay | Relay runs them at the commit, and refuses uncommitted files | Read the log named on the step. Commit everything the tests need, or set `test_clean_checkout: true` to make the difference show |
| `Not committed: ...` | The checkout has changes no commit holds | Commit them, or add generated files to `.gitignore` |
| `relay` is already working on this task | Another command holds it | Wait for it, or `relay stop <task>` |
| `The code changed after you approved it` | A commit landed after your sign-off on the code, so that sign-off no longer covers it | Look at what changed, then `relay approve <task>`, or decide **approve-commit** on the card |
| The Builder keeps being sent back | The same problem comes round again | Decide **send back** with a note that says what to do differently, or move the task to the Architect |
| `This page has no key` | The dashboard was restarted | Open the address the new one printed |
| A role runs past two hours | Its time limit | Raise `agent_timeout_seconds`, or make the task smaller |
| `Ledger ... needs an upgrade` | An older version still has an open step | `relay versions` says which. Finish it or abort it |

## Going back a version

```bash
relay versions
relay rollback
```

The ledger, your tasks and your config are shared by every version and stay as they are.

## Taking Relay out

First finish your open tasks or `relay abort` them (`relay list` shows them), and close the dashboard. That also ends the `caffeinate` process Relay uses to keep a Mac awake while a role works. Then remove the program:

```bash
rm ~/.local/bin/relay
rm ~/.claude/agents/{designer,architect,builder,reviewer,tester,security,ops,arbiter}.md
```

Look at those role files first if you have edited them or have your own by the same names. What is left is `~/Projects/.relay`: the installed versions, the config, the ledger, every report, and the checkouts Relay made under `worktrees/`. Those checkouts may hold work you have not merged. Once you have what you need from them, delete the folder, and run `git worktree prune` in each project. In a project, Relay added `.relay.yaml` and `.relay/`; delete them if you want. The branches its tasks made stay in your repository until you delete them.

## Reporting a problem

Include the output of `relay doctor` and `relay versions`. Read it first: it names folders on your computer. A receipt or a report from a task may hold your code, so leave those out unless you have read them.
