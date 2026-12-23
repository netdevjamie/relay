#!/usr/bin/env python3
"""Run a role's prompt against recorded cases and check each report by code.

For each case the tool makes a throwaway copy of examples/slugify as a git
repo of its own, commits the case's recorded change on a branch, lays out a
task folder, and starts the role from the text of a role file: the
checkout's agents/<role>.md, or a variant named with --prompt. The report
that comes back is checked for its verdict and its rated findings. No model
is asked anything about a report.

Every run is a real model run and spends usage. The tool is run by hand,
before merging a change to a judging role's prompt; it is not installed and
no `relay` command reaches it. See "Evaluating a role prompt" in
CONTRIBUTING.md.

Usage:
    python3 tools/eval_prompts.py reviewer --list
    python3 tools/eval_prompts.py reviewer
    python3 tools/eval_prompts.py reviewer --runs 1 --case reviewer-clean-change
    python3 tools/eval_prompts.py reviewer --prompt /tmp/weakened-reviewer.md
    python3 tools/eval_prompts.py tester --jobs 2 --model NAME --effort high

Exit code: 0 when every case passed, 1 when any failed, 2 when nothing
could be run.
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from prompt_evals import cli  # noqa: E402  (the path line above comes first)

if __name__ == "__main__":
    sys.exit(cli.main(sys.argv[1:]))
