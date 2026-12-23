"""Which Python, and so which SQLite, each version runs on.

A version's venv is made from the interpreter the live version's venv
uses (by uv when uv made that venv), so an install never moves the owner
to whatever `python3` happens to be first on PATH, with a different
SQLite. On the first install over an in-place home, that is the in-place
install's venv; on a fresh home, or when the live interpreter does not
run, the python3 that ran ./setup.sh. The install and `relay versions`
say which interpreter and which SQLite each version uses.

Every install here runs in a throwaway home (install_fixtures). The
stand-in python3 and every venv here run the test interpreter, so its
version and its SQLite's are the ones printed.
"""

import platform
import sqlite3
import sys
from pathlib import Path

import pytest

import commands
import install
from tests.install_fixtures import Sandbox, make_source

PYTHON = platform.python_version()
SQLITE = sqlite3.sqlite_version
VERSION = "20261121T120000Z-0123456789ab"


@pytest.fixture
def box(tmp_path) -> Sandbox:
    sandbox = Sandbox(tmp_path)
    sandbox.write_config()
    return sandbox


@pytest.fixture
def source(tmp_path):
    return make_source(tmp_path, "checkout", "A")


def ok(done) -> str:
    assert done.returncode == 0, done.stdout + done.stderr
    return done.stdout


def venv_python(folder: Path) -> Path:
    return folder / "orchestrator" / ".venv" / "bin" / "python3"


def pyvenv_cfg(folder: Path) -> str:
    return (folder / "orchestrator" / ".venv" / "pyvenv.cfg").read_text()


def replace_with_script(path: Path, script: str) -> None:
    """Put a shell script where a venv's python3 was. The old entry is
    unlinked first: it is usually a link to a real interpreter, and
    writing through it would overwrite that interpreter."""
    path.unlink()
    path.write_text(script)
    path.chmod(0o755)


def logging_interpreter(log: Path) -> str:
    return f'#!/bin/sh\necho "$@" >> "{log}"\nexec "{sys.executable}" "$@"\n'


def test_a_fresh_install_builds_from_the_python3_that_ran_setup_and_says_which(box, source):
    done = box.setup(source)
    output = ok(done)
    version = box.live()
    assert (f"{version} runs on Python {PYTHON} with SQLite {SQLITE} (" in output
            and "built from the python3 that ran ./setup.sh" in output), output


def test_the_next_install_builds_its_venv_from_the_live_versions_interpreter(box, source, tmp_path):
    version_a = box.installed(source)
    output = ok(box.setup(make_source(tmp_path, "checkout-b", "B")))
    version_b = box.live()
    assert f"command = {venv_python(box.version(version_a))} -m venv" in pyvenv_cfg(box.version(version_b))
    assert f"{version_b} runs on Python {PYTHON} with SQLite {SQLITE} (" in output
    assert "built from the live version's interpreter" in output


def test_a_live_venv_made_by_uv_makes_the_next_one_by_uv_from_its_interpreter(box, source, tmp_path):
    version_a = box.installed(source)
    with (box.version(version_a) / "orchestrator" / ".venv" / "pyvenv.cfg").open("a") as config:
        config.write("uv = 0.12.18\n")
    log = tmp_path / "uv-venv.log"
    ok(box.setup(make_source(tmp_path, "checkout-b", "B"), STAND_IN_UV_LOG=str(log)))
    version_b = box.live()
    (made,) = log.read_text().splitlines()
    assert made.startswith("venv ")
    assert f"--python {venv_python(box.version(version_a))}" in made
    assert made.endswith(str(box.version(version_b) / "orchestrator" / ".venv"))


def test_the_first_migration_builds_both_venvs_from_the_in_place_installs_interpreter(source, tmp_path):
    box = Sandbox(tmp_path)  # in_place_install writes the config at its old path
    box.in_place_install()
    log = tmp_path / "in-place-python.log"
    replace_with_script(venv_python(box.relay_home), logging_interpreter(log))
    output = ok(box.setup(source))
    version = box.live()
    made = [line for line in log.read_text().splitlines() if "-m venv" in line]
    assert len(made) == 2, made
    assert made[0].endswith(f"-{install.IN_PLACE_SUFFIX}/orchestrator/.venv")
    assert made[1].endswith(f"{version}/orchestrator/.venv")
    assert output.count("built from the in-place install's interpreter") == 2, output


