"""
SearchScreen: Android TV search. A search bar at the top, a Leanback-style
on-screen keyboard (letters grid) on the left and live results as app
cards. Usable with the remote only; a physical keyboard types directly.
"""
import unicodedata

from PyQt6.QtCore import Qt, QRectF, QPointF, pyqtSignal
from PyQt6.QtGui import QColor, QPainter, QFont, QKeyEvent, QPen
from PyQt6.QtWidgets import QWidget

from modules.i18n import tr
from modules.atv import theme
from modules.atv.theme import draw_icon, font, with_alpha
from modules.atv.anim import Animator

W = QFont.Weight
OK_KEYS = (Qt.Key.Key_Return, Qt.Key.Key_Enter, Qt.Key.Key_Select)
BACK_KEYS = (Qt.Key.Key_Escape, Qt.Key.Key_Back)

KEYS = list('abcdefghijklmnñopqrstuvwxyz1234567890') + ['space', 'bksp', 'clear']
COLS = 7


def norm(t):
    t = unicodedata.normalize('NFKD', t.lower())
    return ''.join(c for c in t if not unicodedata.combining(c))


class SearchScreen(QWidget):
    closed = pyqtSignal()

    def __init__(self, launcher, scale, art):
        super().__init__(launcher)
        self.L = launcher
        self.s = scale
        self.art = art
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.a = Animator(self, speed=18.0)
        self.text = ''
        self.zone = 'kbd'     # 'kbd' | 'results'
        self.k = 0
        self.r = 0
        self._top_row = 0
        self._pressed = False    # OK was pressed here: until then its repeats are of the press that opened this
        self._hits = []
        self.hide()

    def open(self):
        self.text = ''
        self.zone, self.k, self.r = 'kbd', 0, 0
        self._top_row, self._pressed = 0, False
        self.setGeometry(self.parentWidget().rect())
        self.show()
        self.raise_()
        self.setFocus()
        self.a.jump('open', 0.0)
        self.a.set('open', 1.0)

    def close(self):
        self.hide()
        self.closed.emit()

    def results(self):
        q = norm(self.text.strip())
        apps = self.L.apps
        if not q:
            return list(range(len(apps)))
        starts = [i for i, a in enumerate(apps) if norm(a.get('name', '')).startswith(q)]
        contains = [i for i, a in enumerate(apps) if i not in starts and
                    (q in norm(a.get('name', '')) or q in norm(self.L.category_label(a.get('category', ''))))]
        return starts + contains

    # ------------------------------------------------------------------ paint
    def paintEvent(self, ev):
        s = self.s
        p = QPainter(self)
        p.setRenderHints(QPainter.RenderHint.Antialiasing | QPainter.RenderHint.TextAntialiasing
                         | QPainter.RenderHint.SmoothPixmapTransform)
        self._hits = []
        op = self.a.get('open', 1.0)
        p.setOpacity(op)
        p.fillRect(self.rect(), theme.BG)
        # search bar
        bar = QRectF(s(96), s(64), self.width() - s(192), s(76))
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(theme.SURFACE_2)
        p.drawRoundedRect(bar, s(38), s(38))
        draw_icon(p, 'search', QRectF(bar.left() + s(22), bar.top(), s(40), bar.height()), theme.TEXT_2, px=s(34))
        p.setFont(font(s(30)))
        if self.text:
            shown = p.fontMetrics().elidedText(self.text, Qt.TextElideMode.ElideLeft, int(bar.width() - s(120)))
            p.setPen(theme.TEXT)
            p.drawText(bar.adjusted(s(80), 0, -s(30), 0), Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft, shown)
            cx = bar.left() + s(80) + p.fontMetrics().horizontalAdvance(shown) + s(3)
        else:
            p.setPen(theme.TEXT_3)
            p.drawText(bar.adjusted(s(80), 0, -s(30), 0), Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft,
                       tr('Search apps'))
            cx = bar.left() + s(80)
        if self.zone == 'kbd':
            p.fillRect(QRectF(cx, bar.top() + s(20), s(2), bar.height() - s(40)), theme.ACCENT)
        # keyboard
        kx, ky = s(96), s(190)
        ks, gap = s(70), s(8)
        for i, k in enumerate(KEYS):
            r, c = divmod(i, COLS)
            if k in ('space', 'bksp', 'clear'):
                # last row: wide special keys
                idx = KEYS.index(k) - KEYS.index('space')
                r = (len(KEYS) - 3 + COLS - 1) // COLS
                span = [3, 2, 2][idx]
                c0 = [0, 3, 5][idx]
                rect = QRectF(kx + c0 * (ks + gap), ky + r * (ks + gap), span * ks + (span - 1) * gap, ks)
            else:
                rect = QRectF(kx + c * (ks + gap), ky + r * (ks + gap), ks, ks)
            focused = self.zone == 'kbd' and i == self.k
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(theme.FOCUS_BG if focused else QColor(255, 255, 255, 18))
            p.drawRoundedRect(rect, ks / 2 if len(k) == 1 else s(35), ks / 2 if len(k) == 1 else s(35))
            fg = theme.FOCUS_TEXT if focused else theme.TEXT
            if k == 'space':
                draw_icon(p, 'space', rect, fg, px=s(34))
            elif k == 'bksp':
                draw_icon(p, 'backspace', rect, fg, px=s(30))
            elif k == 'clear':
                p.setPen(fg)
                p.setFont(font(s(20), W.Medium))
                p.drawText(rect, Qt.AlignmentFlag.AlignCenter, tr('Delete'))
            else:
                p.setPen(fg)
                p.setFont(font(s(28)))
                p.drawText(rect, Qt.AlignmentFlag.AlignCenter, k)
            self._hits.append((rect, ('key', i)))
        # results
        res = self.results()
        rx = kx + COLS * (ks + gap) + s(64)
        p.setPen(theme.TEXT)
        p.setFont(font(s(26), W.Medium))
        title = tr('Apps') if not self.text else (tr('Results for "{0}"').format(self.text) if res else tr('No results for "{0}"').format(self.text))
        p.drawText(QRectF(rx, s(190), self.width() - rx - s(96), s(40)),
                   Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, theme.elide(p, title, self.width() - rx - s(96)))
        cw, ch = s(300), s(169)
        cols = max(1, int((self.width() - rx - s(96) + s(28)) // (cw + s(28))))
        self._res_cols = cols
        self.r = max(0, min(self.r, len(res) - 1))
        if not res:
            self.zone = 'kbd'
        rows = max(1, int((self.height() - s(250) - s(40) + s(70)) // (ch + s(70))))
        row = self.r // cols
        self._top_row = min(max(self._top_row, row - rows + 1), row)
        first = self._top_row * cols
        focus_r = self.r if self.zone == 'results' else -1
        focused = None
        for i, ai in enumerate(res[first:first + rows * cols], first):
            rr, cc = divmod(i - first, cols)
            rect = QRectF(rx + cc * (cw + s(28)), s(250) + rr * (ch + s(70)), cw, ch)
            key = ('res', i)
            self.a.set(key, 1.0 if i == focus_r else 0.0)
            f = self.a.get(key, 0.0)
            self._hits.append((rect, ('res', i)))
            if i == focus_r:
                focused = (ai, rect, f)
            else:
                self._card(p, ai, rect, f)
        if focused:
            self._card(p, *focused)
        p.end()

    def _card(self, p, ai, rect, f):
        s = self.s
        sc = 1 + 0.1 * f
        rr = QRectF(rect.center().x() - rect.width() * sc / 2, rect.center().y() - rect.height() * sc / 2,
                    rect.width() * sc, rect.height() * sc)
        app = self.L.apps[ai]
        pm = self.art.banner(app, rect.width() * 1.1, rect.height() * 1.1, s(14) * 1.1)
        p.drawPixmap(rr, pm, QRectF(0, 0, pm.width(), pm.height()))
        if f > 0.02:
            p.setPen(QPen(with_alpha(QColor('white'), f), s(4)))
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.drawRoundedRect(rr.adjusted(-s(2), -s(2), s(2), s(2)), s(16), s(16))
        p.setPen(theme.TEXT if f > 0.5 else theme.TEXT_2)
        p.setFont(font(s(21), W.Medium))
        p.drawText(QRectF(rr.left() - s(20), rr.bottom() + s(10), rr.width() + s(40), s(30)),
                   Qt.AlignmentFlag.AlignHCenter | Qt.AlignmentFlag.AlignTop,
                   theme.elide(p, app.get('name', ''), rr.width() + s(40)))

    # ------------------------------------------------------------------ input
    def _key_rect_pos(self, i):
        k = KEYS[i]
        if k in ('space', 'bksp', 'clear'):
            r = (len(KEYS) - 3 + COLS - 1) // COLS
            c0 = [0, 3, 5][KEYS.index(k) - KEYS.index('space')]
            return r, c0
        return divmod(i, COLS)

    def _key_at(self, r, c):
        best, bd = None, 1e9
        for i in range(len(KEYS)):
            rr, cc = self._key_rect_pos(i)
            if rr == r:
                span = 1
                if KEYS[i] in ('space', 'bksp', 'clear'):
                    span = [3, 2, 2][KEYS.index(KEYS[i]) - KEYS.index('space')]
                d = 0 if cc <= c < cc + span else min(abs(c - cc), abs(c - (cc + span - 1)))
                if d < bd:
                    best, bd = i, d
        return best

    def _press(self, k):
        if k == 'space':
            self.text += ' '
        elif k == 'bksp':
            self.text = self.text[:-1]
        elif k == 'clear':
            self.text = ''
        else:
            self.text += k
        self.r = 0

    def _sound(self, n):
        try:
            getattr(self.L.sound_manager, n)()
        except Exception:
            pass

    def keyPressEvent(self, ev: QKeyEvent):
        key = ev.key()
        self.L.note_activity()
        res = self.results()
        if key in BACK_KEYS:
            if not ev.isAutoRepeat():
                self._sound('back')
                self.close()
            return
        if self.zone == 'kbd':
            r, c = self._key_rect_pos(self.k)
            last_row = self._key_rect_pos(len(KEYS) - 1)[0]
            if key == Qt.Key.Key_Left and c > 0:
                self.k = self._key_at(r, c - 1)
            elif key == Qt.Key.Key_Right:
                span = 1
                if KEYS[self.k] in ('space', 'bksp', 'clear'):
                    span = [3, 2, 2][KEYS.index(KEYS[self.k]) - KEYS.index('space')]
                nk = self._key_at(r, c + span) if c + span < COLS else None
                if nk is not None and nk != self.k:
                    self.k = nk
                elif res:
                    self.zone, self.r = 'results', 0
            elif key == Qt.Key.Key_Up and r > 0:
                self.k = self._key_at(r - 1, c)
            elif key == Qt.Key.Key_Down and r < last_row:
                self.k = self._key_at(r + 1, c)
            elif key in OK_KEYS:
                if not ev.isAutoRepeat():
                    self._pressed = True
                elif not self._pressed:
                    return
                self._press(KEYS[self.k])
                self._sound('select')
            elif key == Qt.Key.Key_Backspace:
                self.text = self.text[:-1]
            else:
                t = ev.text()
                if t and t.isprintable():
                    self.text += t
                    self.r = 0
                else:
                    return
            self._sound('navigate') if key in (Qt.Key.Key_Left, Qt.Key.Key_Right, Qt.Key.Key_Up, Qt.Key.Key_Down) else None
        else:
            cols = getattr(self, '_res_cols', 4)
            n = len(res)
            if key == Qt.Key.Key_Left:
                if self.r % cols == 0:
                    self.zone = 'kbd'
                else:
                    self.r -= 1
            elif key == Qt.Key.Key_Right and self.r % cols < cols - 1 and self.r + 1 < n:
                self.r += 1
            elif key == Qt.Key.Key_Up and self.r - cols >= 0:
                self.r -= cols
            elif key == Qt.Key.Key_Down and self.r + cols < n:
                self.r += cols
            elif key in OK_KEYS and not ev.isAutoRepeat():
                if 0 <= self.r < len(res):
                    self._sound('select')
                    ai = res[self.r]
                    self.close()
                    self.L.launch_app(ai)
                return
            elif key == Qt.Key.Key_Backspace:
                self.text = self.text[:-1]
                self.zone = 'kbd'
            else:
                t = ev.text()
                if t and t.isprintable():
                    self.text += t
                    self.zone, self.r = 'kbd', 0
                else:
                    return
            self._sound('navigate')
        self.update()

    def mousePressEvent(self, ev):
        pos = ev.position()
        for rect, act in reversed(self._hits):
            if rect.contains(QPointF(pos)):
                if act[0] == 'key':
                    self.zone, self.k = 'kbd', act[1]
                    self._press(KEYS[act[1]])
                else:
                    res = self.results()
                    if act[1] < len(res):
                        ai = res[act[1]]
                        self.close()
                        self.L.launch_app(ai)
                        return
                self.update()
                return

    def wheelEvent(self, ev):
        d, count = ev.angleDelta().y(), len(self.results())
        if d and count:
            step = getattr(self, '_res_cols', 4)
            self.zone = 'results'
            self.r = max(0, min(count - 1, self.r + (-step if d > 0 else step)))
            self.update()
