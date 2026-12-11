#!/usr/bin/env bash
# Runs FreeTVLauncher inside its virtual environment.
APPDIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"

if [ ! -f "$APPDIR/venv/bin/activate" ]; then
    echo "Error: not installed, run $APPDIR/scripts/install.sh" >&2
    exit 1
fi

source "$APPDIR/venv/bin/activate"
cd "$APPDIR"
exec python3 FreeTVLauncher.py "$@"