def test_a_live_interpreter_that_does_not_run_gives_way_to_the_python3_that_ran_setup(box, source, tmp_path):
    version_a = box.installed(source)
    replace_with_script(venv_python(box.version(version_a)), "#!/bin/sh\nexit 1\n")
    output = ok(box.setup(make_source(tmp_path, "checkout-b", "B")))
    version_b = box.live()
    assert ("built from the python3 that ran ./setup.sh, because the live version's interpreter "
            "did not run") in output
    assert ok(box.relay("versions")).startswith(f"This command ran on {version_b}")


def test_relay_versions_names_each_versions_python_and_sqlite(box, source, tmp_path):
    version_a = box.installed(source)
    version_b = box.installed(make_source(tmp_path, "checkout-b", "B"))
    shown = ok(box.relay("versions"))
    assert shown.startswith(f"This command ran on {version_b} (Python {PYTHON}, SQLite {SQLITE}, ")
    for version in (version_a, version_b):
        (line,) = [line for line in shown.splitlines() if line.startswith(f"  {version} (")]
        assert f", Python {PYTHON} with SQLite {SQLITE})" in line, line


# ---------------------------------------------------------------------------
# What it was not written for: venv configs, manifests, the interpreter's answer
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("content, made_by_uv", [
    (b"home = /x/bin\nuv = 0.12.18\n", True),
    (b"home = /x/bin\nuv=0.5\n", True),
    (b"", False),
    (b"home = /x/bin\nversion = 3.13.15\n", False),
    (b"uvx = 1\n", False),
    (b"# uv = 1\n", False),
    (b"home = /x/bin\n" + b"a" * 2_000_000 + b"\nuv = 1\n", False),   # far too long: past what is read
    (b"\xff\xfe\x00uv = 1\n", False),                                 # the wrong encoding
    (b"uv = 1\nuv = 2\n", True),                                      # repeated
], ids=["uv", "uv-no-spaces", "empty", "stdlib-venv", "other-key", "comment", "too-long",
        "wrong-encoding", "repeated"])
def test_a_venv_config_says_uv_made_it_only_by_its_own_uv_line(tmp_path, content, made_by_uv):
    venv = tmp_path / ".venv"
    venv.mkdir()
    (venv / "pyvenv.cfg").write_bytes(content)
    assert install.venv_made_by_uv(venv) is made_by_uv


def test_a_venv_with_no_config_or_a_folder_for_one_was_not_made_by_uv(tmp_path):
    venv = tmp_path / ".venv"
    venv.mkdir()
    assert install.venv_made_by_uv(venv) is False
    (venv / "pyvenv.cfg").mkdir()
    assert install.venv_made_by_uv(venv) is False


@pytest.mark.parametrize("output", [
    "",
    "3.13.15\n3.53.1\n",                                   # cut short
    "3.13.15\n3.53.1\n/usr/bin/python3\nForged line\n",    # a line too many
    "three\n3.53.1\n/usr/bin/python3\n",                   # not a version
    "3.13.15\n3.53.1\nrelative/python3\n",                 # not an absolute path
    "3.13.15\n3.53.1\n/usr/bin/" + "p" * 5000 + "\n",      # far too long
    "3.13.15\n3.53.1\n/usr/bin/py\x1bthon3\n",             # a control character
], ids=["empty", "cut-short", "extra-line", "not-a-version", "relative", "too-long", "control"])
def test_an_interpreter_answer_that_is_not_one_is_refused(output):
    assert install.parse_interpreter_report(output) is None


def test_an_interpreter_answer_is_read_into_its_three_fields():
    assert install.parse_interpreter_report("3.13.15\n3.53.1\n/opt/python/bin/python3.13\n") == {
        "python": "3.13.15", "sqlite": "3.53.1", "interpreter": "/opt/python/bin/python3.13"}


@pytest.mark.parametrize("python, sqlite", [
    ("3.13\nRelay: forged", "3.53.1"),
    (7, "3.53.1"),
    ("3.13.15", None),
    ("3" * 500, "3.53.1"),
    ("3.13.15", ["3.53.1"]),
], ids=["newline", "wrong-type", "missing", "too-long", "list"])
def test_a_manifests_interpreter_fields_are_printed_only_when_they_are_versions(python, sqlite):
    manifest = {"id": VERSION, "installed_at": "2026-11-21T12:00:00Z", "commit": None, "clean": None,
                "python": python, "sqlite": sqlite}
    line = commands._version_line(manifest)
    assert line.endswith(", interpreter not recorded)")
    assert "forged" not in line and "\n" not in line
