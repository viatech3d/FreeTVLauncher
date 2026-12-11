"""
Background services for the Android TV UI:

  Volume        - default sink volume through wpctl (PipeWire) with pactl fallback
  VolumeWatcher - volume changes made by anyone (keys, apps, Bluetooth)
  MediaWatcher  - "now playing" from any MPRIS player
  ControlServer - local socket so system scripts (remote Home long-press)
                  can ask the launcher to come to the front, etc.
  Watchdog      - systemd sd_notify keep-alive: if the UI thread hangs,
                  systemd restarts the launcher (WatchdogSec in the unit)
"""
import os
import re
import shutil
import socket
import subprocess
import threading
import time
from pathlib import Path

from PyQt6.QtCore import QObject, QTimer, pyqtSignal
from PyQt6.QtNetwork import QLocalServer


# Prefer IPv4: on networks with broken IPv6 routes Python would wait for each
# IPv6 address to time out before trying IPv4 (curl/browsers race both).
_orig_getaddrinfo = socket.getaddrinfo


def _getaddrinfo_v4_first(*args, **kwargs):
    res = _orig_getaddrinfo(*args, **kwargs)
    return sorted(res, key=lambda r: r[0] != socket.AF_INET)


socket.getaddrinfo = _getaddrinfo_v4_first


def runtime_dir():
    return Path(os.environ.get('XDG_RUNTIME_DIR') or f'/run/user/{os.getuid()}')


# ====================================================================== volume
class Volume:
    SINK = '@DEFAULT_AUDIO_SINK@'

    @staticmethod
    def get():
        """Returns (percent 0-100, muted)."""
        try:
            out = subprocess.run(['wpctl', 'get-volume', Volume.SINK], capture_output=True,
                                 text=True, timeout=2).stdout
            m = re.search(r'Volume:\s*([\d.]+)', out)
            if m:
                return int(round(float(m.group(1)) * 100)), '[MUTED]' in out
        except Exception:
            pass
        try:
            env = {**os.environ, 'LC_ALL': 'C'}
            out = subprocess.run(['pactl', 'get-sink-volume', '@DEFAULT_SINK@'], capture_output=True,
                                 text=True, timeout=2, env=env).stdout
            m = re.search(r'(\d+)%', out)
            mute = subprocess.run(['pactl', 'get-sink-mute', '@DEFAULT_SINK@'], capture_output=True,
                                  text=True, timeout=2, env=env).stdout
            return (int(m.group(1)) if m else 0), 'yes' in mute
        except Exception:
            return 0, False

    @staticmethod
    def set(percent):
        percent = max(0, min(100, int(percent)))
        try:
            subprocess.run(['wpctl', 'set-volume', Volume.SINK, f'{percent / 100:.2f}'], timeout=2)
            subprocess.run(['wpctl', 'set-mute', Volume.SINK, '0'], timeout=2)
        except Exception:
            subprocess.run(['pactl', 'set-sink-volume', '@DEFAULT_SINK@', f'{percent}%'], timeout=2)
        return percent

    @staticmethod
    def step(delta):
        v, _ = Volume.get()
        return Volume.set(v + delta)

    @staticmethod
    def toggle_mute():
        try:
            subprocess.run(['wpctl', 'set-mute', Volume.SINK, 'toggle'], timeout=2)
        except Exception:
            subprocess.run(['pactl', 'set-sink-mute', '@DEFAULT_SINK@', 'toggle'], timeout=2)
        return Volume.get()


class VolumeWatcher(QObject):
    """Follows `pactl subscribe` (PipeWire and PulseAudio). `changed` carries
    (percent, muted). Switching the audio output is not reported."""
    changed = pyqtSignal(int, bool)

    def __init__(self, parent):
        super().__init__(parent)
        self._proc = None
        self._stop = threading.Event()
        if shutil.which('pactl'):
            threading.Thread(target=self._loop, daemon=True).start()

    def stop(self):
        self._stop.set()
        if self._proc:
            self._proc.terminate()

    @staticmethod
    def _read():
        try:
            sink = subprocess.run(['pactl', 'get-default-sink'], capture_output=True,
                                  text=True, timeout=2).stdout.strip()
        except Exception:
            sink = ''
        return sink, Volume.get()

    def _loop(self):
        while not self._stop.is_set():
            try:
                self._proc = subprocess.Popen(['pactl', 'subscribe'], stdout=subprocess.PIPE, text=True,
                                              env={**os.environ, 'LC_ALL': 'C'})
                last = self._read()
                for line in self._proc.stdout:
                    if "'change' on sink #" not in line and "on server" not in line:
                        continue
                    now = self._read()
                    if now[0] == last[0] and now[1] != last[1]:
                        self.changed.emit(*now[1])
                    last = now
                self._proc.wait()
            except Exception as e:
                print(f"[volume] watch: {e}")
            self._stop.wait(5)      # the sound server restarted


# ====================================================================== MPRIS
def _qdbus(*args, timeout=1.5):
    try:
        r = subprocess.run(['qdbus6', *args], capture_output=True, text=True, timeout=timeout)
        return r.stdout if r.returncode == 0 else ''
    except Exception:
        return ''


