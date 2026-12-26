#!/usr/bin/env bash
# An update cut short (no power, full disk, session closed) leaves files of two
# versions. modules/updater.py notes what it is about to change, install.sh forgets it
# once everything is in place, and this puts the previous version back meanwhile.
#   recover-update.sh start           before the launcher starts: undo it if there is one
#   recover-update.sh undo [FOLDER]   the same, for whoever holds the lock already
#   recover-update.sh done            the update ended well: forget it
#
# In a git clone, .git/freetvlauncher-update/commits holds "<old> <new>". Otherwise,
# .update has: old/ (files to put back), added (files to delete), new-version.json and
# ready, written last: without it nothing was touched.
set -euo pipefail

APPDIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
[ -z "${2:-}" ] || APPDIR="$2"

_git() { git -C "$APPDIR" --literal-pathspecs "$@"; }

undo_git() {
    local dir old new head name info was is kept
    [ -s "$STATE/commits" ] || return 0             # nothing was touched yet, or it was over
    dir="$(_git rev-parse --absolute-git-dir)"
    old='' new=''
    read -r old new < "$STATE/commits" || true
    if ! _git cat-file -e "$old^{commit}" 2>/dev/null || ! _git cat-file -e "$new^{commit}" 2>/dev/null; then
        return 0                        # not written whole: nothing was touched yet
    fi
    head="$(_git rev-parse HEAD)"
    if [ "$head" != "$old" ] && [ "$head" != "$new" ]; then
        return 0                        # moved by hand since then
    fi
    echo "Undoing an unfinished update"
    # left by a git that was killed: they would block every update from now on
    rm -f "$dir/index.lock" "$dir/HEAD.lock" "$dir/refs/heads/main.lock" "$dir/refs/freetvlauncher/installed.lock"
    if ! _git ls-files >/dev/null 2>&1; then
        rm -f "$dir/index"
        _git read-tree "$old"
    fi
    # Files to put back that are of neither version were edited after the cut: kept apart.
    # Moved inside the same disk, so that a full one does not matter
    kept="$dir/freetvlauncher-edited/$(date +%Y%m%d-%H%M%S)"
    _git diff --no-renames --raw --no-abbrev -z --diff-filter=a "$old" "$new" > "$STATE/raw"
    while IFS= read -r -d '' info && IFS= read -r -d '' name; do
        read -r _ _ was is _ <<< "$info"
        if [ ! -f "$APPDIR/$name" ] || [ ! -s "$APPDIR/$name" ]; then continue; fi
        case "$(_git hash-object -- "$APPDIR/$name")" in "$was"|"$is") continue ;; esac
        mkdir -p "$(dirname "$kept/$name")"
        mv -f "$APPDIR/$name" "$kept/$name"
        echo "Edited file kept in $kept/$name"
    done < "$STATE/raw"
    # only what the update changes: other files edited by the user stay as they are
    _git diff --no-renames --name-only -z --diff-filter=a "$old" "$new" > "$STATE/changed"
    _git diff --no-renames --name-only -z --diff-filter=A "$old" "$new" > "$STATE/added"
    if [ -s "$STATE/changed" ]; then
        _git checkout --quiet "$old" --pathspec-from-file="$STATE/changed" --pathspec-file-nul
    fi
    while IFS= read -r -d '' name; do
        _git rm --quiet --cached --ignore-unmatch -- "$name"
        # a file of the user's in the way of the update is not the update's; one it left
        # half written is, and would be in the way of the next
        if [ -f "$APPDIR/$name" ] && { [ ! -s "$APPDIR/$name" ] ||
                [ "$(_git hash-object -- "$APPDIR/$name")" = "$(_git rev-parse "$new:$name")" ] ||
                cmp -s -n "$(stat -c %s "$APPDIR/$name")" "$APPDIR/$name" <(_git cat-file blob "$new:$name"); }; then
            rm -f "$APPDIR/$name"
        fi
    done < "$STATE/added"
    [ "$head" = "$old" ] || _git update-ref HEAD "$old"
}

undo_package() {
    local name
    [ -e "$STATE/ready" ] || return 0                   # nothing was touched yet, or it was over
    [ -e "$STATE/old/version.json" ] || return 0        # the last to go back: nothing left to do
    if ! cmp -s "$APPDIR/version.json" "$STATE/new-version.json" &&
            ! cmp -s "$APPDIR/version.json" "$STATE/old/version.json"; then
        return 0                        # another version installed by hand since then
    fi
    echo "Undoing an unfinished update"
    # moved, not copied: it needs no room in the disk, and goes on where it was cut.
    # version.json, which tells where this is, after the rest
    (cd "$STATE/old" && find . -type f ! -path ./version.json -print0) |
        while IFS= read -r -d '' name; do
            mkdir -p "$(dirname "$APPDIR/$name")"
            mv -f "$STATE/old/$name" "$APPDIR/$name"
        done
    while IFS= read -r name; do
        [ -z "$name" ] || rm -f "$APPDIR/$name"
    done < "$STATE/added"
    mv -f "$STATE/old/version.json" "$APPDIR/version.json"
}

# What says there is something to undo goes first: cut half way through deleting, the
# rest would pass for an update to undo.
forget() {
    sync
    rm -f "$STATE/ready" "$STATE/commits"
    sync
    rm -rf "$STATE"
}

undo() {
    [ -d "$STATE" ] || return 0
    if [ "$KIND" = git ]; then undo_git; else undo_package; fi
    forget
}

main() {
    if [ -e "$APPDIR/.git" ]; then
        KIND=git
        STATE="$APPDIR/.git/freetvlauncher-update"
        [ -d "$APPDIR/.git" ] || STATE="$(_git rev-parse --absolute-git-dir)/freetvlauncher-update"
    else
        KIND=package
        STATE="$APPDIR/.update"
    fi
    case "${1:-}" in
        start)
            [ -d "$STATE" ] || return 0
            exec 8<"$APPDIR"
            flock -n 8 || return 0          # not cut short: under way
            undo
            # the dependencies and services may be of the other version too
            FREETVLAUNCHER_LOCK=8 timeout 600 bash "$APPDIR/scripts/install.sh" </dev/null ||
                echo "Warning: the previous version was not installed again in full"
            ;;
        undo) undo ;;
        done)
            [ ! -d "$STATE" ] || forget
            ;;
        *) echo "Usage: $0 start | undo [FOLDER] | done" >&2; return 2 ;;
    esac
}

# read whole before it starts: it may be one of the files it replaces
main "$@"; exit
