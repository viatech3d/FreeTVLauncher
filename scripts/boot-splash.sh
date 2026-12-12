#!/usr/bin/env bash
# The FreeTVLauncher animation while the computer starts and switches off.
# Optional: install.sh does not touch it.
set -euo pipefail

usage() {
    cat <<USAGE
Usage: ${0} install | remove | status
  install  boot and switch off animation (Plymouth, asks for the password) and,
           on KDE Plasma, the same picture while the desktop starts
  remove   back to what there was before
  status   what is in use
USAGE
}

fail() { echo "Error: $*" >&2; exit 1; }
[ "$(id -u)" -ne 0 ] || fail "run as your user, without sudo"

APPDIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
SRC="$APPDIR/system/boot-splash"
CONFIG="${XDG_CONFIG_HOME:-$HOME/.config}"
DATA="${XDG_DATA_HOME:-$HOME/.local/share}"
STATE="$CONFIG/FreeTVLauncher"
BEFORE="$STATE/ksplash-before"
NAME=freetvlauncher
THEME="/usr/share/plymouth/themes/$NAME"
THEME_BEFORE="/etc/plymouth/$NAME-before"
SPLASH="$DATA/plasma/look-and-feel/$NAME"

# as_root <script>: from a terminal sudo asks; without one, the desktop's password dialog
as_root() {
    if [ -t 0 ]; then
        sudo sh "$1"
    else
        command -v pkexec >/dev/null || fail "run from a terminal: $0"
        pkexec sh "$1"
    fi
}

has_plasma() { command -v ksplashqml >/dev/null && command -v kwriteconfig6 >/dev/null; }

plymouth_module() {
    local dir
    dir="$(plymouth --get-splash-plugin-path 2>/dev/null || true)"
    [ -n "$dir" ] && [ -e "${dir%/}/script.so" ]
}

TMP="$(mktemp -d)"
trap 'rm -rf "$TMP"' EXIT

install_boot() {
    command -v plymouth >/dev/null || fail "Plymouth is not installed"
    plymouth_module || fail "Plymouth's \"script\" module is missing (package plymouth-plugin-script on some systems)"
    cat > "$TMP/root.sh" <<ROOT
set -e
rm -rf '$THEME'
install -d -m 755 '$THEME'
install -m 644 '$SRC'/plymouth/* '$THEME/'
if command -v update-initramfs >/dev/null && command -v update-alternatives >/dev/null; then
    # a low priority: without it the system's own theme comes back by itself
    update-alternatives --install /usr/share/plymouth/themes/default.plymouth default.plymouth '$THEME/$NAME.plymouth' 10
    update-alternatives --set default.plymouth '$THEME/$NAME.plymouth'
    update-initramfs -u
elif command -v plymouth-set-default-theme >/dev/null; then
    [ "\$(plymouth-set-default-theme)" = $NAME ] || plymouth-set-default-theme > '$THEME_BEFORE'
    plymouth-set-default-theme -R $NAME
else
    echo "No known way to choose the Plymouth theme here" >&2
    exit 1
fi
ROOT
    as_root "$TMP/root.sh"
}

remove_boot() {
    [ -e "$THEME" ] || return 0
    cat > "$TMP/root.sh" <<ROOT
set -e
if command -v update-initramfs >/dev/null && command -v update-alternatives >/dev/null; then
    update-alternatives --remove default.plymouth '$THEME/$NAME.plymouth'
    rm -rf '$THEME'
    update-initramfs -u
else
    before="\$(cat '$THEME_BEFORE' 2>/dev/null || true)"
    plymouth-set-default-theme -R "\${before:-details}"
    rm -rf '$THEME' '$THEME_BEFORE'
fi
ROOT
    as_root "$TMP/root.sh"
}

ksplash() { kreadconfig6 --file ksplashrc --group KSplash --key "$1"; }

install_desktop() {
    rm -rf "$SPLASH"
    mkdir -p "$SPLASH" "$STATE"
    cp -r "$SRC"/ksplash/. "$SPLASH/"
    mkdir -p "$SPLASH/contents/splash/images"
    cp "$SRC"/plymouth/logo.png "$SRC"/plymouth/loop-*.png "$SPLASH/contents/splash/images/"
    if [ "$(ksplash Theme)" != "$NAME" ]; then
        printf '%s\n%s\n' "$(ksplash Theme)" "$(ksplash Engine)" > "$BEFORE"
    fi
    kwriteconfig6 --file ksplashrc --group KSplash --key Theme "$NAME"
    kwriteconfig6 --file ksplashrc --group KSplash --key Engine KSplashQML
}

remove_desktop() {
    local key value n=1
    if [ "$(ksplash Theme)" = "$NAME" ]; then
        for key in Theme Engine; do
            value="$(sed -n "${n}p" "$BEFORE" 2>/dev/null || true)"
            if [ -n "$value" ]; then
                kwriteconfig6 --file ksplashrc --group KSplash --key "$key" "$value"
            else
                kwriteconfig6 --file ksplashrc --group KSplash --key "$key" --delete
            fi
            n=$((n + 1))
        done
    fi
    rm -rf "$SPLASH" "$BEFORE"
}

case "${1:-}" in
    install)
        echo "Boot and switch off"
        install_boot
        if has_plasma; then
            echo "Desktop start"
            install_desktop
        fi
        echo "Done. Restart to see it. To go back: $0 remove"
        ;;
    remove)
        remove_boot
        if has_plasma; then remove_desktop; fi
        echo "Done."
        ;;
    status)
        echo "Boot: $(readlink -f /usr/share/plymouth/themes/default.plymouth 2>/dev/null || echo unknown)"
        if has_plasma; then echo "Desktop start: $(ksplash Theme)"; fi
        ;;
    -h|--help) usage ;;
    *) usage >&2; exit 2 ;;
esac
