"""
Windows of the apps opened from the launcher: always full screen and without
window animations. Done by the window manager, so only on KDE (a KWin script
and its effects); other desktops are left as they are.
"""
import json
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

SCRIPT = Path(__file__).with_suffix('.js')
NAME = 'freetvlauncher-apps'
RAISE_NAME = 'freetvlauncher-raise'
PROMPTS_SCRIPT = SCRIPT.with_name('app_prompts.js')
PROMPTS_NAME = 'freetvlauncher-prompts'
# activates the topmost window of one app
RAISE_JS = """
const pids = new Set(%s), names = new Set(%s);
const stack = workspace.stackingOrder;
for (let i = stack.length - 1; i >= 0; i--) {
    const w = stack[i];
    if (!w.managed || !w.normalWindow || w.caption === "FreeTVLauncher")
        continue;
    if (pids.has(w.pid) || names.has(String(w.resourceClass).toLowerCase())
            || names.has(String(w.desktopFileName).toLowerCase())) {
        w.minimized = false;
        workspace.activeWindow = w;
        break;
    }
}
"""
BACK_NAME = 'freetvlauncher-back'
BACK_JS = """
for (const w of (workspace.windowList ? workspace.windowList() : workspace.clientList()))
    if (w.normalWindow && w.caption === "FreeTVLauncher") {
        w.minimized = false;
        if (workspace.activeWindow !== undefined)
            workspace.activeWindow = w;
        else
            workspace.activeClient = w;
    }
"""
PANELS_SCRIPT = SCRIPT.with_name('app_panels.js')
PANELS_NAME = 'freetvlauncher-panels'
# undoes app_panels.js: the panels it hid are the transparent ones
PANELS_BACK_JS = """
for (const w of (workspace.windowList ? workspace.windowList() : workspace.clientList()))
    if (w.dock && w.opacity === 0) {
        w.opacity = 1;
        w.keepBelow = false;
    }
"""
DESKTOP_NAME = 'freetvlauncher-desktop'
# every window out of the way
DESKTOP_JS = """
for (const w of (workspace.windowList ? workspace.windowList() : workspace.clientList()))
    if (w.normalWindow && w.minimizable)
        w.minimized = true;
"""
# animations of a window opening, closing or changing size
EFFECTS = ('fade', 'fullscreen', 'maximize', 'scale', 'squash')


def _runtime():
    return Path(os.environ.get('XDG_RUNTIME_DIR') or tempfile.gettempdir())


def _state():
    """The effects turned off, kept in case the launcher dies with an app open."""
    return _runtime() / 'freetvlauncher-effects'


def _call(path, interface, method, *args):
    """The reply of a KWin D-Bus method, or None."""
    if not shutil.which('busctl'):
        return None
    command = ['busctl', '--user', 'call', 'org.kde.KWin', path, interface, method, *args]
    try:
        done = subprocess.run(command, capture_output=True, text=True, timeout=3)
    except (OSError, subprocess.SubprocessError):
        return None
    return done.stdout.strip() if done.returncode == 0 else None


def _script(method, *args):
    return _call('/Scripting', 'org.kde.kwin.Scripting', method, *args) is not None


def _effect(method, name):
    return _call('/Effects', 'org.kde.kwin.Effects', method, 's', name)


def _run_script(path, name):
    _script('unloadScript', 's', name)          # left loaded by a crash
    return _script('loadScript', 'ss', str(path), name) and _script('start')


def start():
    """Before an app opens its window."""
    loaded = [e for e in EFFECTS if _effect('isEffectLoaded', e) == 'b true']
    if loaded:
        off = _state().read_text().split() if _state().exists() else []
        _state().write_text('\n'.join(dict.fromkeys(off + loaded)))
        for name in loaded:
            _effect('unloadEffect', name)
    return _run_script(SCRIPT, NAME)


def stop():
    """No app on screen: give the desktop its animations back."""
    _script('unloadScript', 's', NAME)
    _script('unloadScript', 's', RAISE_NAME)
    if _state().exists():
        for name in _state().read_text().split():
            _effect('loadEffect', name)
        _state().unlink(missing_ok=True)


def guard_prompts(on):
    """Keep password dialogs in front of the launcher, while it runs."""
    if on:
        _run_script(PROMPTS_SCRIPT, PROMPTS_NAME)
    else:
        _script('unloadScript', 's', PROMPTS_NAME)


def hide_panels(on):
    """Keep the desktop's panels out of sight, or give them back."""
    if on:
        return _run_script(PANELS_SCRIPT, PANELS_NAME)
    path = _runtime() / 'freetvlauncher-panels.js'
    path.write_text(PANELS_BACK_JS, encoding='utf-8')
    return _run_script(path, PANELS_NAME)           # in the place of the one that hides them


def raise_app(pids, names):
    """Focus the window of an app again, leaving the launcher behind it."""
    path = _runtime() / 'freetvlauncher-raise.js'
    path.write_text(RAISE_JS % (json.dumps(list(pids)), json.dumps(list(names))), encoding='utf-8')
    return _run_script(path, RAISE_NAME)


def raise_launcher():
    """Focus the launcher. KWin may ignore a window that asks for the focus itself."""
    path = _runtime() / 'freetvlauncher-back.js'
    path.write_text(BACK_JS, encoding='utf-8')
    return _run_script(path, BACK_NAME)


def show_desktop():
    """Minimize every window. KWin does it with a script; on X11, wmctrl."""
    path = _runtime() / 'freetvlauncher-desktop.js'
    path.write_text(DESKTOP_JS, encoding='utf-8')
    if _run_script(path, DESKTOP_NAME):
        return
    if os.environ.get('DISPLAY') and shutil.which('wmctrl'):
        subprocess.Popen(['wmctrl', '-k', 'on'], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


if __name__ == '__main__':          # from the service: before the launcher starts and once it ends
    in_desktop = (_runtime() / 'freetvlauncher-desktop').exists()
    hide_panels(sys.argv[1:] == ['hide-panels'] and not in_desktop)
