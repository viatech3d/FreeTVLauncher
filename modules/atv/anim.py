"""
Tiny frame-driven animator: values glide towards their targets with an
exponential ease-out (the "decelerate" curve Android TV uses for focus).
A single 60 Hz timer drives everything and stops itself when idle, so an
idle launcher costs no CPU.
"""
import math
import time

from PyQt6.QtCore import QObject, QTimer


class Animator(QObject):
    def __init__(self, widget, speed=14.0):
        super().__init__(widget)
        self._w = widget
        self._speed = speed          # higher = snappier (1/s)
        self._vals = {}
        self._targets = {}
        self._speeds = {}
        self._timer = QTimer(self)
        self._timer.setInterval(16)
        self._timer.timeout.connect(self._tick)
        self._last = None

    def get(self, key, default=0.0):
        return self._vals.get(key, self._targets.get(key, default))

    def target(self, key, default=0.0):
        return self._targets.get(key, default)

    def set(self, key, value, speed=None):
        """Animate key towards value."""
        if key not in self._vals:
            self._vals[key] = value
        self._targets[key] = value
        if speed is not None:
            self._speeds[key] = speed
        if abs(self._vals[key] - value) > 1e-4:
            self._start()

    def jump(self, key, value):
        """Set immediately without animation."""
        self._vals[key] = value
        self._targets[key] = value
        self._w.update()

    def forget(self, prefix):
        for d in (self._vals, self._targets, self._speeds):
            for k in [k for k in d if isinstance(k, tuple) and k and k[0] == prefix]:
                del d[k]

    def running(self):
        return self._timer.isActive()

    def _start(self):
        if not self._timer.isActive():
            self._last = time.monotonic()
            self._timer.start()

    def _tick(self):
        now = time.monotonic()
        dt = min(0.05, now - (self._last or now))
        self._last = now
        moving = False
        for k, tgt in self._targets.items():
            v = self._vals.get(k, tgt)
            if v == tgt:
                continue
            sp = self._speeds.get(k, self._speed)
            nv = tgt + (v - tgt) * math.exp(-sp * dt)
            if abs(nv - tgt) < 0.0015 * max(1.0, abs(tgt)) and abs(nv - tgt) < 0.5:
                nv = tgt
            else:
                moving = True
            self._vals[k] = nv
        self._w.update()
        if not moving:
            self._timer.stop()
