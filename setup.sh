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
#   - Register any repos (use `relay register` for that)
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

if ! command -v python3 >/dev/null 2>&1; then
    echo "Error: python3 was not found on PATH. Relay needs Python 3.11 or newer."
    exit 1
fi

# -I: ignore PYTHON* variables and user packages (the installer needs only
# the standard library); -B: write no bytecode into this checkout.
exec python3 -I -B "${SCRIPT_DIR}/orchestrator/install.py" --from "${SCRIPT_DIR}"
