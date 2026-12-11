"""
Hides the mouse pointer when it is left alone, over every app, and shows it
again when it moves. Only whoever draws the screen can do that:

  X11, any desktop  - a helper process of this module, through XFixes
  KDE Wayland       - KWin's own "Hide Cursor" effect (Plasma 6.1)
  Sway, Hyprland    - their own setting
  GNOME Wayland     - our shell extension (system/gnome-extension)
  anything else     - only inside the launcher

What is changed in the desktop is kept on disk and given back on quit.
"""
import ctypes
import ctypes.util
import json
import os
import shutil
import subprocess
import sys
import time
from ctypes import byref, c_char_p, c_int, c_uint, c_ulong, c_void_p
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
EXTENSION = 'cursor-hide@freetvlauncher'
POLL_S = 0.1


def _run(*cmd):
    return subprocess.run(cmd, capture_output=True, text=True, timeout=3, check=True).stdout.strip()


class _Plasma:
    KEYS = (('Effect-hidecursor', 'InactivityDuration'), ('Plugins', 'hidecursorEnabled'))

    def __init__(self):
        v = os.environ.get('KDE_SESSION_VERSION', '6')
        self.reader = shutil.which(f'kreadconfig{v}')
        self.writer = shutil.which(f'kwriteconfig{v}')

    def available(self):
        return bool(self.reader and self.writer and shutil.which('busctl'))

    def read(self):
        return {f'{g}/{k}': _run(self.reader, '--file', 'kwinrc', '--group', g, '--key', k) for g, k in self.KEYS}

    def _write(self, group, key, value):
        _run(self.writer, '--file', 'kwinrc', '--group', group, '--key', key,
             *((value,) if value else ('--delete',)))

    @staticmethod
    def _effect(method):
        _run('busctl', '--user', 'call', 'org.kde.KWin', '/Effects', 'org.kde.kwin.Effects', method, 's', 'hidecursor')

    def apply(self, seconds, old):
        for (group, key), value in zip(self.KEYS, (str(seconds), 'true')):
            self._write(group, key, value)
        self._effect('loadEffect')
        self._effect('reconfigureEffect')

    def restore(self, old):
        for group, key in self.KEYS:
            self._write(group, key, old.get(f'{group}/{key}'))
        self._effect('reconfigureEffect' if old.get('Plugins/hidecursorEnabled') == 'true' else 'unloadEffect')


class _Sway:
    def available(self):
        return bool(shutil.which('swaymsg'))

    def read(self):
        return {}               # cannot be asked; its default is never

    def apply(self, seconds, old):
        _run('swaymsg', 'seat', '*', 'hide_cursor', str(seconds * 1000))

    def restore(self, old):
        _run('swaymsg', 'seat', '*', 'hide_cursor', '0')


class _Hyprland:
    OPTION = 'cursor:inactive_timeout'

    def available(self):
        return bool(shutil.which('hyprctl'))

    def read(self):
        value = json.loads(_run('hyprctl', '-j', 'getoption', self.OPTION))
        return {'timeout': value.get('float', value.get('int', 0))}

    def apply(self, seconds, old):
        _run('hyprctl', 'keyword', self.OPTION, str(seconds))

    def restore(self, old):
        _run('hyprctl', 'keyword', self.OPTION, str(old.get('timeout', 0)))


class _Gnome:
    def available(self):
        data = Path(os.environ.get('XDG_DATA_HOME') or Path.home() / '.local' / 'share')
        return bool(shutil.which('gnome-extensions')
                    and (data / 'gnome-shell' / 'extensions' / EXTENSION).is_dir())

    def read(self):
        return {'enabled': EXTENSION in _run('gnome-extensions', 'list', '--enabled').split()}

    def apply(self, seconds, old):
        config = Path(os.environ.get('XDG_CONFIG_HOME') or Path.home() / '.config') / 'FreeTVLauncher'
        config.mkdir(parents=True, exist_ok=True)
        (config / 'cursor_seconds').write_text(f'{seconds}\n')
        _run('gnome-extensions', 'enable', EXTENSION)

    def restore(self, old):
        if not old.get('enabled'):
            _run('gnome-extensions', 'disable', EXTENSION)


