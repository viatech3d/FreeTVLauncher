"""Android style toast: a dark rounded pill at the bottom centre that fades out."""
from PyQt6.QtCore import Qt, QRectF, QTimer
from PyQt6.QtGui import QPainter, QFont
from PyQt6.QtWidgets import QWidget

from modules.atv import theme
from modules.atv.theme import font, draw_icon
from modules.atv.anim import Animator


class Toast(QWidget):
    def __init__(self, parent, scale):
        super().__init__(parent)
        self.s = scale
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.a = Animator(self, speed=10.0)
        self.a.jump('o', 0.0)
        self.text = ''
        self.icon = None
        self._t = QTimer(self)
        self._t.setSingleShot(True)
        self._t.timeout.connect(lambda: self.a.set('o', 0.0))
        self.hide()

    def show_message(self, text, icon=None, ms=2600):
        self.text, self.icon = text, icon
        p = self.parentWidget()
        self.setGeometry(0, 0, p.width(), p.height())
        self.show()
        self.raise_()
        self.a.set('o', 1.0)
        self._t.start(ms)
        self.update()

    def paintEvent(self, ev):
        o = self.a.get('o', 0.0)
        if o <= 0.01:
            if not self._t.isActive():
                self.hide()
            return
        s = self.s
        p = QPainter(self)
        p.setRenderHints(QPainter.RenderHint.Antialiasing | QPainter.RenderHint.TextAntialiasing)
        p.setOpacity(o)
        p.setFont(font(s(22), QFont.Weight.Medium))
        iw = s(44) if self.icon else 0
        wrap = Qt.TextFlag.TextWordWrap | Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft
        # one line grows the pill sideways; longer text wraps and grows it upwards
        br = p.boundingRect(QRectF(0, 0, min(s(900), self.width() - s(160)), self.height()), wrap, self.text)
        tw, h = br.width(), max(s(64), br.height() + s(28))
        w = tw + iw + s(64)
        r = QRectF((self.width() - w) / 2, self.height() - s(86) - h + (1 - o) * s(20), w, h)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(theme.SURFACE_3)
        p.drawRoundedRect(r, s(32), s(32))
        x = r.left() + s(32)
        if self.icon:
            draw_icon(p, self.icon, QRectF(x, r.top(), s(32), r.height()), theme.TEXT, px=s(28))
            x += iw
        p.setPen(theme.TEXT)
        p.drawText(QRectF(x, r.top(), tw + s(4), r.height()), wrap, self.text)
        p.end()
