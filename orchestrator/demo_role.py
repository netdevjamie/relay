"""The scripted stand-in the demo puts in place of Claude Code.

`relay demo` starts it exactly as Relay starts a real role:
`claude --agent <Role> --print <prompt>`. It runs no AI model and uses no
network. It reads which task and step it is from the prompt, commits the
files its script gives, and writes the report its script gives. Whether the
work is any good is for Relay to find out.
"""

import os
import re
import subprocess
import sys
import time
from datetime import date
from pathlib import Path

from demo_scenarios import SCRIPTS

SAID_BY_THE_DEMO = ("This report was written by Relay's demo script, not by an AI model. "
                    "The commits, the test runs and the routing are real.")


PLAIN_VERDICTS = {"designer": "ready-for-builder", "architect": "ready-for-builder", "builder": "ready-for-review",
                  "reviewer": "approved", "tester": "pass", "security": "secure", "ops": "deploy-ready",
                  "arbiter": "move-on"}


def _read(pattern: str, prompt: str) -> str:
    found = re.search(pattern, prompt)
    if not found:
        sys.exit(f"The demo role could not read its prompt ({pattern}).")
    return found.group(1)


def _git(*args: str) -> str:
    return subprocess.run(["git", *args], check=True, capture_output=True, text=True).stdout.strip()


def _commit(files: dict, message: str) -> None:
    for name, text in files.items():
        path = Path(name)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)
    _git("add", "--all", *files)
    _git("commit", "--quiet", "--message", message)


def _findings(findings: list) -> list[str]:
    lines = ["## Rated findings", ""]
    if not findings:
        return lines + ["None.", ""]
    lines += ["| # | Severity | Origin | Finding | Place |", "| --- | --- | --- | --- | --- |"]
    lines += [f"| {number} | {severity} | introduced | {text} | {place} |"
              for number, (severity, text, place) in enumerate(findings, 1)]
    return lines + [""]


def report(script: dict, *, task: str, phase: str, step: str) -> str:
    head = ["---", f"task_id: {task}", f"phase: {phase}", f"step: {step}",
            f"date: {date.today().isoformat()}", f"verdict: {script['verdict']}"]
    head += [line for line in script.get("frontmatter", "").strip().splitlines()]
    body = [f"# {phase.capitalize()}: {script['title']}", "",
            f"Summary for the owner: {script['summary']}", "", SAID_BY_THE_DEMO, ""]
    if phase in ("reviewer", "tester", "security"):
        body += _findings(script.get("findings", []))
    if script.get("files"):
        body += ["## What changed", ""] + [f"- `{name}`" for name in script["files"]] + ["",
                 f"Commit `{_git('rev-parse', '--short=12', 'HEAD')}`: {script['commit']}", ""]
    if script.get("body"):
        body += [script["body"].strip(), ""]
    return "\n".join(head + ["---", ""] + body)


def script_for(task: str, phase: str, folder: Path) -> dict | None:
    """The next script for this role on this task: its first report gets
    the first one, its second the second, and later ones the last."""
    scripts = SCRIPTS.get(task, {}).get(phase)
    if not scripts:
        return None
    done = folder / ".demo" / phase
    done.parent.mkdir(exist_ok=True)
    turn = int(done.read_text()) if done.exists() else 0
    done.write_text(str(turn + 1))
    return scripts[min(turn, len(scripts) - 1)]


def past_the_script(task: str, phase: str) -> dict:
    """What a role does on a step the demo wrote nothing for, so that a decision made on the
    dashboard can be followed to the end. It says what it is."""
    said = {"title": f"{phase.capitalize()}, past the demo's script", "verdict": PLAIN_VERDICTS[phase],
            "summary": "The demo has no work written for this step, so nothing was judged. "
                       "It passes so that you can follow the task to its end."}
    if phase == "builder" and not Path("DEMO.md").exists():
        said["files"] = {"DEMO.md": f"The demo's script for {task} ends here. A real Builder would have done the work.\n"}
        said["commit"] = f"Mark where the demo's script for {task} ends"
    return said


def main(argv: list[str]) -> int:
    prompt = argv[argv.index("--print") + 1]
    task = _read(r"for task '([^']+)'", prompt)
    phase = _read(r"executing phase '([^']+)'", prompt)
    step = _read(r"(?m)^step: (\d+)$", prompt)
    output = Path(_read(r"Write your handoff artifact to (.+)\.\n", prompt))
    script = script_for(task, phase, Path(os.environ["RELAY_HOME"]) / "tasks" / task)
    if script is None:
        script = past_the_script(task, phase)
    time.sleep(script.get("seconds", 0))
    if script.get("files"):
        _commit(script["files"], script["commit"])
    if script.get("no_report"):
        return 0
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(report(script, task=task, phase=phase, step=step))
    print(f"{phase}: {script['verdict']}")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
