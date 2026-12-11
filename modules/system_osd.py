"""
Replaces the desktop's volume indicator with ours.

  KDE Plasma               - turns its indicator off; Plasma still changes the volume,
                             so ours can also be shown above other apps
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
    KEY = ('--file', 'plasmaparc', '--group', 'General', '--key', 'VolumeOsd')

    def __init__(self):
        v = os.environ.get('KDE_SESSION_VERSION', '6')
        self.reader = shutil.which(f'kreadconfig{v}')
        self.writer = shutil.which(f'kwriteconfig{v}')

    def available(self):
        return bool(self.reader and self.writer)

    def read(self):
        return {'VolumeOsd': _run(self.reader, *self.KEY)}

    def hide(self, old):
        _run(self.writer, '--notify', *self.KEY, '--type', 'bool', 'false')

    def restore(self, old):
        value = old.get('VolumeOsd')
        _run(self.writer, '--notify', *self.KEY, *(('--type', 'bool', value) if value else ('--delete',)))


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


def _backend():
    desktops = os.environ.get('XDG_CURRENT_DESKTOP', '').upper().split(':')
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
    def __init__(self, state_dir):
        self.saved = Path(state_dir) / 'volume_osd.json'
        self.hidden = False
        self.closed = False
        self.backend = _backend()

    @property
    def keeps_keys(self):
        """True if the volume keys still work with the indicator hidden."""
        return bool(self.backend and self.backend.keeps_keys)

    def hide(self):
        if not self.backend or self.hidden:
            return self.hidden
        try:
            if self.saved.exists():
                old = json.loads(self.saved.read_text())
            else:
                old = self.backend.read()
                self.saved.write_text(json.dumps(old))
            self.backend.hide(old)
            self.hidden = True
        except (OSError, ValueError, subprocess.SubprocessError) as e:
            print(f"[osd] hide: {e}")
        return self.hidden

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
