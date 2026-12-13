"""
Full-window overlays:
  LaunchSplash - shown while an app starts (its banner, name and a spinner),
                 like Android TV's app splash, until the app window appears.
  VolumeOSD    - Android TV style volume indicator (right edge, vertical).
"""
import os
import time

from PyQt6.QtCore import Qt, QRectF, QTimer
from PyQt6.QtGui import QColor, QPainter, QFont, QPen
from PyQt6.QtWidgets import QWidget

from modules.atv import theme
from modules.atv.theme import font, draw_icon, with_alpha
from modules.atv.anim import Animator


class LaunchSplash(QWidget):
    def __init__(self, parent, scale, art):
        super().__init__(parent)
        self.s = scale
        self.art = art
        self.app = None
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.a = Animator(self, speed=12.0)
        self._t0 = time.monotonic()
        self._spin = QTimer(self)
        self._spin.timeout.connect(self.update)
        self.hide()

    def start(self, app):
        self.app = app
        self._t0 = time.monotonic()
        self.setGeometry(self.parentWidget().rect())
        self.a.jump('o', 0.0)
        self.a.set('o', 1.0)
        self.show()
        self.raise_()
        self._spin.start(16)

    def stop(self):
        self._spin.stop()
        self.app = None
        self.hide()

    @property
    def active(self):
        return self.isVisible()

    def paintEvent(self, ev):
        if not self.app:
            return
        s = self.s
        p = QPainter(self)
        p.setRenderHints(QPainter.RenderHint.Antialiasing | QPainter.RenderHint.SmoothPixmapTransform
                         | QPainter.RenderHint.TextAntialiasing)
        o = self.a.get('o', 1.0)
        p.setOpacity(o)
        p.fillRect(self.rect(), theme.BG)
        w, h = s(640), s(360)
        sc = 0.94 + 0.06 * o
        r = QRectF((self.width() - w * sc) / 2, (self.height() - h * sc) / 2 - s(60), w * sc, h * sc)
        cover = self.app.get('cover')
        if cover and os.path.isfile(cover):
            # a game with a cover: the box art itself, upright
            ch = s(430)
            cw = int(ch * 0.74)
            src = self.art._load(cover)
            if not src.isNull():
                cw = min(s(520), max(s(260), int(ch * src.width() / max(1, src.height()))))
            r = QRectF((self.width() - cw * sc) / 2, (self.height() - ch * sc) / 2 - s(60), cw * sc, ch * sc)
            pm = self.art._rounded_cover(src, int(cw), int(ch), s(18), fit=True) if not src.isNull() else \
                self.art.banner(self.app, w, h, s(24))
        else:
            pm = self.art.banner(self.app, w, h, s(24))
        p.drawPixmap(r, pm, QRectF(0, 0, pm.width(), pm.height()))
        p.setPen(theme.TEXT)
        p.setFont(font(s(34), QFont.Weight.Medium))
        p.drawText(QRectF(0, r.bottom() + s(36), self.width(), s(48)), Qt.AlignmentFlag.AlignCenter,
                   self.app.get('name', ''))
        if self.app.get('note'):
            p.setPen(theme.TEXT_2)
            p.setFont(font(s(22)))
            p.drawText(QRectF(0, r.bottom() + s(80), self.width(), s(32)), Qt.AlignmentFlag.AlignCenter,
                       self.app['note'])
        # Material indeterminate spinner
        t = time.monotonic() - self._t0
        d = s(56)
        sr = QRectF((self.width() - d) / 2, r.bottom() + s(144 if self.app.get('note') else 120), d, d)
        p.setPen(QPen(theme.ACCENT, s(5), Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
        start = int((t * 360 * 1.1) % 360 * 16)
        span = int((60 + 200 * abs(((t * 0.8) % 2) - 1)) * 16)
        p.drawArc(sr, -start, span)
        p.end()


class VolumeOSD(QWidget):
    def __init__(self, parent, scale):
        super().__init__(parent)
        self.s = scale
        self.level = 0
        self.muted = False
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.a = Animator(self, speed=12.0)
        self.a.jump('o', 0.0)
        self._hide = QTimer(self)
        self._hide.setSingleShot(True)
        self._hide.timeout.connect(lambda: self.a.set('o', 0.0))
        self.hide()

    def show_level(self, level, muted=False):
        self.level, self.muted = max(0, min(100, int(level))), muted
        self.setGeometry(self.parentWidget().rect())
        self.show()
        self.raise_()
        self.a.set('o', 1.0)
        self.a.set('lv', float(self.level))
        self._hide.start(2200)
        self.update()

    def paintEvent(self, ev):
        o = self.a.get('o', 0.0)
        if o <= 0.01:
            if not self._hide.isActive():
                self.hide()
            return
        s = self.s
        p = QPainter(self)
        p.setRenderHints(QPainter.RenderHint.Antialiasing | QPainter.RenderHint.TextAntialiasing)
        p.setOpacity(o)
        w, h = s(76), s(380)
        x = self.width() - s(64) - w + (1 - o) * s(40)
        r = QRectF(x, (self.height() - h) / 2, w, h)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(with_alpha(theme.SURFACE, 0.96))
        p.drawRoundedRect(r, w / 2, w / 2)
        track = QRectF(r.center().x() - s(5), r.top() + s(40), s(10), h - s(140))
        p.setBrush(theme.SURFACE_3)
        p.drawRoundedRect(track, s(5), s(5))
        lv = self.a.get('lv', float(self.level)) / 100.0
        fill = QRectF(track.left(), track.bottom() - track.height() * lv, track.width(), track.height() * lv)
        p.setBrush(theme.TEXT_3 if self.muted else theme.ACCENT)
        p.drawRoundedRect(fill, s(5), s(5))
        p.setPen(theme.TEXT)
        p.setFont(font(s(20), QFont.Weight.Medium))
        p.drawText(QRectF(r.left(), track.bottom() + s(8), w, s(30)), Qt.AlignmentFlag.AlignCenter, str(self.level))
        icon = 'volume_off' if self.muted or self.level == 0 else ('volume_down' if self.level < 50 else 'volume')
        draw_icon(p, icon, QRectF(r.left(), r.bottom() - s(64), w, s(48)), theme.TEXT, px=s(34))
        p.end()
