# How Relay is built

Relay is one Python package with one dependency (PyYAML), a SQLite file, and a folder of Markdown. There is no service to run.

```mermaid
flowchart LR
    you([You]) --> cli[relay command]
    you --> page[Dashboard]
    page -->|reads| api[Read API]
    page -->|runs| cli
    cli --> route[Routing table]
    cli --> ledger[(Ledger)]
    cli --> tests[Your tests and checks]
    cli --> role[Claude Code, one role]
    role --> report[/Report/]
    report --> cli
    api --> ledger
```

## The parts

- **The ledger** (`relay.db`) is the one source of truth: tasks, steps, verdicts, test runs, decisions, and an event for each change, chained by hash. Only the `relay` command writes to it.
- **Task folders** (`tasks/<id>/`) hold the brief, each role's report and the test logs. People read these. Relay reads a report's header and its rated findings, and routes on the header.
- **Routing** ([`routing.py`](../orchestrator/routing.py)) is one table: this phase and this verdict lead there. `relay next` and the read API share it, so what is shown is what would happen.
- **Roles** (`agents/*.md`) are prompts with fixed verdicts. A role never writes to the ledger and never chooses the next role.
- **The read API** ([json-api.md](json-api.md)) is the only way the dashboard or another program reads state. It opens the ledger read-only.
- **The dashboard** (`orchestrator/dashboard*`) is a standard-library web server and three JavaScript files. To change something it runs `relay` as you would.

## The life of a step

1. Relay records the step and writes its prompt: what to read, where to work, the project's practices that apply.
2. The role works in the task's checkout and writes a report whose header holds its verdict. If it ends without one, the step stays open; `relay run` hands out the same prompt again.
3. `relay next` reads the verdict. After a Builder or Tester it first runs the project's tests, then its checks, at the commit, and records the result. A failure goes back to the Builder whatever the report said.
4. The table gives the next step, or a gate. At a gate nothing moves until a decision is recorded for that step.

One command works on a task at a time: a second one is refused while the first runs. Each change to the ledger is one transaction, so a process killed at any point leaves a ledger that reads correctly. The step it was on may still be open: `relay next` or `relay resume` goes on from there.

## Loops end

A send-back is counted. After one automatic fix round on a plan the Arbiter rules (`review_loops_before_arbiter`; two where the config does not set it); after `max_retries` automatic returns to the same role, Relay stops for you; `relay run` stops after one role that writes no report. None of these can approve.

## Installed versions

`./setup.sh` builds each install in a folder of its own and switches one link to it. A running role keeps the version it started on. `relay rollback` switches the link back. See [DEPLOYMENT.md](../DEPLOYMENT.md).

## Where to change what

[CONTRIBUTING.md](../CONTRIBUTING.md) lists every module, and which may import which.
