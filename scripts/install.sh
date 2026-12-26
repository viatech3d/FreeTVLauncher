#!/usr/bin/env bash
# FreeTVLauncher installer. Safe to run again after an update.
set -euo pipefail

usage() {
    cat <<USAGE
Usage: ${0} [--kiosk] [--system]
  (none)    app and menu entry
  --kiosk   also start with the session (user service, helper scripts)
  --system  also remote Home/Menu buttons, keyboard lock, game save states,
            gamepad vibration, system updates and boot animation (sudo);
            scripts/boot-splash.sh remove takes the animation away
USAGE
}

fail() { echo "Error: $*" >&2; exit 1; }

KIOSK=0
SYSTEM=0
for arg in "$@"; do
    case "$arg" in
        --kiosk) KIOSK=1 ;;
        --system) KIOSK=1; SYSTEM=1 ;;
        -h|--help) usage; exit 0 ;;
        *) usage >&2; exit 2 ;;
    esac
done
[ "$(id -u)" -ne 0 ] || fail "run as your user, without sudo"

APPDIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
SYS="$APPDIR/system"
CONFIG="${XDG_CONFIG_HOME:-$HOME/.config}"
DATA="${XDG_DATA_HOME:-$HOME/.local/share}"
BIN="$HOME/.local/bin"
# An existing kiosk is updated too
[ ! -e "$CONFIG/systemd/user/freetvlauncher.service" ] || KIOSK=1

# One at a time: the launcher may be updating itself. The lock is on the folder; who
# starts this with it taken already passes its file descriptor. Kept in 9.
if [ -n "${FREETVLAUNCHER_LOCK:-}" ]; then
    if [ "$FREETVLAUNCHER_LOCK" != 9 ]; then
        exec 9<&"$FREETVLAUNCHER_LOCK" {FREETVLAUNCHER_LOCK}<&-
    fi
else
    exec 9<"$APPDIR"
    flock -n 9 || fail "another installation or update is running"
    bash "$APPDIR/scripts/recover-update.sh" undo
fi
unset FREETVLAUNCHER_LOCK

# in_unit <template> <value>: the value for a sed replacement; % is special in a systemd unit
in_unit() {
    local value="$2"
    [[ $1 != *.service ]] || value="${value//%/%%}"
    printf '%s' "$value" | sed 's/[\\&|]/\\&/g'
}

# render <template> <destination>
render() {
    sed -e "s|@APPDIR@|$(in_unit "$1" "$APPDIR")|g" -e "s|@USER@|$(id -un)|g" \
        -e "s|@UID@|$(id -u)|g" -e "s|@HOME@|$(in_unit "$1" "$HOME")|g" "$1" > "$2"
}

# quote <text>: in single quotes, for another shell
quote() { printf '%s' "$1" | sed "s/'/'\\\\''/g; 1s/^/'/; \$s/\$/'/"; }

install_packages() {
    if command -v apt-get >/dev/null; then
        # one broken repository must not keep the rest from installing
        sudo apt-get update || echo "Warning: could not update the package lists"
        sudo apt-get install -y "$@"
    elif command -v dnf >/dev/null; then
        sudo dnf install -y "$@"
    elif command -v pacman >/dev/null; then
        sudo pacman -S --needed --noconfirm "$@"
    elif command -v zypper >/dev/null; then
        sudo zypper --non-interactive install "$@"
    else
        return 1
    fi
}

has_libmpv() {
    local libs
    libs="$(PATH="$PATH:/sbin:/usr/sbin" ldconfig -p 2>/dev/null || true)"
    [[ $libs == *libmpv.so* ]]
}

echo "Python"
command -v python3 >/dev/null || fail "python3 not found"
python3 -c 'import sys; sys.exit(sys.version_info < (3, 10))' || fail "Python 3.10 or higher required"
if ! python3 -c 'import venv, ensurepip' 2>/dev/null; then
    install_packages python3-venv || fail "install python3-venv"
fi

echo "libmpv"
if ! has_libmpv; then
    if command -v apt-get >/dev/null; then
        install_packages libmpv2 || install_packages libmpv1 || true
    elif command -v dnf >/dev/null; then
        install_packages mpv-libs || true
    else
        install_packages mpv || true
    fi
    has_libmpv || echo "Warning: libmpv missing, no video wallpapers"
fi

echo "Audio tools"
if ! command -v pactl >/dev/null; then
    if command -v pacman >/dev/null; then
        install_packages libpulse || true
    else
        install_packages pulseaudio-utils || true
    fi
    command -v pactl >/dev/null || echo "Warning: pactl missing, no volume indicator for external changes"
fi

# Qt needs it on X11 / XWayland (volume indicator above apps)
if ! PATH="$PATH:/sbin:/usr/sbin" ldconfig -p 2>/dev/null | grep libxcb-cursor >/dev/null; then
    if command -v apt-get >/dev/null || command -v zypper >/dev/null; then
        install_packages libxcb-cursor0 || true
    else
        install_packages xcb-util-cursor || true
    fi
fi

echo "Flatpak"
command -v flatpak >/dev/null || install_packages flatpak || true
if command -v flatpak >/dev/null; then
    # 9<&-: what it leaves running must not keep the lock
    flatpak remote-add --user --if-not-exists flathub https://dl.flathub.org/repo/flathub.flatpakrepo 9<&- ||
        echo "Warning: could not add Flathub"
