#!/usr/bin/env bash
set -euo pipefail

# Install Relay to ${RELAY_HOME}, by default ~/Projects/.relay/
#
# Usage:
#   ./setup.sh                    # install to ~/Projects/.relay/
#
# What it does (orchestrator/install.py does the work):
#   1. Builds a new version folder, ${RELAY_HOME}/versions/<id>/, with this
#      checkout's orchestrator, role files, hooks, templates, wrapper and a
#      venv of its own, and checks that it starts
#   2. Only then makes it live, by switching the ${RELAY_HOME}/current link
#      in one rename; a relay command or role already running keeps its own
#      version
#   3. Puts the version's role files in ~/.claude/agents/ for Claude Code
#   4. Links ~/.local/bin/relay to ${RELAY_HOME}/relay
#   5. Keeps the live version and the two before it, removing older ones
#      nothing still uses
#   The first run over an install copied in place moves it to this layout
#   and keeps its code as a version to roll back to (DEPLOYMENT.md).
#
# What it does NOT do:
#   - Register any repos, or set up their tests (`relay register` finds the
#     test command, `relay profile <alias> --accept` runs it once and records
#     it, and no task starts in a repo without that)
#   - Copy, change or restore the ledger, tasks/, locks/, registry.yaml or
#     config.yaml, which every version shares
#   - Write anywhere but ${RELAY_HOME}, ~/.claude/agents and ~/.local/bin
#   - Modify shell rc files

SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"

for arg in "$@"; do
    case "$arg" in
        *) echo "Unknown option: $arg"; exit 1 ;;
    esac
done

# The first Python that is new enough and whole. The python3 that comes with
# macOS is 3.9, and a Homebrew one can lose its XML library in an upgrade.
PYTHON=""
for name in python3 python3.14 python3.13 python3.12 python3.11; do
    if command -v "$name" >/dev/null 2>&1 &&
       "$name" -I -c 'import sys, pyexpat, sqlite3, venv; sys.exit(sys.version_info < (3, 11))' >/dev/null 2>&1; then
        PYTHON="$name"
        break
    fi
done
if [ -z "$PYTHON" ]; then
    echo "Error: Relay needs a working Python 3.11 or newer, and found none on PATH."
    if command -v python3 >/dev/null 2>&1; then
        echo "  python3 here is $(python3 --version 2>&1)."
    fi
    echo "  Install one from https://www.python.org/downloads/ or your package manager, then run ./setup.sh again."
    exit 1
fi

# -I: ignore PYTHON* variables and user packages (the installer needs only
# the standard library); -B: write no bytecode into this checkout.
exec "$PYTHON" -I -B "${SCRIPT_DIR}/orchestrator/install.py" --from "${SCRIPT_DIR}"
