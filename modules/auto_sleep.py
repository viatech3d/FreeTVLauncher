"""
Like a TV: without anybody using it, first the screensaver and a while later
the computer goes to sleep.

The input service (system/bin/freetvlauncher-home-listener.py) notes the last
keyboard, mouse or gamepad use, so this works with any desktop and with any app
in front. It never sleeps while something plays: sound, a media player, an app
asking the desktop or the system to stay awake, or a download count as use.

While it is on, the desktop's own automatic sleep is turned off (KDE, GNOME) so
that it does not come first; the previous values are kept on disk.
"""
import json
import os
import re
import shutil
import subprocess
import threading
import time
from pathlib import Path

from PyQt6.QtCore import QObject, QTimer, pyqtSignal

CHOICES = (0, 15, 30, 60, 120, 180)     # minutes, 0 = off
DEFAULT = 30
TICK_MS = 15000
STALE_S = 40                            # the input service writes every 10 s
RESUMED_S = 5                           # a jump this long means the computer slept


def activity_file():
    return Path(os.environ.get('XDG_RUNTIME_DIR') or f'/run/user/{os.getuid()}') / 'freetvlauncher-activity'


def last_input():
    """Monotonic time of the last input, None if the service is not running."""
    path = activity_file()
    try:
        if time.time() - path.stat().st_mtime > STALE_S:
            return None
        return float(path.read_text())
    except (OSError, ValueError):
        return None


def _run(*cmd):
    return subprocess.run(cmd, capture_output=True, text=True, timeout=3, check=True,
                          env={**os.environ, 'LC_ALL': 'C'}).stdout


def _try(*cmd):
    try:
        return _run(*cmd)
    except (OSError, subprocess.SubprocessError):
        return ''


def sound_playing(ignore=()):
    """Some stream is running. `ignore`: process ids that do not count.
    If it cannot be told, it counts as playing."""
    try:
        streams = _run('pactl', 'list', 'sink-inputs')
    except FileNotFoundError:
        return _alsa_playing()
    except (OSError, subprocess.SubprocessError):
        return True
    for stream in streams.split('Sink Input #')[1:]:
        pid = re.search(r'application\.process\.id = "(\d+)"', stream)
        if 'Corked: no' in stream and not (pid and int(pid[1]) in ignore):
            return True
    return False


def _alsa_playing(root='/proc/asound'):
    """Without a sound server: ask the kernel."""
    for status in Path(root).glob('card*/pcm*p/sub*/status'):
        try:
            if 'RUNNING' in status.read_text():
                return True
        except OSError:
            pass
    return False


def _bus(*args):
    """The data of a busctl reply, or None."""
    try:
        return json.loads(_try('busctl', '--json=short', '--timeout=1', *args))['data']
    except (ValueError, KeyError, TypeError):
        return None


def media_playing():
    names = _bus('--user', 'call', 'org.freedesktop.DBus', '/org/freedesktop/DBus',
                 'org.freedesktop.DBus', 'ListNames')
    for name in names[0] if names else []:
        if not name.startswith('org.mpris.MediaPlayer2.'):
            continue
        status = _bus('--user', 'get-property', name, '/org/mpris/MediaPlayer2',
                      'org.mpris.MediaPlayer2.Player', 'PlaybackStatus')
        if status == 'Playing':
            return True
    return False


def inhibited(ignore=()):
    """Something blocks sleep or idle in logind (installers, backups...)."""
    reply = _bus('call', 'org.freedesktop.login1', '/org/freedesktop/login1',
                 'org.freedesktop.login1.Manager', 'ListInhibitors')
    for what, _who, _why, mode, _uid, pid in reply[0] if reply else []:
        if mode == 'block' and {'sleep', 'idle'} & set(what.split(':')) and pid not in ignore:
            return True
    return False


def desktop_inhibited():
    """An app asked the desktop to stay awake, as video players and browsers do."""
    power = ('org.freedesktop.PowerManagement', '/org/freedesktop/PowerManagement/Inhibit',
             'org.freedesktop.PowerManagement.Inhibit')
    kde = ('org.kde.Solid.PowerManagement', '/org/kde/Solid/PowerManagement/PolicyAgent',
           'org.kde.Solid.PowerManagement.PolicyAgent')
    gnome = ('org.gnome.SessionManager', '/org/gnome/SessionManager', 'org.gnome.SessionManager')
    if _bus('--user', 'call', *power, 'HasInhibit') == [True]:
        return True
    # 1: suspend, 4: screen
    if any(_bus('--user', 'call', *kde, 'HasInhibition', 'u', policy) == [True] for policy in ('1', '4')):
        return True
    # 4: suspend, 8: idle
    return any(_bus('--user', 'call', *gnome, 'IsInhibited', 'u', flag) == [True] for flag in ('4', '8'))


def busy_reason(ignore=()):
    if media_playing():
        return 'media'
    if sound_playing(ignore):
        return 'sound'
    if desktop_inhibited() or inhibited(ignore):
        return 'inhibitor'
    return None


