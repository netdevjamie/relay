"""A stand-in for the `claude` command in the eval tests. It starts no
model: it follows a plan a test wrote and records what it was started with.

The plan is the JSON file EVAL_STAND_IN_PLAN names:
    {"record": "<file the stand-in appends one JSON line to per start>",
     "actions": [{...}, ...]}
The Nth start follows the Nth action, and the last one from then on. An
action may hold: "report" (a file whose text is written as the role's
report), "sleep" (seconds to wait before exiting), "child_ignores_term"
(start a child that ignores TERM and outlives the stand-in) and "exit"
(the exit code, 0 when left out).
"""
import json
import os
import re
import subprocess
import sys
import time
from pathlib import Path

REPORT_PATH = re.compile(r"^Write your handoff artifact to (.+)\.$", re.MULTILINE)
CHILD_THAT_IGNORES_TERM = "import signal, time; signal.signal(signal.SIGTERM, signal.SIG_IGN); time.sleep(120)"


def _value_after(arguments: list[str], option: str) -> str:
    return arguments[arguments.index(option) + 1]


def main(arguments: list[str]) -> int:
    plan = json.loads(Path(os.environ["EVAL_STAND_IN_PLAN"]).read_text())
    record_path = Path(plan["record"])
    starts_so_far = len(record_path.read_text().splitlines()) if record_path.exists() else 0
    action = plan["actions"][min(starts_so_far, len(plan["actions"]) - 1)]
    prompt = _value_after(arguments, "--print")
    report_path = REPORT_PATH.search(prompt).group(1)
    child = None
    if action.get("child_ignores_term"):
        child = subprocess.Popen([sys.executable, "-c", CHILD_THAT_IGNORES_TERM])
    started = {"pid": os.getpid(), "arguments": arguments, "cwd": os.getcwd(), "report_path": report_path,
               "RELAY_HOME": os.environ.get("RELAY_HOME"), "TMPDIR": os.environ.get("TMPDIR"),
               "environment_names": sorted(os.environ),
               "definition": json.loads(Path(_value_after(arguments, "--agents")).read_text()),
               "child_pid": child.pid if child else None}
    with open(record_path, "a") as record:
        record.write(json.dumps(started) + "\n")
    if action.get("report"):
        Path(report_path).write_text(Path(action["report"]).read_text())
    time.sleep(action.get("sleep", 0))
    return action.get("exit", 0)


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
