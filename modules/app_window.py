"""
Windows of the apps opened from the launcher: always full screen and without
window animations. Done by the window manager, so only on KDE (a KWin script
and its effects); other desktops are left as they are.
"""
import json
import os
import queue
import shutil
import subprocess
import sys
import tempfile
import threading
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


def _write(path, text):
    """False if it could not be written, as with the disk full."""
    try:
        path.write_text(text, encoding='utf-8')
        return True
    except OSError as e:
        print(f'[app_window] {path.name}: {e}')
        return False


# Once KWin lets an order time out, the next ones are sent from a thread, in the
# same order, until it answers again: waiting for each would freeze the launcher.
_late = queue.Queue()
_hung = threading.Event()


def _behind():
    return _hung.is_set() or _late.unfinished_tasks > 0


def _send(command):
    try:
        done = subprocess.run(command, capture_output=True, text=True, timeout=3)
    except subprocess.TimeoutExpired:
        _hung.set()
        return None
    except (OSError, subprocess.SubprocessError):
        done = None
    _hung.clear()
    return done.stdout.strip() if done and done.returncode == 0 else None


def _send_late():
    while True:
        command = _late.get()
        try:
            _send(command)
        finally:
            _late.task_done()


def _call(path, interface, method, *args):
    """The reply of a KWin D-Bus method, or None."""
    if not shutil.which('busctl'):
        return None
    command = ['busctl', '--user', 'call', 'org.kde.KWin', path, interface, method, *args]
    if not _behind():
        return _send(command)
    _late.put(command)
    if not any(t.name == 'kwin-late' for t in threading.enumerate()):
        threading.Thread(target=_send_late, name='kwin-late', daemon=True).start()
    return None


def _script(method, *args):
    return _call('/Scripting', 'org.kde.kwin.Scripting', method, *args) is not None


def _effect(method, name):
    return _call('/Effects', 'org.kde.kwin.Effects', method, 's', name)


def _run_script(path, name):
    _script('unloadScript', 's', name)          # left loaded by a crash
    late = _behind()
    loaded = _script('loadScript', 'ss', str(path), name)
    # sent late there is no reply to go by
    return (loaded or late or _behind()) and _script('start')


def start():
    """Before an app opens its window."""
    loaded = [e for e in EFFECTS if _effect('isEffectLoaded', e) == 'b true']
    if loaded:
        off = _state().read_text().split() if _state().exists() else []
        if _write(_state(), '\n'.join(dict.fromkeys(off + loaded))):       # else nobody would turn them on again
            for name in loaded:
                _effect('unloadEffect', name)
    return _run_script(SCRIPT, NAME)


def stop():
    """No app on screen: give the desktop its animations back."""
    _script('unloadScript', 's', NAME)
    _script('unloadScript', 's', RAISE_NAME)
    if _state().exists():
        replies = [_effect('loadEffect', name) for name in _state().read_text().split()]
        if not (None in replies and _behind()):     # not known to be back: asked again next time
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
    # in the place of the one that hides them
    return _write(path, PANELS_BACK_JS) and _run_script(path, PANELS_NAME)


def raise_app(pids, names):
    """Focus the window of an app again, leaving the launcher behind it."""
    path = _runtime() / 'freetvlauncher-raise.js'
    script = RAISE_JS % (json.dumps(list(pids)), json.dumps(list(names)))
    return _write(path, script) and _run_script(path, RAISE_NAME)


def raise_launcher():
    """Focus the launcher. KWin may ignore a window that asks for the focus itself."""
    path = _runtime() / 'freetvlauncher-back.js'
    return _write(path, BACK_JS) and _run_script(path, BACK_NAME)


def show_desktop():
    """Minimize every window. KWin does it with a script; on X11, wmctrl."""
    path = _runtime() / 'freetvlauncher-desktop.js'
    if _write(path, DESKTOP_JS) and _run_script(path, DESKTOP_NAME):
        return
    if os.environ.get('DISPLAY') and shutil.which('wmctrl'):
        subprocess.Popen(['wmctrl', '-k', 'on'], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


if __name__ == '__main__':          # from the service: before the launcher starts and once it ends
    in_desktop = (_runtime() / 'freetvlauncher-desktop').exists()
    hide_panels(sys.argv[1:] == ['hide-panels'] and not in_desktop)
    _late.join()                    # nobody waits for this one: what is left to send goes first