else
    echo "Warning: flatpak missing, no store"
fi

echo "Dependencies"
PY="$APPDIR/venv/bin/python"
# Keep a working environment; rebuild a missing or broken one
"$PY" -c 'import sys' 2>/dev/null || python3 -m venv --clear "$APPDIR/venv"
"$PY" -m pip --version >/dev/null 2>&1 || "$PY" -m ensurepip >/dev/null
"$PY" -m pip install -q -r "$APPDIR/requirements.txt"

echo "Menu entry"
mkdir -p "$DATA/applications"
render "$SYS/desktop/freetvlauncher.desktop" "$DATA/applications/freetvlauncher.desktop"

if command -v gnome-shell >/dev/null; then
    echo "GNOME extension"
    ext="$DATA/gnome-shell/extensions/cursor-hide@freetvlauncher"
    mkdir -p "$ext"
    install -m 644 "$SYS"/gnome-extension/* "$ext/"
    echo "Log out and back in to hide the pointer over apps"
fi

if [ "$KIOSK" -eq 1 ]; then
    echo "Kiosk"
    mkdir -p "$BIN" "$CONFIG/systemd/user"
    listener=freetvlauncher-home-listener.py
    changed=0
    for script in "$listener" freetvlauncher-keylock.py; do
        cmp -s "$SYS/bin/$script" "$BIN/$script" || changed=1
    done
    install -m 755 "$SYS"/bin/freetvlauncher-* "$BIN/"
    render "$SYS/systemd/user/freetvlauncher.service" "$CONFIG/systemd/user/freetvlauncher.service"
    systemctl --user daemon-reload
    systemctl --user enable freetvlauncher.service
    # The remote buttons service runs as this user: killed, systemd starts it
    # again with the new script. No password needed.
    if [ "$changed" -eq 1 ]; then
        pkill -KILL -u "$(id -u)" -f "$BIN/$listener" || true
    fi
fi

echo "Update scripts"
bash "$APPDIR/scripts/run-updates.sh" user 9<&-
# Everything in place: an update cut from here on is not undone
bash "$APPDIR/scripts/recover-update.sh" 'done'

if [ "$SYSTEM" -eq 1 ]; then
    echo "System services"
    TMP="$(mktemp -d)"
    trap 'rm -rf "$TMP"' EXIT
    # Everything that needs root goes in one step: a single password prompt
    echo "set -e" > "$TMP/root.sh"
    for unit in freetvlauncher-remote-home.service freetvlauncher-system-update.service; do
        render "$SYS/systemd/system/$unit" "$TMP/$unit"
        echo "install -m 644 $(quote "$TMP/$unit") /etc/systemd/system/$unit" >> "$TMP/root.sh"
    done
    rules=50-freetvlauncher-system-update.rules
    render "$SYS/polkit/$rules" "$TMP/$rules"
    uinput=60-freetvlauncher-uinput.rules
    install -m 644 "$SYS/udev/$uinput" "$TMP/$uinput"
    gamepad=61-freetvlauncher-gamepad.rules
    install -m 644 "$SYS/udev/$gamepad" "$TMP/$gamepad"
    btwake=62-freetvlauncher-bluetooth-wake.rules
    install -m 644 "$SYS/udev/$btwake" "$TMP/$btwake"
    cat >> "$TMP/root.sh" <<ROOT
mkdir -p /etc/polkit-1/rules.d /etc/udev/rules.d /etc/modules-load.d
install -m 644 $(quote "$TMP/$rules") /etc/polkit-1/rules.d/$rules
install -m 644 $(quote "$TMP/$uinput") /etc/udev/rules.d/$uinput
install -m 644 $(quote "$TMP/$gamepad") /etc/udev/rules.d/$gamepad
install -m 644 $(quote "$TMP/$btwake") /etc/udev/rules.d/$btwake
echo uinput > /etc/modules-load.d/freetvlauncher.conf
modprobe uinput || true
udevadm control --reload
udevadm trigger --action=change --sysname-match=uinput
udevadm trigger --action=add --subsystem-match=hid --sysname-match='0003:0810:0003.*'
udevadm trigger --action=add --subsystem-match=usb --attr-match=bDeviceClass=e0 --attr-match=bDeviceSubClass=01
systemctl daemon-reload
systemctl enable freetvlauncher-remote-home.service
systemctl restart freetvlauncher-remote-home.service
ROOT
    root_updates="$(bash "$APPDIR/scripts/run-updates.sh" pending-system)"
    for name in $root_updates; do
        install -m 755 "$SYS/updates/$name" "$TMP/$name"
        echo "APPDIR=$(quote "$APPDIR") TARGET_USER='$(id -un)' TARGET_HOME=$(quote "$HOME") bash $(quote "$TMP/$name")" >> "$TMP/root.sh"
    done
    # From a terminal sudo asks; from the app, the desktop's password dialog
    if [ -t 0 ]; then
        sudo sh "$TMP/root.sh"
    else
        command -v pkexec >/dev/null || fail "run from a terminal: $0 --system"
        pkexec sh "$TMP/root.sh"
    fi
    for name in $root_updates; do
        bash "$APPDIR/scripts/run-updates.sh" done-system "$name"
    done
fi

echo
if [ "$KIOSK" -eq 1 ]; then
    echo "Done. Start: systemctl --user restart freetvlauncher"
else
    echo "Done. Start: $APPDIR/scripts/launcher.sh"
fi