class _X11:
    """No setting to keep: the server shows the pointer when the helper ends."""

    def __init__(self):
        self.process = None

    def available(self):
        return bool(ctypes.util.find_library('Xfixes'))

    def read(self):
        return {}

    def apply(self, seconds, old):
        self.restore(old)
        self.process = subprocess.Popen([sys.executable, '-m', 'modules.cursor', str(seconds)], cwd=ROOT)

    def restore(self, old):
        if self.process:
            self.process.terminate()
            self.process.wait(timeout=3)
            self.process = None


def _backend():
    env = os.environ
    desktops = env.get('XDG_CURRENT_DESKTOP', '').upper().split(':')
    if env.get('WAYLAND_DISPLAY'):
        if env.get('SWAYSOCK'):
            make = _Sway
        elif env.get('HYPRLAND_INSTANCE_SIGNATURE'):
            make = _Hyprland
        elif 'KDE' in desktops:
            make = _Plasma
        elif 'GNOME' in desktops:
            make = _Gnome
        else:
            return None
    elif env.get('DISPLAY'):
        make = _X11
    else:
        return None
    backend = make()
    return backend if backend.available() else None


class CursorHider:
    def __init__(self, state_dir):
        self.saved = Path(state_dir) / 'cursor.json'
        self.backend = _backend()

    def start(self, seconds):
        """Hides the pointer after `seconds` still; 0 leaves the desktop alone."""
        if not seconds:
            self.close()
            return
        if not self.backend:
            return
        try:
            if self.saved.exists():
                old = json.loads(self.saved.read_text())
            else:
                old = self.backend.read()
                self.saved.write_text(json.dumps(old))
            self.backend.apply(max(1, int(seconds)), old)
        except (OSError, ValueError, subprocess.SubprocessError) as e:
            print(f"[cursor] hide: {e}")

    def close(self):
        if not self.backend or not self.saved.exists():
            return
        try:
            self.backend.restore(json.loads(self.saved.read_text()))
            self.saved.unlink()
        except (OSError, ValueError, subprocess.SubprocessError) as e:
            print(f"[cursor] restore: {e}")


def watch(seconds):
    """The X11 helper: hides while the pointer stays put."""
    x = ctypes.CDLL(ctypes.util.find_library('X11') or 'libX11.so.6')
    fixes = ctypes.CDLL(ctypes.util.find_library('Xfixes') or 'libXfixes.so.3')
    x.XOpenDisplay.restype = c_void_p
    x.XOpenDisplay.argtypes = [c_char_p]
    x.XDefaultRootWindow.restype = c_ulong
    x.XDefaultRootWindow.argtypes = [c_void_p]
    x.XFlush.argtypes = [c_void_p]
    ints = [ctypes.POINTER(c_int)] * 4
    x.XQueryPointer.argtypes = [c_void_p, c_ulong, ctypes.POINTER(c_ulong), ctypes.POINTER(c_ulong),
                                *ints, ctypes.POINTER(c_uint)]
    fixes.XFixesQueryVersion.argtypes = [c_void_p, ctypes.POINTER(c_int), ctypes.POINTER(c_int)]
    for call in (fixes.XFixesHideCursor, fixes.XFixesShowCursor):
        call.argtypes = [c_void_p, c_ulong]
    display = x.XOpenDisplay(None)
    if not display:
        raise SystemExit('no X display')
    root = x.XDefaultRootWindow(display)
    major, minor = c_int(), c_int()
    fixes.XFixesQueryVersion(display, byref(major), byref(minor))     # required before hiding

    def pointer():
        window, child, mask = c_ulong(), c_ulong(), c_uint()
        at = [c_int() for _ in range(4)]
        x.XQueryPointer(display, root, byref(window), byref(child), *map(byref, at), byref(mask))
        return at[0].value, at[1].value, mask.value & 0x1f00           # position and buttons

    parent = os.getppid()
    last, since, hidden = pointer(), time.monotonic(), False
    while os.getppid() == parent:
        time.sleep(POLL_S)
        now = pointer()
        if now != last:
            last, since = now, time.monotonic()
            if hidden:
                fixes.XFixesShowCursor(display, root)
                x.XFlush(display)
                hidden = False
        elif not hidden and time.monotonic() - since >= seconds:
            fixes.XFixesHideCursor(display, root)
            x.XFlush(display)
            hidden = True


if __name__ == '__main__':
    watch(int(sys.argv[1]))
