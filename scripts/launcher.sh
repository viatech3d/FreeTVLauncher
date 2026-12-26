#!/usr/bin/env bash
# Runs FreeTVLauncher inside its virtual environment.
APPDIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"

# An update cut short is undone first: half of each version may not even start
bash "$APPDIR/scripts/recover-update.sh" start || echo "Warning: could not undo the unfinished update" >&2

if [ ! -f "$APPDIR/venv/bin/activate" ]; then
    echo "Error: not installed, run $APPDIR/scripts/install.sh" >&2
    exit 1
fi

# shellcheck source=/dev/null
source "$APPDIR/venv/bin/activate"
cd "$APPDIR" || exit 1
exec python3 FreeTVLauncher.py "$@"
