"""The role files in agents/, as the tests of the role prompts read them:
which files there are, which of them rate findings, and readers of a
section and of the ratings a file defines. These read the real role files,
never a copy.
"""

import re
from pathlib import Path

AGENTS_DIR = Path(__file__).resolve().parents[2] / "agents"
ROLE_FILES = ["designer.md", "architect.md", "builder.md", "reviewer.md",
              "tester.md", "security.md", "ops.md", "arbiter.md"]
# The three roles whose findings the board lists carry one more shared
# section, word for word: how to write the summary line and the rated
# findings. report_reader.py reads exactly what this section asks for.
# test_rating_phases_are_the_roles_with_a_rated_section holds this list to
# the one the printed prompt uses.
RATING_ROLE_FILES = ["reviewer.md", "tester.md", "security.md"]
RATED_FINDINGS_HEADING = "## Summary line and rated findings"


def section(role_file: str, heading: str) -> str:
    """The text under a `## ` heading of a role file, up to the next `## `
    heading. Empty when the file has no such heading."""
    text = (AGENTS_DIR / role_file).read_text()
    if f"{heading}\n" not in text:
        return ""
    return text.split(f"{heading}\n", 1)[1].split("\n## ", 1)[0].strip()


def defined_ratings(role_file: str) -> list[str]:
    """The ratings a role file defines, in its order: the sub-bullets under
    the Severity bullet of its rated-findings section."""
    lines = section(role_file, RATED_FINDINGS_HEADING).splitlines()
    starts = [index for index, line in enumerate(lines) if line.startswith("- **Severity**")]
    if not starts:
        return []
    ratings = []
    for line in lines[starts[0] + 1:]:
        definition = re.match(r"  - \*\*(\w+):\*\* \S", line)
        if not definition:
            break
        ratings.append(definition.group(1).lower())
    return ratings
