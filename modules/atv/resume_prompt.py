"""
ResumePrompt - the questions before a game starts: with a saved state, carry on from it
or start over; with another game open, go back to that one or close it.
"""
from PyQt6.QtCore import Qt, QRectF, QDateTime, QLocale, pyqtSignal
from PyQt6.QtGui import QColor, QPainter, QFont
from PyQt6.QtWidgets import QWidget

from modules import i18n
from modules.i18n import tr
from modules.atv import theme, glyphs, games_look
from modules.atv.theme import draw_icon, font

OK_KEYS = (Qt.Key.Key_Return, Qt.Key.Key_Enter, Qt.Key.Key_Select, Qt.Key.Key_Space)
BACK_KEYS = (Qt.Key.Key_Escape, Qt.Key.Key_Back, Qt.Key.Key_Backspace)


def when_text(seconds):
    """A moment as a short date and time in the interface language."""
    return QLocale(i18n.LANGUAGE).toString(QDateTime.fromSecsSinceEpoch(int(seconds)), 'd MMM, HH:mm')


class ResumePrompt(QWidget):
    """Over the games screen, which hands it the keys while it is shown."""
    chosen = pyqtSignal(object, object)     # game, the state (slot, file, time) or None to start over
    go_back = pyqtSignal(str)               # path of the open game to return to
    replace = pyqtSignal(object)            # game to start in place of the open one

    def __init__(self, parent, scale):
        super().__init__(parent)
        self.s = scale
        self.title, self.note, self.options, self.idx = '', '', [], 0
        self.shot = None
        self.hide()

    def open(self, game, state, picture=None):
        detail = f"{tr('Slot {0}').format(state[0])}  ·  {when_text(state[2])}"
        self._show(game['title'], '', picture,
                   [(tr('Continue'), 'play', detail, lambda: self.chosen.emit(game, state)),
                    (tr('Start over'), 'restore', '', lambda: self.chosen.emit(game, None))])

    def open_running(self, game, name, path):
        """Only one game at a time: `name`, at `path`, is still open."""
        self._show(tr('{0} is open').format(name), tr('Unsaved progress will be lost'), None,
                   [(tr('Return to it'), 'play', '', lambda: self.go_back.emit(path)),
                    (tr('Close it and play'), 'close', game['title'], lambda: self.replace.emit(game))])

    def _show(self, title, note, picture, options):
        """options: (label, icon, detail, action); the first one is focused."""
        self.title, self.note, self.options, self.idx = title, note, options, 0
        self.shot = games_look.pixmap_of(picture)
        self.setGeometry(self.parentWidget().rect())
        self.show()
        self.raise_()
        self.update()

    def keyPressEvent(self, ev):
        key = ev.key()
        if key in (Qt.Key.Key_Up, Qt.Key.Key_Down):
            self.idx = 1 if key == Qt.Key.Key_Down else 0
        elif key in OK_KEYS and not ev.isAutoRepeat():
            self.hide()
            self.options[self.idx][3]()
        elif key in BACK_KEYS and not ev.isAutoRepeat():
            self.hide()
        self.update()

    def paintEvent(self, ev):
        s, st = self.s, games_look.style()
        p = QPainter(self)
        p.setRenderHints(QPainter.RenderHint.Antialiasing | QPainter.RenderHint.TextAntialiasing)
        p.fillRect(self.rect(), QColor(0, 0, 0, 170))
        picture = s(360) if self.shot else 0               # the room it takes
        note = s(44) if self.note else 0
        w, h = s(760), s(390) + picture + note
        box = QRectF((self.width() - w) / 2, (self.height() - h) / 2, w, h)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(st.panel)
        p.drawRoundedRect(box, s(28), s(28))
        p.setPen(st.text)
        p.setFont(font(s(34), QFont.Weight.Bold))
        p.drawText(QRectF(box.left() + s(48), box.top() + s(36), w - s(96), s(52)), Qt.AlignmentFlag.AlignVCenter,
                   theme.elide(p, self.title, w - s(96)))
        if self.note:
            p.setPen(st.text_2)
            p.setFont(font(s(22)))
            p.drawText(QRectF(box.left() + s(48), box.top() + s(92), w - s(96), s(34)),
                       Qt.AlignmentFlag.AlignVCenter, self.note)
        if self.shot:
            games_look.paint_shot(p, QRectF(box.left() + s(48), box.top() + s(108), w - s(96), s(336)),
                                  self.shot, '', s)
        y = box.top() + s(120) + picture + note
        for i, (label, icon, extra, _) in enumerate(self.options):
            r = QRectF(box.left() + s(32), y, w - s(64), s(80))
            focused = i == self.idx
            p.setPen(Qt.PenStyle.NoPen)
            if focused:
                p.setBrush(st.accent)
                p.drawRoundedRect(r, s(16), s(16))
            color = st.on_accent if focused else st.text
            draw_icon(p, icon, QRectF(r.left() + s(20), r.top(), s(36), r.height()), color, px=s(30))
            p.setPen(color)
            p.setFont(font(s(25), QFont.Weight.Medium))
            p.drawText(r.adjusted(s(76), 0, 0, 0), Qt.AlignmentFlag.AlignVCenter, label)
            p.setFont(font(s(21)))
            room = r.width() - s(76 + 28 + 24) - p.fontMetrics().horizontalAdvance(label) * 25 / 21
            p.drawText(r.adjusted(0, 0, -s(28), 0), Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignRight,
                       theme.elide(p, extra, room))
            y += s(92)
        glyphs.draw_row(p, box.left() + s(48), box.bottom() - s(44), s(30),
                        [('confirm', tr('Choose')), ('back', tr('Back'))], s(30), font(s(21)), st.text_2)
