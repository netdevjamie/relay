"""A throwaway machine for install tests: a home folder, stand-in tools and
copies of the checkout to install from.

Every install here runs with HOME set to a folder under the test's tmp_path
and RELAY_HOME unset, so it lands in <that home>/Projects/.relay, the same
place the role files' hook path defaults to. PATH holds only the stand-ins
below and the system folders, never a folder with the real `claude` or
`uv`. `Sandbox` refuses a home that is, or is inside, the real one.

Stand-ins:
- `python3` runs the interpreter running the tests;
- `uv` gives a venv the test interpreter's packages through a .pth file
  (no network), and can be told to wait for a signal file or to fail;
  `uv venv` makes the venv with the standard library's venv from the
  `--python` it is given, writing its arguments to STAND_IN_UV_LOG;
- `claude` touches `claude-started` and waits for `claude-go`.

Processes wait for each other through signal files, never by sleeping a
fixed time.
"""

from __future__ import annotations

import hashlib
import os
import pwd
import shutil
import signal
import sqlite3
import subprocess
import sys
import sysconfig
import time
from pathlib import Path

import yaml

REPO = Path(__file__).resolve().parents[2]
REAL_HOME = Path(pwd.getpwuid(os.getuid()).pw_dir).resolve()
SYSTEM_PATH = "/usr/bin:/bin:/usr/sbin:/sbin"
WAIT_SECONDS = 120
TEST_CONFIG = "persistence_backend: sqlite\nkeep_awake_seconds: 0\nauto_invoke: false\n"
YAML_SITE = Path(yaml.__file__).resolve().parent.parent
IN_PLACE_INSTALLED_AT = 1793491200  # 2026-11-01T00:00:00Z: the old install is older than any test's

# The wrapper ./setup.sh installed at faca3ed, word for word: it runs the
# code copied into RELAY_HOME/orchestrator.
IN_PLACE_WRAPPER = '''#!/usr/bin/env bash
# Relay: a multi-agent workflow orchestrator.
# Usage: relay start my-task --repo your-project
#        relay next my-task
#        relay list

RELAY_HOME="${RELAY_HOME:-$HOME/Projects/.relay}"
VENV="${RELAY_HOME}/orchestrator/.venv/bin/python3"

if [ -x "$VENV" ]; then
    exec "$VENV" "${RELAY_HOME}/orchestrator/relay.py" "$@"
else
    exec python3 "${RELAY_HOME}/orchestrator/relay.py" "$@"
fi
'''

# Stands in for the in-place install's relay.py: says which code it is,
# reads the config by the old path, and for `wait` holds until told, then
# imports a module from its own folder only after that.
IN_PLACE_MAIN = '''import os, sys, time
from pathlib import Path
home = Path(os.environ.get("RELAY_HOME") or Path.home() / "Projects" / ".relay")
config = (home / "orchestrator" / "config.yaml").read_bytes()
print("in-place")
print("config", len(config))
if sys.argv[1:2] == ["wait"]:
    signals = Path(sys.argv[2])
    (signals / "old-started").touch()
    deadline = time.time() + 120
    while not (signals / "old-go").exists():
        if time.time() > deadline:
            sys.exit(3)
        time.sleep(0.02)
    import late_marker
    print("marker", late_marker.MARKER)
sys.stdout.flush()
'''

# A marked source's relay.py: Relay's own entry point, then, once it has
# returned (after any role), a module imported for the first time, found
# the way Relay finds its own modules (sys.path as Python set it up).
MARKED_MAIN = '''import os, runpy, sys
here = os.path.dirname(__file__)
try:
    runpy.run_path(os.path.join(here, "relay_main.py"), run_name="__main__")
finally:
    import late_marker
    print("marker", late_marker.MARKER, flush=True)
'''

