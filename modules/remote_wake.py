"""A Bluetooth remote that woke the computer.

Some remotes send a wake signal for some seconds after Power and refuse to
connect meanwhile; pressing a button then starts it again. While the computer
fails to connect to one, the launcher counts down the seconds left and asks
not to press anything; then says it is ready, and once more when it is back.
Nothing is shown when the computer was woken otherwise: the remote is not trying.
"""
import glob
import os
import time

from PyQt6.QtCore import QObject, QTimer, pyqtSlot
from PyQt6.QtDBus import QDBusConnection, QDBusMessage

WATCH_S = 180           # after waking; then a remote that was not used is no longer awaited
WAKE_S = 15             # the count, from the first failed attempt: its wake signal lasts about 13 s
QUIET_S = 3             # its failed attempts come every 2 s: this long without one, it is over
HOLD_MS = 1500          # a connection that lasts this long is not one more failed attempt


def device_paths(mac):
    """Its BlueZ object on every adapter."""
    dev = 'dev_' + mac.replace(':', '_')
    return [f'/org/bluez/{os.path.basename(a)}/{dev}' for a in sorted(glob.glob('/sys/class/bluetooth/hci*'))
            if ':' not in os.path.basename(a)]


class RemoteWake(QObject):
    """`waiting(seconds)` every second while the remote must be left alone,
    `ready()` when a button press will connect it, `back()` once it is."""

    def __init__(self, parent, waiting, ready, back, clock=time.monotonic):
        super().__init__(parent)
        self.waiting, self.ready, self.back, self.clock = waiting, ready, back, clock
        self.paths = []
        self.first = self.until = 0.0
        self.failed = self.said_ready = False
        self._held = QTimer(self, singleShot=True, interval=HOLD_MS, timeout=self._connected)
        self._tick = QTimer(self, interval=1000, timeout=self.tick)
        self._end = QTimer(self, singleShot=True, interval=WATCH_S * 1000, timeout=self.stop)

    def watch(self, mac):
        """After waking, for the paired remote `mac` that is not connected."""
        self.stop()
        bus = QDBusConnection.systemBus()
        for path in device_paths(mac):
            if bus.connect('org.bluez', path, 'org.freedesktop.DBus.Properties', 'PropertiesChanged',
                           self._changed):
                self.paths.append(path)
        if self.paths:
            print('[remote] watching it after waking', flush=True)
            self._end.start()

    def stop(self):
        bus = QDBusConnection.systemBus()
        for path in self.paths:
            bus.disconnect('org.bluez', path, 'org.freedesktop.DBus.Properties', 'PropertiesChanged',
                           self._changed)
        self.paths = []
        self.failed = self.said_ready = False
        for timer in (self._held, self._tick, self._end):
            timer.stop()

    @pyqtSlot(QDBusMessage)
    def _changed(self, msg):
        args = msg.arguments()
        if len(args) > 1 and isinstance(args[1], dict) and 'Connected' in args[1]:
            self.connection(bool(args[1]['Connected']))

    def connection(self, up):
        if up:
            self._held.start()
        elif self._held.isActive():             # dropped at once: still waking
            self._held.stop()
            self._failed_once()

    def _failed_once(self):
        # pressed meanwhile, it starts again: the count goes up rather than lie
        if not self.failed:
            self.failed = True
            self.first = self.clock()
            print('[remote] still waking: connecting', flush=True)
            self._tick.start()
        self.until = max(self.first + WAKE_S, self.clock() + QUIET_S)
        self.said_ready = False
        self.tick()

    def left(self):
        return max(0, round(self.until - self.clock()))

    def tick(self):
        if self.left() > 0:
            self.waiting(self.left())
        elif not self.said_ready:
            self.said_ready = True
            self._tick.stop()
            print('[remote] ready', flush=True)
            self.ready()

    def _connected(self):
        if self.failed:
            print('[remote] connected', flush=True)
            self.back()
        self.stop()
