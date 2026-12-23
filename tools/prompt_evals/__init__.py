"""Evals for the role prompts: recorded cases, a throwaway workspace for
each run, Relay's own dispatch words, and checks on the report by code.

The entry is tools/eval_prompts.py. Relay's orchestrator is imported as a
library; nothing in it is changed and importing it opens nothing.
"""

import sys
from pathlib import Path

# The settings a maintainer may want to change, in one place.
ROLES = ("reviewer", "tester", "security", "arbiter")
DEFAULT_RUNS_PER_CASE = 3
DEFAULT_TIMEOUT_SECONDS = 15 * 60
DEFAULT_JOBS = 1

REPO_ROOT = Path(__file__).resolve().parent.parent.parent
ORCHESTRATOR = REPO_ROOT / "orchestrator"
AGENTS_DIR = REPO_ROOT / "agents"
CASES_DIR = Path(__file__).resolve().parent / "cases"
SAMPLE_APP = REPO_ROOT / "examples" / "slugify"
SAMPLE_BRIEF = REPO_ROOT / "examples" / "briefs" / "add-max-length.md"

if str(ORCHESTRATOR) not in sys.path:
    sys.path.insert(0, str(ORCHESTRATOR))