STAND_IN_UV = '''#!{python}
import os, subprocess, sys, time
from pathlib import Path
arguments = sys.argv[1:]
wait = os.environ.get("STAND_IN_UV_WAIT")
if wait:
    (Path(wait) / "uv-started").touch()
    deadline = time.time() + 120
    while not (Path(wait) / "uv-go").exists():
        if time.time() > deadline:
            sys.exit(5)
        time.sleep(0.02)
if os.environ.get("STAND_IN_UV_FAIL"):
    print("stand-in uv: failing as the test asked", file=sys.stderr)
    sys.exit(1)
python = arguments[arguments.index("--python") + 1]
if arguments[0] == "venv":
    log = os.environ.get("STAND_IN_UV_LOG")
    if log:
        with open(log, "a") as record:
            record.write(" ".join(arguments) + "\\n")
    sys.exit(subprocess.run([python, "-m", "venv", "--without-pip", arguments[-1]]).returncode)
purelib = subprocess.run([python, "-c", "import sysconfig; print(sysconfig.get_paths()['purelib'])"],
                         capture_output=True, text=True, check=True).stdout.strip()
(Path(purelib) / "relay-test-packages.pth").write_text("{site}\\n")
'''

STAND_IN_CLAUDE = '''#!{python}
import os, sys, time
from pathlib import Path
signals = Path(os.environ["STAND_IN_CLAUDE_SIGNALS"])
(signals / "claude-started").touch()
deadline = time.time() + 120
while not (signals / "claude-go").exists():
    if time.time() > deadline:
        sys.exit(4)
    time.sleep(0.02)
'''


def refuse_the_real_home(path: Path) -> None:
    """No install test may reach the real home folder or the real install."""
    resolved = Path(path).resolve()
    assert resolved != REAL_HOME and REAL_HOME not in resolved.parents, (
        f"{resolved} is the real home folder or inside it; install tests use a throwaway one")


def wait_for(path: Path, process: subprocess.Popen | None = None) -> None:
    deadline = time.time() + WAIT_SECONDS
    while not path.exists():
        if process is not None and process.poll() is not None:
            output = process.stdout.read() if process.stdout else ""
            raise AssertionError(f"the process ended before {path.name} appeared:\n{output}")
        assert time.time() < deadline, f"{path} never appeared"
        time.sleep(0.02)


