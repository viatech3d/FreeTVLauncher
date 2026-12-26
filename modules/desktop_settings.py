"""
Settings of the desktop that get in the way of a TV, turned off while the
launcher runs and given back when it ends: its automatic sleep, because the
launcher has its own, its lock screen, which asks for a password that nobody
can type with a remote, and what its power button does.

The values the user had are kept on disk, so they survive a crash.
"""
import json
import os
import shutil
import subprocess
from pathlib import Path


def run(*cmd):
    return subprocess.run(cmd, capture_output=True, text=True, errors='replace', timeout=3, check=True,
                          env={**os.environ, 'LC_ALL': 'C'}).stdout


def attempt(*cmd):
    try:
        return run(*cmd)
    except (OSError, subprocess.SubprocessError):
        return ''


class Plasma:
    """`keys`: {name: (group, subgroup..., key)} of a settings file; `off`: the value that turns
    them off; `reload`: the D-Bus calls that make it read the file again."""

    def __init__(self, file, keys, off, reload):
        v = os.environ.get('KDE_SESSION_VERSION', '6')
        self.reader = shutil.which(f'kreadconfig{v}')
        self.writer = shutil.which(f'kwriteconfig{v}')
        self.file, self.keys, self.off, self.reload = file, keys, off, reload

    def available(self):
        return bool(self.reader and self.writer)

    def _key(self, name):
        *groups, key = self.keys[name]
        return ['--file', self.file] + [a for g in groups for a in ('--group', g)] + ['--key', key]

    def read(self):
        return {name: run(self.reader, *self._key(name)).strip() for name in self.keys}

    def disable(self, old):
        for name in self.keys:
            run(self.writer, *self._key(name), self.off)
        self._reload()

    def restore(self, old):
        for name, value in old.items():
            run(self.writer, *self._key(name), *((value,) if value else ('--delete',)))
        self._reload()

    def _reload(self):
        for call in self.reload:
            attempt('busctl', '--user', 'call', *call)


class GSettings:
    """GNOME and the desktops born from it. Keys that this version does not have are left out."""

    def __init__(self, schema, keys, off):
        self.schema, self.off = schema, off
        there = attempt('gsettings', 'list-keys', schema).split() if shutil.which('gsettings') else []
        self.keys = [k for k in keys if k in there]

    def available(self):
        return bool(self.keys)

    def read(self):
        return {k: run('gsettings', 'get', self.schema, k).strip() for k in self.keys}

    def disable(self, old):
        for key in self.keys:
            run('gsettings', 'set', self.schema, key, self.off)

    def restore(self, old):
        for key, value in old.items():
            run('gsettings', 'set', self.schema, key, value)


class DesktopSetting:
    """`backends`: {name in XDG_CURRENT_DESKTOP: function that makes its backend}."""
    file = ''
    backends = {}

    def __init__(self, state_dir):
        self.saved = Path(state_dir) / self.file
        self.backend = None
        desktops = os.environ.get('XDG_CURRENT_DESKTOP', '').upper().split(':')
        for name, make in self.backends.items():
            if name in desktops:
                backend = make()
                self.backend = backend if backend.available() else None
                break

    def disable(self):
        if not self.backend:
            return
        try:
            if self.saved.exists():
                old = json.loads(self.saved.read_text())
            else:
                old = self.backend.read()
                self.saved.write_text(json.dumps(old))
            self.backend.disable(old)
        except (OSError, ValueError, subprocess.SubprocessError) as e:
            print(f"[desktop] {self.file}: {e}")

    def restore(self):
        if not self.backend or not self.saved.exists():
            return
        try:
            self.backend.restore(json.loads(self.saved.read_text()))
            self.saved.unlink()
        except (OSError, ValueError, subprocess.SubprocessError) as e:
            print(f"[desktop] {self.file}: {e}")


_POWER = ('org.kde.Solid.PowerManagement', '/org/kde/Solid/PowerManagement', 'org.kde.Solid.PowerManagement')


class DesktopSleep(DesktopSetting):
    """Its automatic sleep."""
    file = 'desktop_sleep.json'
    backends = {
        'KDE': lambda: Plasma('powerdevilrc', {g: (g, 'SuspendAndShutdown', 'AutoSuspendAction')
                                               for g in ('AC', 'Battery', 'LowBattery')}, '0',
                              ((*_POWER, 'reparseConfiguration'), (*_POWER, 'refreshStatus'))),
        'GNOME': lambda: GSettings('org.gnome.settings-daemon.plugins.power',
                                   ('sleep-inactive-ac-type', 'sleep-inactive-battery-type'), "'nothing'"),
    }


class DesktopPowerButton(DesktopSetting):
    """Its power button, on the computer or on a remote: suspend, as on a TV."""
    file = 'desktop_power_button.json'
    backends = {
        'KDE': lambda: Plasma('powerdevilrc', {g: (g, 'SuspendAndShutdown', 'PowerButtonAction')
                                               for g in ('AC', 'Battery', 'LowBattery')}, '1',
                              ((*_POWER, 'reparseConfiguration'), (*_POWER, 'refreshStatus'))),
        'GNOME': lambda: GSettings('org.gnome.settings-daemon.plugins.power', ('power-button-action',), "'suspend'"),
    }


class DesktopLock(DesktopSetting):
    """Its lock screen, when nobody uses the computer and after sleeping. Locking by hand still works."""
    file = 'desktop_lock.json'
    backends = {
        'KDE': lambda: Plasma('kscreenlockerrc', {k: ('Daemon', k) for k in ('Autolock', 'LockOnResume')}, 'false',
                              (('org.kde.screensaver', '/ScreenSaver', 'org.kde.screensaver', 'configure'),)),
        'X-CINNAMON': lambda: GSettings('org.cinnamon.desktop.screensaver', ('lock-enabled',), 'false'),
        'MATE': lambda: GSettings('org.mate.screensaver', ('lock-enabled',), 'false'),
        'GNOME': lambda: GSettings('org.gnome.desktop.screensaver', ('lock-enabled', 'ubuntu-lock-on-suspend'), 'false'),
    }
