"""
CoverPicker - the covers that match a name, to pick one by hand.
"""
from concurrent.futures import ThreadPoolExecutor, as_completed

from PyQt6.QtCore import Qt, QRectF, QThread, pyqtSignal
from PyQt6.QtGui import QPainter, QFont, QImage, QPixmap
from PyQt6.QtWidgets import QWidget

from modules.i18n import tr
from modules.atv import theme, glyphs, games_look
from modules.atv.art import ArtCache
from modules.atv.theme import draw_icon, font
from modules.games import identify

OK_KEYS = (Qt.Key.Key_Return, Qt.Key.Key_Enter, Qt.Key.Key_Select, Qt.Key.Key_Space)
BACK_KEYS = (Qt.Key.Key_Escape, Qt.Key.Key_Back, Qt.Key.Key_Backspace)


class SearchWorker(QThread):
    found = pyqtSignal(list)            # [(name, address)]
    failed = pyqtSignal()
    picture = pyqtSignal(int, object)   # position, bytes or None

    def __init__(self, covers, game, text):
        super().__init__()
        self.covers, self.game, self.text = covers, game, text
        self.stop = False

    def run(self):
        try:
            results = self.covers.search(self.game, self.text)
        except Exception as e:
            print(f'[games] cover search: {e}')
            self.failed.emit()
            return
        self.found.emit(results)

        def get(url):
            return None if self.stop else self.covers.image(url)

        with ThreadPoolExecutor(6) as pool:
            jobs = {pool.submit(get, url): i for i, (_, url) in enumerate(results)}
            for job in as_completed(jobs):
                if not self.stop:
                    self.picture.emit(jobs[job], None if job.exception() else job.result())


