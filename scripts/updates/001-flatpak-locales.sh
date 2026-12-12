#!/usr/bin/env bash
# The store used to install flatpaks with the English locale only: fetch the ones of
# the user's languages, which flatpak takes from the environment.
command -v flatpak >/dev/null || exit 0
mapfile -t refs < <(flatpak list --user --runtime --all --columns=ref 2>/dev/null | grep -F .Locale/ || true)
[ "${#refs[@]}" -gt 0 ] || exit 0
timeout 600 flatpak update --user -y --noninteractive "${refs[@]}" ||
    echo "Warning: could not update the languages of the apps"
