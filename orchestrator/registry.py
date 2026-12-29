"""The registered projects: `registry.yaml` in Relay's home, an alias and a
folder for each. Every reader and writer of that file goes through here.
"""

import fcntl
import os
import re
import tempfile
from contextlib import contextmanager
from pathlib import Path

import yaml

import settings

# An alias is typed on a command line and shown in every list.
ALIAS = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,63}")
REPO_MARKER = ".relay.yaml"
TEST_SETUPS = "test_setups"


class RegistryError(Exception):
    """The registry cannot take this entry, or cannot be read."""


def _read() -> dict:
    path = settings.REGISTRY_PATH
    if not path or not path.exists():
        return {}
    try:
        data = settings.load_yaml(path.read_text())
    except (yaml.YAMLError, UnicodeDecodeError, OSError) as problem:
        said = " ".join(str(problem).split())[:300]
        raise RegistryError(f"{path} cannot be read ({said}). Correct the file, then try again.") from None
    if not isinstance(data, dict) or not isinstance(data.get("repos") or {}, dict):
        raise RegistryError(f"{path} is not a list of projects. Correct the file, then try again.")
    return data


def projects() -> dict[str, Path]:
    """Every registered project: its alias and its folder, by alias."""
    repos = _read().get("repos") or {}
    return {str(alias): Path(str(folder)).expanduser() for alias, folder in sorted(repos.items(), key=str)}


@contextmanager
def _one_writer():
    """Two registrations at once would each write the list they read, and
    the later would drop the earlier's project."""
    lock_path = settings.REGISTRY_PATH.parent / "locks" / "registry.lock"
    lock_path.parent.mkdir(parents=True, exist_ok=True)
    with open(lock_path, "a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        yield


def _write(data: dict) -> None:
    """Replace the file in one step, so a reader sees the old list or the
    new one and a crash leaves one of them whole."""
    path = settings.REGISTRY_PATH
    descriptor, temporary = tempfile.mkstemp(dir=path.parent, prefix=".registry-", suffix=".tmp")
    try:
        with os.fdopen(descriptor, "w") as file:
            file.write(settings.dump_yaml(data))
        if path.exists():
            os.chmod(temporary, path.stat().st_mode & 0o777)
        os.replace(temporary, path)
    except BaseException:
        Path(temporary).unlink(missing_ok=True)
        raise


def register(folder: Path, alias: str, may_move: bool = True) -> bool:
    """Add or update a project and write the marker file in its repo.
    Returns whether the marker was created. An alias that already names a
    different folder is moved to the new one, or refused without `may_move`."""
    if not ALIAS.fullmatch(alias):
        raise RegistryError(f"'{alias}' cannot be an alias: use letters, digits, '.', '_' and '-', "
                            f"starting with a letter or digit, 64 characters at most.")
    with _one_writer():
        data = _read()
        taken = (data.get("repos") or {}).get(alias)
        if not may_move and taken and Path(str(taken)).expanduser().resolve() != folder.resolve():
            raise RegistryError(f"'{alias}' is already the name of {taken}. Choose another with --alias.")
        data["repos"] = {**(data.get("repos") or {}), alias: str(folder)}
        _write(data)
    marker = folder / REPO_MARKER
    if marker.exists():
        return False
    if marker.is_symlink():
        raise RegistryError(f"{marker} is a link to a file that is not there. Remove the link, then try again.")
    with open(marker, "x") as file:
        file.write(settings.dump_yaml({"alias": alias}))
    return True


def test_setup_of(alias: str) -> dict:
    """What the owner recorded about this project's tests (repo_tests.py
    says what that holds), {} when there is nothing usable."""
    setups = _read().get(TEST_SETUPS)
    record = setups.get(alias) if isinstance(setups, dict) else None
    return record if isinstance(record, dict) else {}


def record_test_setup(alias: str, record: dict) -> None:
    """Keep what the owner recorded beside the project's folder. Relay's
    older versions read `repos` and keep the rest of the file as it is."""
    with _one_writer():
        data = _read()
        setups = data.get(TEST_SETUPS)
        data[TEST_SETUPS] = {**(setups if isinstance(setups, dict) else {}), alias: record}
        _write(data)