class CoverPicker(QWidget):
    """Over the games screen, which hands it the keys while it is shown."""
    edit = pyqtSignal(str)              # type another name
    chosen = pyqtSignal(object, object)     # game, picture bytes

    def __init__(self, parent, scale, covers):
        super().__init__(parent)
        self.s, self.covers = scale, covers
        self.game, self.text, self.state = None, '', ''
        self.results, self.data, self.cards = [], {}, {}
        self.idx, self.zone = 0, 'grid'
        self._worker, self._old = None, []
        self.hide()

    def open(self, game, text):
        self._drop_worker()
        self.game, self.text, self.state = game, text.strip(), 'searching'
        self.results, self.data, self.cards = [], {}, {}
        self.idx, self.zone = 0, 'grid'
        worker = SearchWorker(self.covers, game, self.text)
        worker.found.connect(lambda found, w=worker: w is self._worker and self._found(found))
        worker.failed.connect(lambda w=worker: w is self._worker and self._failed())
        worker.picture.connect(lambda i, data, w=worker: w is self._worker and self._picture(i, data))
        self._worker = worker
        worker.start()
        self.setGeometry(self.parentWidget().rect())
        self.show()
        self.raise_()
        self.update()

    def close(self):
        self._drop_worker()
        self.hide()
        self.parentWidget().update()

    def _drop_worker(self):
        # a search that was left keeps running until its downloads end
        self._old = [w for w in self._old if w.isRunning()]
        if self._worker:
            self._worker.stop = True
            self._old.append(self._worker)
            self._worker = None

    def _found(self, results):
        self.results, self.state = results, '' if results else 'none'
        if not results:
            self.zone = 'search'
        self.update()

    def _failed(self):
        self.state, self.zone = 'offline', 'search'
        self.update()

    def _picture(self, i, data):
        self.data[i] = data
        self.update()

    # ------------------------------------------------------------------ keys
    def _metrics(self):
        s = self.s
        w, h, gap = s(210), s(290), s(30)
        margin = s(96)
        cols = max(1, int((self.width() - 2 * margin + gap) // (w + gap)))
        return w, h, gap, margin, cols, h + s(86)

    def keyPressEvent(self, ev):
        key = ev.key()
        n, cols = len(self.results), self._metrics()[4]
        if key in BACK_KEYS:
            if not ev.isAutoRepeat():
                self.close()
        elif key in (Qt.Key.Key_Menu, Qt.Key.Key_E, Qt.Key.Key_S):
            if not ev.isAutoRepeat():
                self.edit.emit(self.text)
        elif self.zone == 'search':
            if key == Qt.Key.Key_Down and n:
                self.zone = 'grid'
            elif key in OK_KEYS and not ev.isAutoRepeat():
                self.edit.emit(self.text)
        elif key == Qt.Key.Key_Up and self.idx < cols:
            self.zone = 'search'
        elif key in (Qt.Key.Key_Left, Qt.Key.Key_Right, Qt.Key.Key_Up, Qt.Key.Key_Down):
            step = {Qt.Key.Key_Left: -1, Qt.Key.Key_Right: 1, Qt.Key.Key_Up: -cols, Qt.Key.Key_Down: cols}[key]
            if 0 <= self.idx + step < n and not (step == -1 and self.idx % cols == 0) \
                    and not (step == 1 and (self.idx + 1) % cols == 0):
                self.idx += step
            elif key == Qt.Key.Key_Down and n and self.idx // cols < (n - 1) // cols:
                self.idx = n - 1
        elif key in OK_KEYS and not ev.isAutoRepeat() and n:
            data = self.data.get(self.idx)
            if data:                            # not while it is still downloading
                game = self.game
                self.close()
                self.chosen.emit(game, data)
        self.update()

    # ------------------------------------------------------------------ painting
    def _card(self, i, w, h, radius):
        """The picture of a result, once it has arrived."""
        if i not in self.cards:
            data = self.data.get(i)
            if not data:
                return None
            image = QImage.fromData(data)
            if image.isNull():
                self.data[i] = None
                return None
            self.cards[i] = ArtCache._rounded_cover(QPixmap.fromImage(image), w, h, radius, fit=True)
        return self.cards[i]

    def paintEvent(self, ev):
        s, st = self.s, games_look.style()
        p = QPainter(self)
        p.setRenderHints(QPainter.RenderHint.Antialiasing | QPainter.RenderHint.SmoothPixmapTransform
                         | QPainter.RenderHint.TextAntialiasing)
        games_look.paint_background(p, self.width(), self.height())
        w, h, gap, margin, cols, row_h = self._metrics()
        p.setPen(st.text)
        p.setFont(font(s(36), QFont.Weight.Bold))
        p.drawText(QRectF(margin, s(54), self.width() - 2 * margin, s(60)), Qt.AlignmentFlag.AlignVCenter,
                   theme.elide(p, self.game['title'] if self.game else '', self.width() - 2 * margin))
        # the name searched for
        bar = QRectF(margin, s(140), s(760), s(64))
        focused = self.zone == 'search'
        if focused:
            games_look.paint_focus(p, bar, s(32), s)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(st.accent if focused else st.chip)
        p.drawRoundedRect(bar, s(32), s(32))
        color = st.on_accent if focused else st.text
        draw_icon(p, 'search', QRectF(bar.left() + s(18), bar.top(), s(36), bar.height()), color, px=s(30))
        p.setPen(color)
        p.setFont(font(s(25), QFont.Weight.Medium))
        p.drawText(bar.adjusted(s(70), 0, -s(24), 0), Qt.AlignmentFlag.AlignVCenter,
                   theme.elide(p, self.text, bar.width() - s(94)))
        if self.state:
            message = {'searching': tr('Searching…'), 'none': tr('No matches'), 'offline': tr('No connection')}
            p.setPen(st.text_2)
            p.setFont(font(s(34), QFont.Weight.Medium))
            p.drawText(self.rect(), Qt.AlignmentFlag.AlignCenter, message[self.state])
        top = s(240)
        first = max(0, self.idx // cols - 1) if self.zone == 'grid' else 0
        for i in range(first * cols, min(len(self.results), (first + 3) * cols)):
            row, col = divmod(i, cols)
            x, y = margin + col * (w + gap), top + (row - first) * row_h
            r = QRectF(x, y, w, h)
            on = i == self.idx and self.zone == 'grid'
            if on:
                r.adjust(-s(7), -s(9), s(7), s(9))
                games_look.paint_focus(p, r, s(14), s)
            pm = self._card(i, int(w), int(h), s(14))
            if pm is not None:
                p.drawPixmap(r, pm, QRectF(0, 0, pm.width(), pm.height()))
            else:
                p.setPen(Qt.PenStyle.NoPen)
                p.setBrush(st.chip)
                p.drawRoundedRect(r, s(14), s(14))
                p.setPen(st.text_2)
                p.setFont(font(s(22)))
                p.drawText(r.adjusted(s(12), 0, -s(12), 0), Qt.AlignmentFlag.AlignCenter | Qt.TextFlag.TextWordWrap,
                           tr('No image') if i in self.data else '…')
            name = self.results[i][0]
            title = identify.title_of(name)
            tags = name[name.find('('):] if '(' in name else ''
            p.setPen(st.text if on else st.text_2)
            p.setFont(font(s(21), QFont.Weight.Bold if on else QFont.Weight.Medium))
            p.drawText(QRectF(x, y + h + s(14), w, s(30)), Qt.AlignmentFlag.AlignHCenter, theme.elide(p, title, w))
            p.setPen(st.text_2)
            p.setFont(font(s(17)))
            p.drawText(QRectF(x, y + h + s(42), w, s(26)), Qt.AlignmentFlag.AlignHCenter,
                       theme.elide(p, tags, w))
        p.fillRect(QRectF(0, self.height() - s(84), self.width(), s(84)), st.bottom)
        glyphs.draw_row(p, margin, self.height() - s(38), s(30),
                        [('confirm', tr('Choose')), ('menu', tr('Change name')), ('back', tr('Cancel'))],
                        s(34), font(s(21)), st.text_2)
