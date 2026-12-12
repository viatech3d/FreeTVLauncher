#!/usr/bin/env bash
# The boot animation, on new and existing installations. Not essential: where it
# cannot be installed, the rest goes on. Once removed, updates do not bring it back.
splash="$APPDIR/scripts/boot-splash.sh"
if bash "$splash" boot </dev/null; then
    # the runtime folder leads to the open desktop, for its wallpaper
    runuser -u "$TARGET_USER" -- env HOME="$TARGET_HOME" XDG_RUNTIME_DIR="/run/user/$(id -u "$TARGET_USER")" bash "$splash" desktop </dev/null ||
        echo "Warning: no animation while the desktop starts"
else
    echo "Warning: no boot animation"
fi
exit 0
