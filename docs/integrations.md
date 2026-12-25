# What Relay works with

| | Today |
| --- | --- |
| **Agent** | Claude Code. With `--auto` or `relay run`, Relay starts it itself |
| **Any other agent** | By hand: `relay start` and `relay next` print the whole prompt. Give it to any agent that can edit files in the checkout and write the report to the path the prompt names |
| **Models** | Whatever Claude Code offers: `model` and `effort` in the config, per role |
| **Git** | Any local repository. Relay makes a branch and a worktree when asked, and never pushes |
| **Git hosts and CI** | Nothing is connected. Push the branch and open the pull request as you always do. `relay finalize` records which pull request and commit it became, and `relay receipt` exports the record to attach |
| **Deploys** | You run them. Ops writes the command, the smoke test and the rollback; `relay deploy` records what was deployed |
| **Notifications** | None. `relay waiting` prints what waits on you, and exits 0 either way |

## Building on Relay

Read with the [JSON API](json-api.md): `relay list --json`, `relay status <task> --json`, `relay gate-check <task> --json`. Its documents have a schema version, and keys are added, not changed, within one.

Act with the commands. `relay decide <task> <choice> --step N --gate KIND` refuses if the task has moved since you read it, which is what a program needs.

If your program decides on someone's behalf, set `RELAY_SESSION` to its name, so the record says a program did it.

Do not write to the ledger, and do not edit `run.yaml`: it is written from the ledger for people to read.
