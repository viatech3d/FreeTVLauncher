"""
The keyboard itself: layouts, remote navigation and drawing. It knows nothing
about the compositor.
"""
from PyQt6.QtCore import QRectF, Qt
from PyQt6.QtGui import QFont, QPainter

from modules.atv import theme
from modules.atv.theme import draw_icon, font

LETTERS = {
    'qwerty': ('qwertyuiop', 'asdfghjkl', 'zxcvbnm'),
    'qwertz': ('qwertzuiopü', 'asdfghjklöä', 'yxcvbnmß'),
    'azerty': ('azertyuiop', 'qsdfghjklm', 'wxcvbn'),
}
LANGUAGES = {
    'de': ('qwertz', None, None),
    'fr': ('azerty', None, 'éèàçùâêîôûëïœ'),
    'es': ('qwerty', 'ñ', 'áéíóúü¿¡'),
    'it': ('qwerty', None, 'àèéìòù'),
}
SYMBOLS = ('1234567890', '@#€$%&-+()', '*"\':;!?=/_')
EXTRA = '[]{}<>\\|^~`'
NUMBERS = ('123', '456', '789', '-0.')
NEW_LINES = dict.fromkeys(map(ord, '\n\r\u2028\u2029'), ' ')

# password-like purpose and hints of the text-input protocol
PURPOSE_DIGITS, PURPOSE_NUMBER, PURPOSE_PHONE = 2, 3, 4
PURPOSE_URL, PURPOSE_EMAIL, PURPOSE_PASSWORD = 5, 6, 8
HINT_HIDDEN, HINT_SENSITIVE = 0x40, 0x80


class Key:
    def __init__(self, action, value='', label='', icon='', width=1.0):
        self.action = action        # text | shift | page | backspace | left | right | enter
        self.value = value
        self.label = label or value
        self.icon = icon
        self.width = width