class MediaWatcher(QObject):
    """Polls MPRIS players in a thread. `changed` carries a dict or None:
    {service, player, status, title, artist, art}"""
    changed = pyqtSignal(object)

    def __init__(self, parent, interval=2.0):
        super().__init__(parent)
        self.interval = interval
        self.active = True          # polls only while the launcher is visible
        self.current = None
        self._stop = False
        self._wake = threading.Event()
        self._thread = threading.Thread(target=self._loop, daemon=True)
        self._thread.start()

    def poke(self):
        self._wake.set()

    def stop(self):
        self._stop = True
        self._wake.set()

    def _loop(self):
        last = object()
        while not self._stop:
            info = self.read() if self.active else self.current
            key = None if info is None else (info['service'], info['status'], info['title'], info['artist'], info['art'])
            if key != last:
                last = key
                self.current = info
                self.changed.emit(info)
            self._wake.wait(self.interval)
            self._wake.clear()

    @staticmethod
    def read():
        services = [s.strip() for s in _qdbus().splitlines() if s.strip().startswith('org.mpris.MediaPlayer2.')]
        best = None
        for svc in services:
            status = _qdbus(svc, '/org/mpris/MediaPlayer2', 'org.freedesktop.DBus.Properties.Get',
                            'org.mpris.MediaPlayer2.Player', 'PlaybackStatus').strip()
            if status not in ('Playing', 'Paused'):
                continue
            meta = {}
            for line in _qdbus(svc, '/org/mpris/MediaPlayer2', 'org.freedesktop.DBus.Properties.Get',
                               'org.mpris.MediaPlayer2.Player', 'Metadata').splitlines():
                if ':' in line:
                    k, _, v = line.partition(':')
                    k = k.strip()
                    v = v.strip()
                    if k == 'mpris' or k == 'xesam':
                        # "mpris:artUrl: x" -> split once more
                        k2, _, v2 = v.partition(':')
                        k, v = f"{k}:{k2.strip()}", v2.strip()
                    meta[k] = v
            identity = _qdbus(svc, '/org/mpris/MediaPlayer2', 'org.freedesktop.DBus.Properties.Get',
                              'org.mpris.MediaPlayer2', 'Identity').strip() or svc.split('.')[-1]
            title = meta.get('xesam:title', '')
            if not title and not meta.get('xesam:url'):
                continue
            info = {'service': svc, 'player': identity, 'status': status,
                    'title': title or Path(meta.get('xesam:url', '')).name,
                    'artist': meta.get('xesam:artist', '') or meta.get('xesam:album', ''),
                    'art': meta.get('mpris:artUrl', '')}
            if best is None or (status == 'Playing' and best['status'] != 'Playing'):
                best = info
        return best

    @staticmethod
    def pause_all():
        """Pause every player, without blocking."""
        def work():
            for name in _qdbus().splitlines():
                if name.strip().startswith('org.mpris.MediaPlayer2.'):
                    _qdbus(name.strip(), '/org/mpris/MediaPlayer2', 'org.mpris.MediaPlayer2.Player.Pause')
        threading.Thread(target=work, daemon=True).start()

    @staticmethod
    def command(service, action):
        """action: PlayPause | Next | Previous"""
        threading.Thread(target=_qdbus, args=(service, '/org/mpris/MediaPlayer2',
                                              f'org.mpris.MediaPlayer2.Player.{action}'), daemon=True).start()


# ====================================================================== control socket
class ControlServer(QObject):
    """Unix socket at $XDG_RUNTIME_DIR/freetvlauncher.sock. One command per
    connection ('show', 'home', 'quick', 'state'); replies with a line."""
    command = pyqtSignal(str)

    def __init__(self, parent, state_fn, info_fn=None):
        super().__init__(parent)
        self.state_fn = state_fn
        self.info_fn = info_fn
        self.path = str(runtime_dir() / 'freetvlauncher.sock')
        QLocalServer.removeServer(self.path)
        self.server = QLocalServer(self)
        self.server.setSocketOptions(QLocalServer.SocketOption.UserAccessOption)
        if not self.server.listen(self.path):
            print(f"[ctl] cannot listen on {self.path}: {self.server.errorString()}")
        self.server.newConnection.connect(self._on_conn)

    def _on_conn(self):
        while self.server.hasPendingConnections():
            c = self.server.nextPendingConnection()
            c.readyRead.connect(lambda c=c: self._read(c))
            c.disconnected.connect(c.deleteLater)

    def _read(self, c):
        cmd = bytes(c.readAll()).decode('utf-8', 'replace').strip()
        reply = 'ok'
        if cmd == 'state':
            reply = self.state_fn()
        elif cmd == 'info' and self.info_fn:
            reply = self.info_fn()
        elif cmd:
            self.command.emit(cmd)
        c.write((reply + '\n').encode())
        c.flush()
        c.disconnectFromServer()

    def close(self):
        self.server.close()
        QLocalServer.removeServer(self.path)


# ====================================================================== watchdog
class Watchdog(QObject):
    """Sends WATCHDOG=1 to systemd from the Qt event loop. If the loop stalls
    for longer than WatchdogSec, systemd kills and restarts the launcher."""

    def __init__(self, parent):
        super().__init__(parent)
        self.addr = os.environ.get('NOTIFY_SOCKET')
        usec = int(os.environ.get('WATCHDOG_USEC', '0') or 0)
        self.timer = None
        if not self.addr:
            return
        if self.addr.startswith('@'):
            self.addr = '\0' + self.addr[1:]
        self.sock = socket.socket(socket.AF_UNIX, socket.SOCK_DGRAM)
        self.notify('READY=1')
        if usec:
            self.timer = QTimer(self)
            self.timer.timeout.connect(lambda: self.notify('WATCHDOG=1'))
            self.timer.start(max(1000, usec // 1000 // 3))
            print(f"[watchdog] enabled, every {self.timer.interval()} ms")

    def notify(self, msg):
        try:
            self.sock.sendto(msg.encode(), self.addr)
        except Exception as e:
            print(f"[watchdog] notify failed: {e}")

    def stopping(self):
        if self.addr:
            self.notify('STOPPING=1')
