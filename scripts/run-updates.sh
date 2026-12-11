#!/usr/bin/env bash
# Scripts that came with a version, each run once. See scripts/updates/README.md.
#   run-updates.sh user              run the pending ones of scripts/updates
#   run-updates.sh pending-system    list the pending ones of system/updates
#   run-updates.sh done-system NAME  note one of those as run (install.sh runs them, as root)
set -euo pipefail

APPDIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
STATE="${XDG_CONFIG_HOME:-$HOME/.config}/FreeTVLauncher"
DONE="$STATE/updates-done"

is_done() { grep -qxF "$1" "$DONE" 2>/dev/null; }
note() { mkdir -p "$STATE"; is_done "$1" || echo "$1" >> "$DONE"; }

# pending <folder> <kind>: names of the scripts not run yet, in order
pending() {
    local f
    for f in "$APPDIR/$1"/[0-9]*.sh; do
        [ -f "$f" ] || continue
        is_done "$2/${f##*/}" || echo "${f##*/}"
    done
}

case "${1:-}" in
    user)
        for name in $(pending scripts/updates user); do
            echo "  $name"
            APPDIR="$APPDIR" bash "$APPDIR/scripts/updates/$name" </dev/null
            note "user/$name"
        done
        ;;
    pending-system) pending system/updates system ;;
    done-system) note "system/${2:?name}" ;;
    *) echo "Usage: $0 user | pending-system | done-system NAME" >&2; exit 2 ;;
esac
