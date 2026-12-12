"""
Replaces the desktop's volume indicator with ours.

  KDE Plasma               - turns its volume and mute indicators off; Plasma still
                             changes the volume, so ours can also be shown above other
                             apps. Under the kiosk lock every popup of the shell is off
  GNOME, Cinnamon, MATE    - releases the volume shortcuts, so the keys reach the launcher;
                             only while it is in front
  anything else            - nothing is changed and hide() returns False

Previous values are kept on disk, so they survive a crash.
"""
import json
import os
import shutil
import subprocess
from pathlib import Path


def _run(*cmd):
    return subprocess.run(cmd, capture_output=True, text=True, timeout=2, check=True).stdout.strip()


class _Plasma:
    keeps_keys = True
    # name it is saved as: (file, group, key)
    KEYS = {name: ('plasmaparc', 'General', name) for name in ('VolumeOsd', 'MuteOsd')}

    def __init__(self):
        v = os.environ.get('KDE_SESSION_VERSION', '6')
        self.reader = shutil.which(f'kreadconfig{v}')
        self.writer = shutil.which(f'kwriteconfig{v}')

    def available(self):
        return bool(self.reader and self.writer)

    def _args(self, name):
        file, group, key = self.KEYS[name]
        return '--file', file, '--group', group, '--key', key

    def read(self):
        return {name: _run(self.reader, *self._args(name)) for name in self.KEYS}

    def hide(self, old):
        for name in self.KEYS:
            _run(self.writer, '--notify', *self._args(name), '--type', 'bool', 'false')

    def restore(self, old):
        for name in self.KEYS:
            value = old.get(name)
            _run(self.writer, '--notify', *self._args(name),
                 *(('--type', 'bool', value) if value else ('--delete',)))


class _PlasmaShell(_Plasma):
    """plasmashell draws no popup at all, whoever asks for it."""
    KEYS = {'Enabled': ('plasmarc', 'OSD', 'Enabled')}


class _GSettings:
    keeps_keys = False
    NAMES = [f'volume-{a}{b}' for a in ('up', 'down', 'mute') for b in ('', '-static', '-quiet', '-precise')]

    def __init__(self, schema):
        self.schema = schema
        self.keys = []
        if shutil.which('gsettings'):
            try:
                present = _run('gsettings', 'list-keys', schema).split()
                self.keys = [k for k in self.NAMES if k in present]
            except (OSError, subprocess.SubprocessError):
                pass

    def available(self):
        return bool(self.keys)

    def read(self):
        return {k: _run('gsettings', 'get', self.schema, k) for k in self.keys}

    def hide(self, old):
        for key, value in old.items():
            # a string in some desktops, a list in others
            _run('gsettings', 'set', self.schema, key, "''" if value.startswith("'") else '[]')

    def restore(self, old):
        for key, value in old.items():
            _run('gsettings', 'set', self.schema, key, value)


def _desktops():
    return os.environ.get('XDG_CURRENT_DESKTOP', '').upper().split(':')


def _backend():
    desktops = _desktops()
    for name, make in (
            ('KDE', _Plasma),
            ('X-CINNAMON', lambda: _GSettings('org.cinnamon.desktop.keybindings.media-keys')),
            ('MATE', lambda: _GSettings('org.mate.SettingsDaemon.plugins.media-keys')),
            ('GNOME', lambda: _GSettings('org.gnome.settings-daemon.plugins.media-keys'))):
        if name in desktops:
            backend = make()
            return backend if backend.available() else None
    return None


class VolumeOsdSwitch:
    SAVED = 'volume_osd.json'

    def __init__(self, state_dir):
        self.saved = Path(state_dir) / self.SAVED
        self.hidden = False
        self.closed = False
        self.backend = self._make_backend()

    def _make_backend(self):
        return _backend()

    @property
    def keeps_keys(self):
        """True if the volume keys still work with the indicator hidden."""
        return bool(self.backend and self.backend.keeps_keys)

    def hide(self):
        if not self.backend or self.hidden:
            return self.hidden
        try:
            saved = json.loads(self.saved.read_text()) if self.saved.exists() else {}
            old = self.backend.read()
            old.update(saved)       # what was already changed is not the previous value
            if old != saved:
                self.saved.write_text(json.dumps(old))
            self.backend.hide(old)
            self.hidden = True
        except (OSError, ValueError, subprocess.SubprocessError) as e:
            print(f"[osd] hide: {e}")
        return self.hidden

    def refresh(self):
        """Sends the change again: a desktop that was still starting may have missed it,
        and an unchanged value is not announced."""
        if not self.hidden:
            return
        try:
            old = json.loads(self.saved.read_text())
            self.backend.restore(old)
            self.backend.hide(old)
        except (OSError, ValueError, subprocess.SubprocessError) as e:
            print(f"[osd] refresh: {e}")

    def close(self):
        """Restores for good: the launcher is quitting."""
        self.closed = True
        self.restore()

    def restore(self):
        if not self.backend or not self.saved.exists():
            return
        try:
            self.backend.restore(json.loads(self.saved.read_text()))
            self.saved.unlink()
            self.hidden = False
        except (OSError, ValueError, subprocess.SubprocessError) as e:
            print(f"[osd] restore: {e}")


class ShellOsdSwitch(VolumeOsdSwitch):
    """Every popup of the desktop, for the kiosk lock. Plasma only."""
    SAVED = 'shell_osd.json'

    def _make_backend(self):
        backend = _PlasmaShell() if 'KDE' in _desktops() else None
        return backend if backend and backend.available() else None