class Board:
    def __init__(self, language):
        self.set_language(language)
        self.purpose = 0
        self.hint = 0
        self.preview = ('', '')     # text before and after the cursor
        self.reset()

    def set_language(self, language):
        self.layout, self.extra_letter, self.accents = LANGUAGES.get(language, ('qwerty', None, None))

    def reset(self):
        numeric = self.purpose in (PURPOSE_DIGITS, PURPOSE_NUMBER, PURPOSE_PHONE)
        self.page = 'numbers' if numeric else 'letters'
        self.shift = False
        self.row, self.col = 0, 0

    def set_content(self, hint, purpose):
        changed = purpose != self.purpose
        self.hint, self.purpose = hint, purpose
        if changed:
            self.reset()

    @property
    def secret(self):
        return self.purpose == PURPOSE_PASSWORD or bool(self.hint & (HINT_HIDDEN | HINT_SENSITIVE))

    def rows(self):
        enter = Key('enter', icon='check', width=2)
        back = Key('backspace', icon='backspace', width=1.5)
        arrows = [Key('left', icon='chevron_left'), Key('right', icon='chevron_right')]
        if self.page == 'numbers':
            rows = [[Key('text', c) for c in row] for row in NUMBERS]
            rows[0].append(back)
            rows[1].append(Key('page', 'symbols', '?#', width=1.5))
            rows[2].append(Key('left', icon='chevron_left', width=1.5))
            rows[3].append(Key('right', icon='chevron_right', width=1.5))
            rows.append([Key('enter', icon='check', width=4.5)])
            return rows
        if self.page == 'symbols':
            accents = self.accents or ''
            texts = [*SYMBOLS, *filter(None, [accents.upper() if self.shift else accents]), EXTRA]
            rows = [[Key('text', c) for c in row] for row in texts]
            switch = Key('page', 'letters', 'ABC', width=1.5)
        else:
            top, middle, bottom = LETTERS[self.layout]
            middle += self.extra_letter or ''
            case = str.upper if self.shift else str.lower
            rows = [[Key('text', c if c == 'ß' else case(c)) for c in row] for row in (top, middle, bottom)]
            rows[2].insert(0, Key('shift', icon='shift', width=1.5))
            switch = Key('page', 'symbols', '?123', width=1.5)
        rows[0].append(back)
        space = Key('text', ' ', icon='space', width=4)
        extras = [Key('text', ',')]
        if self.purpose == PURPOSE_EMAIL:
            extras = [Key('text', '@')]
        elif self.purpose == PURPOSE_URL:
            extras = [Key('text', '/')]
        tail = [Key('text', '.')]
        if self.purpose in (PURPOSE_EMAIL, PURPOSE_URL):
            tail.append(Key('text', '.com', width=1.5))
        rows.append([switch, *extras, space, *tail, *arrows, enter])
        return rows

    # ------------------------------------------------------------------ navigation
    @staticmethod
    def _spans(row):
        """(start, end) of every key, in key units, the row centred on 0."""
        x = -sum(k.width for k in row) / 2
        spans = []
        for k in row:
            spans.append((x, x + k.width))
            x += k.width
        return spans

    def focused(self):
        rows = self.rows()
        self.row = min(self.row, len(rows) - 1)
        self.col = min(self.col, len(rows[self.row]) - 1)
        return rows[self.row][self.col]

    def move(self, dx, dy):
        rows = self.rows()
        self.focused()
        if dx:
            self.col = (self.col + dx) % len(rows[self.row])
            return
        a, b = self._spans(rows[self.row])[self.col]
        self.row = (self.row + dy) % len(rows)
        mid = (a + b) / 2
        spans = self._spans(rows[self.row])
        self.col = min(range(len(spans)), key=lambda n: abs((spans[n][0] + spans[n][1]) / 2 - mid))

    def press(self):
        """OK on the focused key. Returns the key if the field must receive it."""
        key = self.focused()
        if key.action == 'shift':
            self.shift = not self.shift
        elif key.action == 'page':
            self.page = key.value
            # on the key that goes back: another OK must not type what took its place
            self.row, self.col = next((r, c) for r, row in enumerate(self.rows())
                                      for c, k in enumerate(row) if k.action == 'page')
        else:
            if key.action == 'text':
                self.shift = False
            return key
        return None

    # ------------------------------------------------------------------ drawing
    @staticmethod
    def _shown(metrics, before, after, room):
        """The text in one line, cut at the ends so that the cursor is always seen."""
        before, after = before.translate(NEW_LINES), after.translate(NEW_LINES)
        left = max(room / 2, room - metrics.horizontalAdvance(before + '||'))    # one to spare: widths are rounded
        after = metrics.elidedText(after, Qt.TextElideMode.ElideRight, int(left))
        left = room - metrics.horizontalAdvance('|' + after)
        return metrics.elidedText(before, Qt.TextElideMode.ElideLeft, int(left)) + '|' + after

    def paint(self, p: QPainter, width, height, scale):
        sc = scale
        p.setRenderHints(QPainter.RenderHint.Antialiasing | QPainter.RenderHint.TextAntialiasing)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(theme.SURFACE)
        p.drawRect(QRectF(0, 0, width, height))

        before, after = self.preview
        if self.secret:
            before, after = '•' * len(before), '•' * len(after)
        p.setFont(font(sc(30)))
        p.setPen(theme.TEXT)
        room = width - sc(240)
        p.drawText(QRectF(sc(120), sc(8), room, sc(56)), Qt.AlignmentFlag.AlignCenter,
                   self._shown(p.fontMetrics(), before, after, room))

        rows = self.rows()
        self.focused()
        top, gap = sc(72), sc(8)
        key_h = (height - top - sc(20)) / len(rows) - gap
        widest = max(sum(k.width for k in row) for row in rows)
        unit = min(sc(112), (width - sc(80)) / widest)
        for r, row in enumerate(rows):
            for c, (key, (a, _)) in enumerate(zip(row, self._spans(row))):
                rect = QRectF(width / 2 + a * unit + gap / 2, top + r * (key_h + gap),
                              key.width * unit - gap, key_h)
                on = (r, c) == (self.row, self.col)
                if on:
                    rect = rect.adjusted(-sc(4), -sc(4), sc(4), sc(4))
                p.setPen(Qt.PenStyle.NoPen)
                lit = key.action == 'shift' and self.shift
                p.setBrush(theme.FOCUS_BG if on else theme.ACCENT if lit else theme.SURFACE_3)
                p.drawRoundedRect(rect, sc(10), sc(10))
                color = theme.FOCUS_TEXT if on or lit else theme.TEXT
                if key.icon:
                    draw_icon(p, key.icon, rect, color, px=sc(30))
                else:
                    p.setPen(color)
                    p.setFont(font(sc(30), QFont.Weight.Medium))
                    p.drawText(rect, Qt.AlignmentFlag.AlignCenter, key.label)
