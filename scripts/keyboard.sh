#!/usr/bin/env bash
# On-screen keyboard, started by the compositor as its input method.
APPDIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$APPDIR" && exec "$APPDIR/venv/bin/python3" -m modules.keyboard "$@"