class _Plasma:
    GROUPS = ('AC', 'Battery', 'LowBattery')

    def __init__(self):
        v = os.environ.get('KDE_SESSION_VERSION', '6')
        self.reader = shutil.which(f'kreadconfig{v}')
        self.writer = shutil.which(f'kwriteconfig{v}')

    def available(self):
        return bool(self.reader and self.writer)

    @staticmethod
    def _key(group):
        return ('--file', 'powerdevilrc', '--group', group, '--group', 'SuspendAndShutdown',
                '--key', 'AutoSuspendAction')

    def read(self):
        return {g: _run(self.reader, *self._key(g)).strip() for g in self.GROUPS}

    def disable(self, old):
        for group in old:
            _run(self.writer, *self._key(group), '0')
        self._reload()

    def restore(self, old):
        for group, value in old.items():
            _run(self.writer, *self._key(group), *((value,) if value else ('--delete',)))
        self._reload()

    @staticmethod
    def _reload():
        _try('busctl', '--user', 'call', 'org.kde.Solid.PowerManagement', '/org/kde/Solid/PowerManagement',
             'org.kde.Solid.PowerManagement', 'reparseConfiguration')
        _try('busctl', '--user', 'call', 'org.kde.Solid.PowerManagement', '/org/kde/Solid/PowerManagement',
             'org.kde.Solid.PowerManagement', 'refreshStatus')


class _Gnome:
    SCHEMA = 'org.gnome.settings-daemon.plugins.power'
    KEYS = ('sleep-inactive-ac-type', 'sleep-inactive-battery-type')

    def available(self):
        return bool(shutil.which('gsettings') and _try('gsettings', 'list-keys', self.SCHEMA))

    def read(self):
        return {k: _run('gsettings', 'get', self.SCHEMA, k).strip() for k in self.KEYS}

    def disable(self, old):
        for key in old:
            _run('gsettings', 'set', self.SCHEMA, key, "'nothing'")

    def restore(self, old):
        for key, value in old.items():
            _run('gsettings', 'set', self.SCHEMA, key, value)


def _backend():
    desktops = os.environ.get('XDG_CURRENT_DESKTOP', '').upper().split(':')
    for name, make in (('KDE', _Plasma), ('GNOME', _Gnome)):
        if name in desktops:
            backend = make()
            return backend if backend.available() else None
    return None


class DesktopSleep:
    """The desktop's own automatic sleep."""

    def __init__(self, state_dir):
        self.saved = Path(state_dir) / 'desktop_sleep.json'
        self.backend = _backend()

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
            print(f"[sleep] desktop: {e}")

    def restore(self):
        if not self.backend or not self.saved.exists():
            return
        try:
            self.backend.restore(json.loads(self.saved.read_text()))
            self.saved.unlink()
        except (OSError, ValueError, subprocess.SubprocessError) as e:
            print(f"[sleep] desktop: {e}")


class AutoSleep(QObject):
    """`sleep` puts the computer to sleep; `working` tells whether the launcher
    is downloading; `ignored` gives the processes whose sound does not count
    (the launcher and the apps it has paused); `screensaver` gives its minutes
    (0 = off) and `show_screensaver` starts it if it is not up. The sleep time
    counts from the start of the screensaver."""
    resumed = pyqtSignal()
    _checked = pyqtSignal(object)

    def __init__(self, parent, state_dir, sleep, working, ignored,
                 screensaver=lambda: 0, show_screensaver=lambda: None):
        super().__init__(parent)
        self.sleep, self.working, self.ignored = sleep, working, ignored
        self.screensaver, self.show_screensaver = screensaver, show_screensaver
        self.desktop = DesktopSleep(state_dir)
        self.minutes = 0
        self.desktop_off = False
        self.reason = None                      # what kept it awake last time
        self.used = time.monotonic()            # busy, resumed or turned on
        self._asleep = self._slept_so_far()
        self._checking = False
        self._checked.connect(self._decide)
        self._timer = QTimer(self)
        self._timer.timeout.connect(self.tick)
        self._timer.start(TICK_MS)

    @staticmethod
    def _slept_so_far():
        return time.clock_gettime(time.CLOCK_BOOTTIME) - time.clock_gettime(time.CLOCK_MONOTONIC)

    @staticmethod
    def available():
        return last_input() is not None

    def set_minutes(self, minutes):
        self.minutes = max(0, int(minutes or 0))
        self.used = time.monotonic()
        self._sync_desktop()

    def _sync_desktop(self):
        """The desktop's own sleep is off only while ours can work."""
        want = bool(self.minutes and self.available())
        if want != self.desktop_off:
            self.desktop_off = want
            (self.desktop.disable if want else self.desktop.restore)()

    def idle_seconds(self):
        seen = last_input()
        return None if seen is None else time.monotonic() - max(seen, self.used)

    def tick(self):
        self._sync_desktop()
        slept = self._slept_so_far()
        if slept - self._asleep > RESUMED_S:
            self._asleep = slept
            self.used = time.monotonic()
            self.resumed.emit()
        if self._checking or not (self.minutes or self.screensaver()):
            return
        self._checking = True
        ignore = set(self.ignored())
        threading.Thread(target=lambda: self._checked.emit(busy_reason(ignore)), daemon=True).start()

    def _decide(self, reason):
        self._checking = False
        self.reason = 'download' if self.working() else reason
        if self.reason:
            self.used = time.monotonic()
            return
        idle = self.idle_seconds()
        if idle is None:
            return
        saver = self.screensaver()
        if saver and idle >= saver * 60:
            self.show_screensaver()
        if self.minutes and idle >= (saver + self.minutes) * 60:
            print(f"[sleep] idle for {int(idle)} s")
            self.used = time.monotonic()
            self.sleep()

    def close(self):
        self._timer.stop()
        self.desktop.restore()
