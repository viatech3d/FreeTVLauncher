#!/usr/bin/env bash
# The FreeTVLauncher animation while the computer starts and switches off.
# install.sh --system installs it once (system/updates/001-boot-splash.sh).
set -euo pipefail

usage() {
    cat <<USAGE
Usage: ${0} install | remove | status
  install  boot and switch off animation (Plymouth, asks for the password) and,
           on KDE Plasma, the same picture while the desktop starts, and a
           black wallpaper
  remove   back to what there was before
  status   what is in use
USAGE
}

fail() { echo "Error: $*" >&2; exit 1; }
# boot and unboot are the parts for root, used by the others
case "${1:-}" in
    boot|unboot) [ "$(id -u)" -eq 0 ] || fail "$1 needs root" ;;
    *) [ "$(id -u)" -ne 0 ] || fail "run as your user, without sudo" ;;
esac

APPDIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
SRC="$APPDIR/system/boot-splash"
CONFIG="${XDG_CONFIG_HOME:-$HOME/.config}"
DATA="${XDG_DATA_HOME:-$HOME/.local/share}"
STATE="$CONFIG/FreeTVLauncher"
BEFORE="$STATE/ksplash-before"
WALLPAPER_BEFORE="$STATE/wallpaper-before"
NAME=freetvlauncher
THEME="/usr/share/plymouth/themes/$NAME"
THEME_BEFORE="/etc/plymouth/$NAME-before"
SPLASH="$DATA/plasma/look-and-feel/$NAME"

# as_root <part>: from a terminal sudo asks; without one, the desktop's password dialog
as_root() {
    if [ -t 0 ]; then
        sudo bash "$APPDIR/scripts/boot-splash.sh" "$1"
    else
        command -v pkexec >/dev/null || fail "run from a terminal: $0"
        pkexec bash "$APPDIR/scripts/boot-splash.sh" "$1"
    fi
}

has_plasma() { command -v ksplashqml >/dev/null && command -v kwriteconfig6 >/dev/null; }

has_module() {
    local dir
    dir="$(plymouth --get-splash-plugin-path 2>/dev/null || true)"
    [ -n "$dir" ] && [ -e "${dir%/}/script.so" ]
}

# Ubuntu and its family choose the theme with update-alternatives; the rest, with Plymouth's own command
has_alternatives() { update-alternatives --query default.plymouth >/dev/null 2>&1; }

install_boot() {
    command -v plymouth >/dev/null || fail "Plymouth is not installed"
    if ! has_module && command -v dnf >/dev/null; then
        dnf install -y plymouth-plugin-script || true
    fi
    has_module || fail "Plymouth's \"script\" module is missing"
    has_alternatives || command -v plymouth-set-default-theme >/dev/null ||
        fail "no known way to choose the Plymouth theme here"
    rm -rf "$THEME"
    install -d -m 755 "$THEME"
    install -m 644 "$SRC"/plymouth/* "$THEME/"
    if has_alternatives; then
        # a low priority: without it the system's own theme comes back by itself
        update-alternatives --install /usr/share/plymouth/themes/default.plymouth default.plymouth "$THEME/$NAME.plymouth" 10
        update-alternatives --set default.plymouth "$THEME/$NAME.plymouth"
        update-initramfs -u
    else
        local before
        before="$(plymouth-set-default-theme)"
        mkdir -p "${THEME_BEFORE%/*}"
        [ "$before" = "$NAME" ] || echo "$before" > "$THEME_BEFORE"
        plymouth-set-default-theme -R "$NAME"
    fi
}

remove_boot() {
    if has_alternatives; then
        update-alternatives --remove default.plymouth "$THEME/$NAME.plymouth"
        rm -rf "$THEME"
        update-initramfs -u
    else
        local before
        before="$(cat "$THEME_BEFORE" 2>/dev/null || true)"
        if [ "$(plymouth-set-default-theme)" = "$NAME" ]; then
            plymouth-set-default-theme -R "${before:-details}"
        fi
        rm -rf "$THEME" "$THEME_BEFORE"
    fi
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

# plasma <script>: run it in the desktop that is open, print what it prints
plasma() {
    local out
    out="$(busctl --user call org.kde.plasmashell /PlasmaShell org.kde.PlasmaShell evaluateScript s "$1" 2>/dev/null)" || return 1
    out="${out#s \"}"
    echo "${out%\"}"
}

# The desktop is seen for a moment before the launcher: black, as the animation
black_wallpaper() {
    local before
    # one "screen=wallpaper=color" for each desktop
    before="$(plasma 'for (const d of desktops()) {
        d.currentConfigGroup = ["Wallpaper", "org.kde.color", "General"];
        print([d.id, d.wallpaperPlugin, d.readConfig("Color", "")].join("=") + " "); }')" || return 1
    [ -e "$WALLPAPER_BEFORE" ] || echo "$before" > "$WALLPAPER_BEFORE"
    plasma 'for (const d of desktops()) {
        d.wallpaperPlugin = "org.kde.color";
        d.currentConfigGroup = ["Wallpaper", "org.kde.color", "General"];
        d.writeConfig("Color", "0,0,0"); }' >/dev/null
}

# Only where it is still the black one: another chosen since then stays
restore_wallpaper() {
    local before
    [ -e "$WALLPAPER_BEFORE" ] || return 0
    before="$(tr -cd 'A-Za-z0-9._,#= -' < "$WALLPAPER_BEFORE")"
    plasma "for (const one of '$before'.trim().split(' ')) {
        const [id, plugin, color] = one.split('=');
        const d = desktopById(id);
        if (!d || !plugin || d.wallpaperPlugin != 'org.kde.color') continue;
        d.currentConfigGroup = ['Wallpaper', 'org.kde.color', 'General'];
        if (d.readConfig('Color', '') != '0,0,0') continue;
        if (color) d.writeConfig('Color', color);
        d.wallpaperPlugin = plugin; }" >/dev/null || return 1
    rm -f "$WALLPAPER_BEFORE"
}

case "${1:-}" in
    install)
        echo "Boot and switch off"
        as_root boot
        bash "$APPDIR/scripts/boot-splash.sh" desktop
        echo "Done. Restart to see it. To go back: $0 remove"
        ;;
    remove)
        [ ! -e "$THEME" ] || as_root unboot
        if has_plasma; then
            remove_desktop
            restore_wallpaper || echo "Warning: could not put the wallpaper back, is Plasma running?"
        fi
        echo "Done."
        ;;
    boot) install_boot ;;
    unboot) remove_boot ;;
    desktop)
        if has_plasma; then
            echo "Desktop start"
            install_desktop
            black_wallpaper || echo "Warning: Plasma is not running. For a black wallpaper, run in the desktop: $0 desktop"
        fi
        ;;
    status)
        echo "Boot: $(readlink -f /usr/share/plymouth/themes/default.plymouth 2>/dev/null || echo unknown)"
        if has_plasma; then echo "Desktop start: $(ksplash Theme)"; fi
        ;;
    -h|--help) usage ;;
    *) usage >&2; exit 2 ;;
esac
