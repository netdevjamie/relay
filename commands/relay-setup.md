---
description: Interactive multi-choice setup wizard that detects your local AI tools and repo test stack, then configures Relay cleanly.
---

You are running the **Relay Interactive Setup Wizard** (`/relay-setup`).

Arguments passed: `$ARGUMENTS`
- If `$ARGUMENTS` contains `--dry-run`, run the full discovery and all 5 multi-choice questions normally, then at Step 3 print the exact proposed YAML diff clearly labeled `[DRY RUN - NO FILES WRITTEN]` and stop without writing or modifying ANY file.

### Step 1: Silent local discovery (read-only)
Before asking the user anything, run ONE quick read-only shell check:
- Detect installed AI CLIs on `PATH`: `claude`, `codex`, `agy`, `grok`
- Check if `relay` is installed (`relay --version`, `relay doctor`)
- Check if current directory is a git repo (`git rev-parse --show-toplevel`) and what test/lint runners exist (`pyproject.toml`, `package.json`, `*.sln`, `Makefile`, `ruff`, `tsc`, `pytest`)
- Check if `"${RELAY_HOME:-$HOME/Projects/.relay}/config.yaml"` already exists (never overwrite silently)

### Step 2: Welcome + 5 crisp multi-choice questions
Print a compact ASCII header:
```text
  RELAY // SETUP WIZARD
  Detected fleet: <list installed CLIs>
  Current repo:   <repo name or none>
```

Then use the interactive multi-choice question tool (`AskUserQuestion`) to walk the user through these 5 decisions (skip any question that does not apply, and always put the best detected choice first marked `(Recommended)`):

1. **Who builds code by default?**
   - `Claude Code (Recommended)` (`provider: claude`, `auto_invoke: true`)
   - `Manual mode (print prompts, I run roles myself)` (`auto_invoke: false`)
   - `Codex (explicit danger-full-access required for git commits)` (`roles.builder.provider: codex`, `sandbox: danger-full-access`)
2. **Who reviews code independently?** *(Highlight detected second-model CLIs!)*
   - `Codex read-only sandbox (Recommended)` *(if `codex` is on PATH: `roles.reviewer.provider: codex`, `sandbox: read-only`)*
   - `Claude Code` (`roles.reviewer.provider: claude`)
   - `Antigravity / Gemini (agy)` *(if `agy` is on PATH: `roles.reviewer.provider: agy`, `sandbox: read-only`)*
   - `Grok (grok)` *(if `grok` is on PATH: `roles.reviewer.provider: grok`)*
3. **How should warnings and loops escalate?**
   - `Balanced: 1 auto-fix round, Arbiter on Security findings (Recommended)` (`review_loops_before_arbiter: 1`, `arbiter_on_warnings: security_only`)
   - `Strict: Arbiter on every Reviewer/Tester warning too` (`arbiter_on_warnings: all`)
   - `Fast: up to 2 auto-fix rounds before stopping for me` (`review_loops_before_arbiter: 2`, `arbiter_on_warnings: security_only`)
4. **Pre-review checks for this project?** *(If inside a git repo)*
   - Auto-detected test + linter command `(Recommended)`
   - Tests only (`relay init` default)
   - Skip repo setup for now (global Relay config only)
5. **How do you want to monitor work?**
   - `Local web dashboard (Inbox or 3-pane Workbench) + CLI (Recommended)`
   - `CLI / phone cards only (relay waiting / relay card)`

### Step 3: Preview diff & apply only after confirmation
1. Show the exact proposed changes to `"${RELAY_HOME:-$HOME/Projects/.relay}/config.yaml"` (and `.relay/profile.yaml` if setting up a repo).
2. If `--dry-run` was passed, stop here with `[DRY RUN - NO FILES WRITTEN]`.
3. Otherwise ask for a single `Yes, apply` confirmation before writing any file.
4. If a repo was initialized, its test command still needs the owner's yes, which Relay refuses to take from this session. Ask the user to commit `.relay/` and `.relay.yaml` and run `relay profile <alias> --accept` in a plain terminal (or `relay profile <alias> --no-tests` for a repo with no tests on purpose). No task starts there before that. Never run either for them.
5. After applying, run `relay doctor` (and `relay profile <alias>` if a repo was initialized) and print the exact next command (`relay demo --dashboard` or `relay new ...`).