def sha256_of(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


class Sandbox:
    def __init__(self, tmp_path: Path):
        self.root = Path(tmp_path)
        self.home = self.root / "home"
        self.relay_home = self.home / "Projects" / ".relay"
        self.bin = self.root / "bin"
        self.signals = self.root / "signals"
        for folder in (self.home, self.bin, self.signals):
            folder.mkdir(parents=True, exist_ok=True)
        refuse_the_real_home(self.home)
        refuse_the_real_home(self.relay_home)
        self._write_tool("python3", f'#!/bin/sh\nexec "{sys.executable}" "$@"\n')
        self._write_tool("uv", STAND_IN_UV.replace("{python}", sys.executable)
                         .replace("{site}", str(YAML_SITE)))
        self._write_tool("claude", STAND_IN_CLAUDE.replace("{python}", sys.executable))

    def _write_tool(self, name: str, text: str) -> None:
        (self.bin / name).write_text(text)
        (self.bin / name).chmod(0o755)

    # -- where things are ---------------------------------------------------

    @property
    def agents(self) -> Path:
        return self.home / ".claude" / "agents"

    @property
    def command(self) -> Path:
        return self.home / ".local" / "bin" / "relay"

    @property
    def current(self) -> Path:
        return self.relay_home / "current"

    def live(self) -> str:
        return os.readlink(self.current).split("/", 1)[1]

    def version(self, version_id: str) -> Path:
        return self.relay_home / "versions" / version_id

    def kept(self) -> list[str]:
        return sorted(path.name for path in (self.relay_home / "versions").iterdir()
                      if (path / "VERSION.json").exists())

    # -- running things -----------------------------------------------------

    def environment(self, **more: str) -> dict:
        environment = {"HOME": str(self.home), "PATH": f"{self.bin}:{SYSTEM_PATH}",
                       "PYTHONDONTWRITEBYTECODE": "1", "STAND_IN_CLAUDE_SIGNALS": str(self.signals),
                       "TMPDIR": os.environ.get("TMPDIR", "/tmp"), "LANG": "C.UTF-8"}
        environment.update(more)
        refuse_the_real_home(Path(environment["HOME"]))
        assert "RELAY_HOME" not in environment or \
            Path(environment["RELAY_HOME"]).resolve() == self.relay_home.resolve()
        return environment

    def setup(self, source: Path, **more: str) -> subprocess.CompletedProcess:
        return subprocess.run(["bash", str(source / "setup.sh")], env=self.environment(**more),
                              cwd=self.root, capture_output=True, text=True, timeout=300)

    def start_setup(self, source: Path, **more: str) -> subprocess.Popen:
        return subprocess.Popen(["bash", str(source / "setup.sh")], env=self.environment(**more),
                                cwd=self.root, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                text=True, start_new_session=True)

    def installed(self, source: Path, **more: str) -> str:
        """Install `source` and return the id that went live."""
        done = self.setup(source, **more)
        assert done.returncode == 0, done.stdout + done.stderr
        return self.live()

    def relay(self, *arguments: str, program: Path | None = None, cwd: Path | None = None,
              **more: str) -> subprocess.CompletedProcess:
        return subprocess.run([str(program or self.command), *arguments], env=self.environment(**more),
                              cwd=cwd or self.root, capture_output=True, text=True, timeout=300)

    def start_relay(self, *arguments: str, program: Path | None = None, **more: str) -> subprocess.Popen:
        return subprocess.Popen([str(program or self.command), *arguments], env=self.environment(**more),
                                cwd=self.root, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                text=True, start_new_session=True)

    # -- shared state -------------------------------------------------------

    def write_config(self, path: Path | None = None) -> None:
        target = path or self.relay_home / "config.yaml"
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(TEST_CONFIG)

    def make_ledger(self, version: int | None = None) -> Path:
        """A ledger made by today's code, optionally stamped an older
        version, closed before the test goes on."""
        import db
        ledger = self.relay_home / "relay.db"
        ledger.parent.mkdir(parents=True, exist_ok=True)
        if version in (0, 1):
            from tests.ledger_fixtures import V0_SCHEMA
            connection = sqlite3.connect(str(ledger))
            exists = connection.execute("SELECT 1 FROM sqlite_master WHERE name='tasks'").fetchone()
            if not exists:
                connection.executescript(V0_SCHEMA)
            connection.execute("PRAGMA journal_mode=WAL")
            connection.execute(f"PRAGMA user_version = {version}")
            connection.close()
        else:
            db.init_database(ledger).close()
            if version is not None:
                connection = sqlite3.connect(str(ledger))
                connection.execute(f"PRAGMA user_version = {int(version)}")
                connection.close()
        return ledger

    def write_brief(self, task_id: str, size: str = "feature") -> None:
        folder = self.relay_home / "tasks" / task_id
        folder.mkdir(parents=True, exist_ok=True)
        (folder / "brief.md").write_text(
            f"---\nsize: {size}\nrisky: no\ndeploy: no\n---\n# Task Brief: {task_id}\n")

    def shared_sums(self, with_shm: bool = True) -> dict[str, str]:
        """sha256 of every shared file: the ledger with -wal and -shm, the
        tasks, locks, the registry and the config. Any read of a WAL ledger,
        a read-only one included, updates SQLite's own read index in -shm,
        so a check across a step that reads the ledger leaves it out."""
        sums = {}
        names = ("relay.db", "relay.db-wal", "relay.db-shm", "registry.yaml", "config.yaml")
        for name in names if with_shm else tuple(name for name in names if name != "relay.db-shm"):
            path = self.relay_home / name
            if path.exists():
                sums[name] = sha256_of(path)
        for folder in ("tasks", "locks"):
            for path in sorted((self.relay_home / folder).rglob("*")):
                if path.is_file():
                    sums[str(path.relative_to(self.relay_home))] = sha256_of(path)
        return sums

    def in_place_install(self) -> None:
        """What ./setup.sh at faca3ed leaves: the code copied into
        RELAY_HOME/orchestrator with its config there, the old wrapper, role
        files with the hook path at the top of RELAY_HOME, a v0 ledger, a
        task, a registry, and ~/.local/bin/relay linked to the wrapper."""
        relay_home = self.relay_home
        code = relay_home / "orchestrator"
        code.mkdir(parents=True)
        (code / "relay.py").write_text(IN_PLACE_MAIN)
        os.utime(code / "relay.py", (IN_PLACE_INSTALLED_AT, IN_PLACE_INSTALLED_AT))
        (code / "late_marker.py").write_text('MARKER = "in-place"\n')
        (code / "db.py").write_text('"""The ledger module from before ledger versions."""\n')
        shutil.copy(REPO / "orchestrator" / "requirements.txt", code / "requirements.txt")
        venv_python = code / ".venv" / "bin" / "python3"
        venv_python.parent.mkdir(parents=True)
        venv_python.write_text(f'#!/bin/sh\nexec "{sys.executable}" "$@"\n')
        venv_python.chmod(0o755)
        (venv_python.parent / "python").symlink_to("python3")  # a venv has both names
        self.write_config(code / "config.yaml")
        shutil.copytree(REPO / "agents", relay_home / "agents")
        shutil.copytree(REPO / "templates", relay_home / "templates")
        (relay_home / "hooks").mkdir()
        mark_hook(REPO / "hooks" / "only-write-reports.sh", relay_home / "hooks" / "only-write-reports.sh",
                  "in-place")
        (relay_home / "relay").write_text(IN_PLACE_WRAPPER)
        (relay_home / "relay").chmod(0o755)
        (relay_home / "registry.yaml").write_text("repos: {}\n")
        self.make_ledger(version=0)
        (relay_home / "tasks" / "some-task").mkdir(parents=True)
        (relay_home / "tasks" / "some-task" / "01-designer.md").write_text("a report\n")
        (relay_home / "locks").mkdir()
        self.agents.parent.mkdir(parents=True, exist_ok=True)
        shutil.copytree(REPO / "agents", self.agents)
        self.command.parent.mkdir(parents=True)
        self.command.symlink_to(relay_home / "relay")

    def kill(self, process: subprocess.Popen) -> None:
        if process.poll() is None:
            os.killpg(process.pid, signal.SIGKILL)
        process.communicate(timeout=60)


def mark_hook(original: Path, target: Path, marker: str) -> None:
    """The write guard with one line first that says whose it is."""
    lines = original.read_text().splitlines(keepends=True)
    target.write_text(lines[0] + f'echo "hook-marker {marker}" >&2\n' + "".join(lines[1:]))
    target.chmod(0o755)


def make_source(root: Path, name: str, marker: str | None = None) -> Path:
    """A copy of what ./setup.sh installs from the checkout. With a marker,
    its hook says the marker first, and its relay.py prints the marker once
    Relay's own entry point has returned, from a module imported only then."""
    source = Path(root) / name
    (source / "orchestrator").mkdir(parents=True)
    for path in (REPO / "orchestrator").glob("*.py"):
        shutil.copy(path, source / "orchestrator" / path.name)
    for file_name in ("requirements.txt", "config.example.yaml"):
        shutil.copy(REPO / "orchestrator" / file_name, source / "orchestrator" / file_name)
    for folder in ("agents", "hooks", "templates"):
        shutil.copytree(REPO / folder, source / folder)
    for file_name in ("relay", "setup.sh"):
        shutil.copy(REPO / file_name, source / file_name)
    if marker:
        code = source / "orchestrator"
        (code / "relay.py").rename(code / "relay_main.py")
        (code / "relay.py").write_text(MARKED_MAIN)
        (code / "late_marker.py").write_text(f'MARKER = "{marker}"\n')
        mark_hook(REPO / "hooks" / "only-write-reports.sh", source / "hooks" / "only-write-reports.sh", marker)
    return source


def marker_lines(output: str) -> list[str]:
    return [line for line in output.splitlines() if line.startswith("marker ")]


def hook_command(role_file: Path) -> str:
    """The write guard's command from a role file's frontmatter."""
    frontmatter = yaml.safe_load(role_file.read_text().split("---\n")[1])
    (rule,) = frontmatter["hooks"]["PreToolUse"]
    return rule["hooks"][0]["command"]


def fake_dependencies(folder: Path, interpreter=None) -> None:
    """For in-process installs: a `.venv` on the test interpreter's Python
    that finds the packages the tests run with, without installing any. The
    interpreter the install chose is not used.

    A bare link to sys.executable is not enough: when the tests run in a
    virtual environment, the link leads to the Python underneath it, which
    need not have the packages."""
    venv = folder / "orchestrator" / ".venv"
    python = venv / "bin" / "python3"
    python.parent.mkdir(parents=True)
    base = Path(sys._base_executable).resolve()
    python.symlink_to(base)
    (venv / "pyvenv.cfg").write_text(f"home = {base.parent}\ninclude-system-site-packages = false\n")
    packages = venv / "lib" / f"python{sys.version_info.major}.{sys.version_info.minor}" / "site-packages"
    packages.mkdir(parents=True)
    (packages / "test-packages.pth").write_text(sysconfig.get_path("purelib") + "\n")
