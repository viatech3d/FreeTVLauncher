"""
SidePanel: Android TV settings side panel.

A right-aligned dark panel that slides over the home screen (which is
dimmed), with a stack of pages navigated with the D-pad:
  Up/Down move, OK/Right enter, Back/Left go back, Back on the root closes.

Page items:
  action  - run a callback
  page    - open a sub page (chevron)
  toggle  - on/off switch
  radio   - single choice (radio icon)
  check   - multi choice (checkbox icon)
  info    - read-only two line entry
  header  - small section caption (not focusable)
  note    - wrapped text (not focusable)
  tile    - quick-settings tile (laid out 3 per row)
  notice  - notification card: OK runs it, Right dismisses it
A TextInput page shows a field and an on-screen keyboard usable with the
remote (physical keyboards can type too).
"""
import time

from PyQt6.QtCore import Qt, QRect, QRectF, QPointF, QTimer, pyqtSignal
from PyQt6.QtGui import QColor, QPainter, QFont, QFontMetrics, QKeyEvent, QPen
from PyQt6.QtWidgets import QWidget

from modules.i18n import LANGUAGE, tr
from modules.atv import theme
from modules.atv.theme import draw_icon, font, with_alpha
from modules.atv.anim import Animator
from modules.keyboard.board import LANGUAGES

W = QFont.Weight
OK_KEYS = (Qt.Key.Key_Return, Qt.Key.Key_Enter, Qt.Key.Key_Select)
BACK_KEYS = (Qt.Key.Key_Escape, Qt.Key.Key_Back)
ACCENTS = {'de': 'äöüß', **{lang: accents for lang, (_, _, accents) in LANGUAGES.items() if accents}}


class Item:
    # Subtitles and states can be live values that run a program (nmcli, wpctl).
    # They are read again after a key press or every few seconds, not on every
    # frame of an animation.
    MAX_AGE_S = 2.0
    _epoch = 0

    @classmethod
    def invalidate_all(cls):
        cls._epoch += 1

    def _cached(self, name, fn):
        now = time.monotonic()
        hit = self._cache.get(name)
        if hit and hit[0] == Item._epoch and now - hit[1] < self.MAX_AGE_S:
            return hit[2]
        value = fn()
        self._cache[name] = (Item._epoch, now, value)
        return value

    def __init__(self, kind, title='', subtitle=None, icon=None, on=None, value=None,
                 enabled=True, page=None, danger=False, keep_open=False, step=5, when='', dismiss=None,
                 key=None):
        self.kind = kind
        self.key = key          # what it is, in a list that changes by itself: the focus follows it
        self.title = title
        self._subtitle = subtitle
        self.icon = icon
        self.on = on            # callback
        self.value = value      # callable -> bool (toggle/radio/check/tile state)
        self.enabled = enabled
        self.page = page        # callable -> Page   (kind == 'page')
        self.danger = danger
        self.keep_open = keep_open
        self.step = step        # slider: on(delta) is called with +/-step
        self.when = when        # notice: how long ago
        self.dismiss = dismiss  # notice: throws it away
        self._cache = {}

    @property
    def subtitle(self):
        s = self._subtitle
        if not callable(s):
            return s
        return self._cached('subtitle', lambda: self._safe(s, None))

    def state(self):
        if not self.value:
            return False
        return self._cached('state', lambda: bool(self._safe(self.value, False)))

    @staticmethod
    def _safe(fn, default):
        try:
            return fn()
        except Exception:
            return default

    @property
    def focusable(self):
        return self.kind not in ('header', 'note')


class Page:
    home_key = None         # the item to focus when the focused one is gone

    def __init__(self, title, items=None, build=None, desc=None, breadcrumb=None, on_leave=None):
        self.title = title
        self._items = items or []
        self.build = build
        self.desc = desc
        self.breadcrumb = breadcrumb
        self.on_leave = on_leave
        self.idx = 0
        self.scroll = 0.0
        self.items = []
        self.refresh()

    def refresh(self):
        key = self.items[self.idx].key if self.idx < len(self.items) else None
        if self.build:
            try:
                self.items = list(self.build())
            except Exception as e:
                print(f"[panel] page build error: {e}")
                self.items = [Item('info', 'Error', str(e), icon='info')]
        else:
            self.items = list(self._items)
        if not self.items:
            self.items = [Item('info', tr('No items'), None)]
        if key is not None:
            # gone: to the page's own choice, never to whatever took its place
            at = {it.key: i for i, it in enumerate(self.items) if it.key is not None}
            self.idx = at.get(key, at.get(self.home_key, 0))
        self.idx = min(self.idx, len(self.items) - 1)
        if not self.items[self.idx].focusable:
            self.idx = next((i for i, it in enumerate(self.items) if it.focusable), 0)


class TextInput(Page):
    LETTERS = ["1234567890", "qwertyuiop", "asdfghjklñ", "zxcvbnm,.-"]
    SYMBOLS = ["!@#$%&*()=", "/\\:;\"'+?_~", "<>[]{}|^`¿", "¡€£·,.-@/:"]
    SPECIAL = [('mode', 2), ('shift', 1), ('space', 4), ('bksp', 1), ('done', 2)]

    def __init__(self, title, text='', on_done=None, desc=None, password=False, breadcrumb=None):
        self.text = text or ''
        self.on_done = on_done
        self.password = password
        self.symbols = False
        known = ''.join(self.LETTERS + self.SYMBOLS)
        self.accents = ''.join(c for c in ACCENTS.get(LANGUAGE, '') if c not in known)     # with the symbols
        self.shift = False
        self.pressed = False     # OK was pressed here: until then, its repeats are of the press that opened it
        self.kr, self.kc = 1, 0
        super().__init__(title, items=[Item('info', '')], desc=desc, breadcrumb=breadcrumb)

    def rows(self):
        base = self.SYMBOLS if self.symbols else self.LETTERS
        out = []
        for r in base:
            out.append([(ch.upper() if self.shift else ch, 1) for ch in r])
        if self.symbols and self.accents:
            span = min(1, 10 / len(self.accents))
            out.append([(ch.upper() if self.shift and ch != 'ß' else ch, span) for ch in self.accents])
        out.append(list(self.SPECIAL))
        return out

    def key_at(self):
        rows = self.rows()
        self.kr = max(0, min(self.kr, len(rows) - 1))
        row = rows[self.kr]
        self.kc = max(0, min(self.kc, len(row) - 1))
        return row[self.kc][0]

    def col_x(self, r, c):
        return sum(span for _, span in self.rows()[r][:c])

    def col_at_x(self, r, x):
        acc = 0
        for i, (_, span) in enumerate(self.rows()[r]):
            if acc <= x < acc + span:
                return i
            acc += span
        return len(self.rows()[r]) - 1

    def press(self, k):
        """Returns 'done' when the user confirmed."""
        if k == 'mode':
            self.symbols = not self.symbols
            self.kr, self.kc = len(self.rows()) - 1, 0      # the row of accents moves this key
        elif k == 'shift':
            self.shift = not self.shift
        elif k == 'space':
            self.text += ' '
        elif k == 'bksp':
            self.text = self.text[:-1]
        elif k == 'done':
            return 'done'
        else:
            self.text += k
            if self.shift:
                self.shift = False
        return None


def wait_label(seconds):
    return f'{seconds} s' if seconds < 60 else f'{seconds // 60}:{seconds % 60:02d} min'


class PinInput(Page):
    """4-digit PIN pad. on_pin(pin) returns an error message, or None when accepted.

    wait() tells the seconds left after too many attempts: until it is 0 the digits
    do nothing. With `instead`, the page is a list of those items, without the pad:
    no PIN can be accepted."""
    KEYS = [['1', '2', '3'], ['4', '5', '6'], ['7', '8', '9'], ['bksp', '0', 'help']]

    def __init__(self, title, on_pin, desc=None, on_help=None, length=4, breadcrumb=None, wait=None, instead=None):
        self.pin = ''
        self.error = ''
        self.on_pin = on_pin
        self.on_help = on_help
        self.length = length
        self.wait = wait
        self.left = 0           # seconds, as of the last check_wait
        self.has_pad = not instead
        self.kr, self.kc = 0, 1
        super().__init__(title, items=instead or [Item('info', '')], desc=desc, breadcrumb=breadcrumb)

    def key_at(self):
        return self.KEYS[self.kr][self.kc]

    def check_wait(self):
        """The seconds left. A wait that starts or ends leaves no digits behind."""
        left = self.wait() if self.wait and self.has_pad else 0
        if bool(left) != bool(self.left):
            self.pin = ''
            if not left:
                self.error = ''
        self.left = left
        return left

    def press(self, k):
        if k == 'help':
            if self.on_help:
                self.on_help()
        elif self.check_wait():
            self.error = tr('Too many attempts. Wait {0}').format(wait_label(self.left))
        elif k == 'bksp':
            self.pin = self.pin[:-1]
        elif len(self.pin) < self.length:
            self.pin += k
            self.error = ''
            if len(self.pin) == self.length:
                pin, self.pin = self.pin, ''
                self.error = self.on_pin(pin) or ''
                self.check_wait()


class KeyCapture(Page):
    """Waits for the next key press (remote/keyboard) and hands it to on_key."""
    def __init__(self, title, on_key, desc=None, seconds=8, breadcrumb=None):
        self.on_key = on_key
        self.deadline = time.monotonic() + seconds
        super().__init__(title, items=[Item('info', '')], desc=desc, breadcrumb=breadcrumb)


class SidePanel(QWidget):
    closed = pyqtSignal()

    def __init__(self, parent, scale, sound=None):
        super().__init__(parent)
        self.s = scale
        self.sound = sound
        self.stack = []
        self.is_open = False
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.a = Animator(self, speed=18.0)
        self.a.jump('open', 0.0)
        self._hits = []
        self.locked = False          # PIN boot lock: cannot be dismissed
        self._capture_timer = QTimer(self)
        self._capture_timer.timeout.connect(self._capture_tick)
        self._wait_timer = QTimer(self)     # only with a PIN pad that waits in sight
        self._wait_timer.setInterval(250)
        self._wait_timer.timeout.connect(self._watch_wait)
        self.hide()

    # ------------------------------------------------------------------ API
    @property
    def pw(self):
        return self.s(700)

    def open(self, page):
        for pg in reversed(self.stack):
            self._leave(pg)
        self.stack = [page]
        self.is_open = True
        self.setGeometry(self.parentWidget().rect())
        self.show()
        self.raise_()
        self.setFocus()
        self.activateWindow()
        self.a.set('open', 1.0)
        self.a.jump('pg', 1.0)
        self._sound('navigate')
        self._watch_wait()
        self.update()

    def close(self, silent=False, force=False):
        if not self.is_open or (self.locked and not force):
            return
        for pg in reversed(self.stack):
            self._leave(pg)
        self.is_open = False
        self.stack = []
        self.a.set('open', 0.0)
        if not silent:
            self._sound('back')
        self._wait_timer.stop()
        self.hide()
        self.closed.emit()

    def push(self, page):
        self.stack.append(page)
        if isinstance(page, KeyCapture):
            self._capture_timer.start(250)
        self.a.jump('pg', 0.0)
        self.a.set('pg', 1.0)
        self._watch_wait()
        self.update()

    def pop(self):
        if len(self.stack) <= 1:
            self.close()
            return
        if self.locked and len(self.stack) <= 1:
            return
        self._leave(self.stack.pop())
        self.stack[-1].refresh()
        self.a.jump('pg', 0.0)
        self.a.set('pg', 1.0)
        self._sound('back')
        self._watch_wait()
        self.update()

    def replace(self, page):
        if self.stack:
            self._leave(self.stack.pop())
        self.push(page)

    def refresh(self):
        if self.stack:
            self.stack[-1].refresh()
            self.update()

    def confirm(self, title, desc, ok_label, on_ok, danger=False, icon='check', cancel_label=tr('Cancel')):
        def _ok():
            self.pop()
            on_ok()
        page = Page(title, desc=desc, items=[
            Item('action', ok_label, icon=icon, on=_ok, danger=danger),
            Item('action', cancel_label, icon='close', on=self.pop),
        ], breadcrumb=self.stack[-1].title if self.stack else None)
        page.idx = 1   # focus "Cancel": a stray OK press never confirms
        self.push(page)

    def text_input(self, title, text, on_done, desc=None, password=False):
        def done(value):
            self.pop()
            on_done(value)
        self.push(TextInput(title, text, on_done=done, desc=desc, password=password,
                            breadcrumb=self.stack[-1].title if self.stack else None))

    def _leave(self, pg):
        if pg.on_leave:
            try:
                pg.on_leave()
            except Exception as e:
                print(f"[panel] on_leave error: {e}")

    def _sound(self, name):
        try:
            if self.sound:
                getattr(self.sound, name)()
        except Exception:
            pass

    # ------------------------------------------------------------------ painting
    def paintEvent(self, ev):
        if not self.stack:
            return
        s = self.s
        p = QPainter(self)
        p.setRenderHints(QPainter.RenderHint.Antialiasing | QPainter.RenderHint.TextAntialiasing)
        self._hits = []
        op = self.a.get('open', 1.0)
        p.fillRect(self.rect(), QColor(0, 0, 0, int(120 * op)))
        x0 = self.width() - self.pw * (0.25 + 0.75 * op)
        panel = QRectF(x0, 0, self.pw + s(40), self.height())
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(theme.SURFACE)
        p.drawRoundedRect(panel, s(28), s(28))
        page = self.stack[-1]
        pg = self.a.get('pg', 1.0)
        p.setOpacity(op * (0.2 + 0.8 * pg))
        p.translate((1 - pg) * s(48), 0)
        self._paint_page(p, page, x0)
        p.end()

    def _paint_header(self, p, page, x0):
        s = self.s
        x = x0 + s(48)
        w = self.pw - s(96)
        y = s(64)
        if page.breadcrumb:
            p.setPen(theme.TEXT_2)
            p.setFont(font(s(20), W.Medium))
            p.drawText(QRectF(x, y, w, s(28)), Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
                       theme.elide(p, page.breadcrumb, w))
            y += s(34)
        p.setPen(theme.TEXT)
        p.setFont(font(s(38), W.Normal))
        p.drawText(QRectF(x, y, w, s(52)), Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
                   theme.elide(p, page.title, w))
        y += s(66)
        if page.desc:
            desc = page.desc() if callable(page.desc) else page.desc
            p.setPen(theme.TEXT_2)
            p.setFont(font(s(20)))
            br = p.boundingRect(QRectF(x, y, w, s(400)), Qt.TextFlag.TextWordWrap | Qt.AlignmentFlag.AlignLeft, desc)
            p.drawText(QRectF(x, y, w, br.height()), Qt.TextFlag.TextWordWrap | Qt.AlignmentFlag.AlignLeft, desc)
            y += br.height() + s(24)
        return y

    def _item_h(self, it):
        s = self.s
        if it.kind == 'slider':
            return s(104)
        if it.kind == 'header':
            return s(56)
        if it.kind == 'note':
            fm = QFontMetrics(font(s(19)))
            br = fm.boundingRect(QRect(0, 0, int(self.pw - s(96)), s(400)), Qt.TextFlag.TextWordWrap, it.title)
            return br.height() + s(12)
        if it.kind == 'tile':
            return s(138)
        if it.kind == 'notice':
            title, text = self._notice_heights(it)
            return title + text + s(62)
        return s(88) if it.subtitle else s(68)

    def _notice_heights(self, it):
        """Height of the title and of the text of a card, both wrapped."""
        s = self.s
        box = QRect(0, 0, int(self.pw - s(64 + 100)), s(600))

        def height(text, f, most):
            if not text:
                return 0
            fm = QFontMetrics(f)
            return min(fm.boundingRect(box, Qt.TextFlag.TextWordWrap, text).height(), fm.lineSpacing() * most)
        return (height(it.title, font(s(22), W.Medium), 2),
                height(it.subtitle, font(s(19)), 6))

    def _paint_notice(self, p, it, r, focused):
        s = self.s
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(theme.FOCUS_BG if focused else theme.SURFACE_2)
        p.drawRoundedRect(r, s(18), s(18))
        fg = theme.FOCUS_TEXT if focused else theme.TEXT
        fg2 = with_alpha(theme.FOCUS_TEXT, 0.72) if focused else theme.TEXT_2
        draw_icon(p, it.icon or 'info', QRectF(r.left() + s(20), r.top() + s(16), s(36), s(36)),
                  QColor('#1A73E8') if focused else theme.ACCENT, px=s(30))
        x, w = r.left() + s(76), r.width() - s(100)
        title_h, text_h = self._notice_heights(it)
        wrap = Qt.TextFlag.TextWordWrap | Qt.AlignmentFlag.AlignLeft
        y = r.top() + s(18)
        p.setPen(fg)
        p.setFont(font(s(22), W.Medium))
        p.drawText(QRectF(x, y, w, title_h), wrap, it.title)
        y += title_h + s(4)
        if text_h:
            p.setPen(fg2)
            p.setFont(font(s(19)))
            p.drawText(QRectF(x, y, w, text_h), wrap, it.subtitle)
            y += text_h
        p.setPen(fg2)
        p.setFont(font(s(17)))
        line = QRectF(x, y + s(4), w, s(24))
        p.drawText(line, Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, it.when)
        if focused:
            p.drawText(line, Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter, tr('▶ Dismiss'))

    def _layout_items(self, page, x0, top):
        """Returns list of (item_index, QRectF) in page coordinates (before scroll)."""
        s = self.s
        x = x0 + s(32)
        w = self.pw - s(64)
        y = top
        out = []
        i = 0
        items = page.items
        while i < len(items):
            it = items[i]
            if it.kind == 'tile':
                group = []
                while i < len(items) and items[i].kind == 'tile':
                    group.append(i)
                    i += 1
                tw = (w - s(16) * 2) / 3
                for gi, idx in enumerate(group):
                    r, c = divmod(gi, 3)
                    out.append((idx, QRectF(x + c * (tw + s(16)), y + r * (s(138) + s(16)), tw, s(138))))
                rows = (len(group) + 2) // 3
                y += rows * (s(138) + s(16)) + s(12)
                continue
            h = self._item_h(it)
            out.append((i, QRectF(x, y, w, h)))
            y += h + s(6)
            i += 1
        return out

    def _paint_page(self, p, page, x0):
        if isinstance(page, TextInput):
            self._paint_text_input(p, page, x0)
            return
        if isinstance(page, PinInput) and page.has_pad:
            self._paint_pin(p, page, x0)
            return
        if isinstance(page, KeyCapture):
            self._paint_capture(p, page, x0)
            return
        s = self.s
        top = self._paint_header(p, page, x0)
        layout = self._layout_items(page, x0, top)
        page._layout = layout
        # scroll to keep focus visible
        view_top, view_bot = top, self.height() - s(48)
        rects = dict(layout)
        fr = rects.get(page.idx)
        target = page.scroll
        if fr is not None:
            # headings and notes take no focus: they come into view with the item next to them
            first = last = page.idx
            while first > 0 and not page.items[first - 1].focusable:
                first -= 1
            while last + 1 < len(page.items) and not page.items[last + 1].focusable:
                last += 1
            view = view_bot - view_top
            top_y = max(rects[first].top(), fr.bottom() - view)
            bottom_y = fr.bottom()
            if last + 1 == len(page.items):
                bottom_y = max(bottom_y, min(rects[last].bottom(), fr.top() + view))
            if bottom_y - target > view_bot:
                target = bottom_y - view_bot
            if top_y - target < view_top:
                target = top_y - view_top
        target = max(0.0, target)
        page.scroll = target
        key = ('scroll', id(page))
        self.a.set(key, target)
        sc = self.a.get(key, target)
        p.save()
        p.setClipRect(QRectF(x0, view_top - s(8), self.pw, view_bot - view_top + s(56)))
        for i, r in layout:
            rr = r.translated(0, -sc)
            if rr.bottom() < view_top - s(100) or rr.top() > self.height():
                continue
            self._paint_item(p, page.items[i], rr, i == page.idx)
            self._hits.append((rr, ('item', i)))
        p.restore()

    def _paint_item(self, p, it, r, focused):
        s = self.s
        if it.kind == 'header':
            p.setPen(theme.TEXT_2)
            p.setFont(font(s(19), W.Medium))
            p.drawText(r.adjusted(s(16), 0, 0, -s(6)), Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignBottom, it.title)
            return
        if it.kind == 'note':
            p.setPen(theme.TEXT_2)
            p.setFont(font(s(19)))
            p.drawText(r.adjusted(s(16), s(4), -s(16), 0), Qt.TextFlag.TextWordWrap | Qt.AlignmentFlag.AlignLeft, it.title)
            return
        if it.kind == 'tile':
            self._paint_tile(p, it, r, focused)
            return
        if it.kind == 'notice':
            self._paint_notice(p, it, r, focused)
            return
        if focused:
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(theme.FOCUS_BG)
            p.drawRoundedRect(r, s(16), s(16))
        fg = theme.FOCUS_TEXT if focused else theme.TEXT
        fg2 = with_alpha(theme.FOCUS_TEXT, 0.72) if focused else theme.TEXT_2
        if it.danger and not focused:
            fg = theme.DANGER
        if not it.enabled:
            fg = with_alpha(fg, 0.45)
            fg2 = with_alpha(fg2, 0.45)
        x = r.left() + s(20)
        if it.kind in ('radio', 'check'):
            on = it.state()
            ic = ('radio_on' if on else 'radio_off') if it.kind == 'radio' else ('checkbox_on' if on else 'checkbox_off')
            col = fg if focused else (theme.ACCENT if on else fg2)
            draw_icon(p, ic, QRectF(x, r.top(), s(36), r.height()), col, px=s(30))
            x += s(52)
        elif it.icon:
            draw_icon(p, it.icon, QRectF(x, r.top(), s(36), r.height()), fg, px=s(30))
            x += s(56)
        if it.kind == 'slider':
            self._paint_slider(p, it, r, focused, x, fg, fg2)
            return
        right_w = s(80) if it.kind in ('toggle', 'page') else s(16)
        tw = r.right() - right_w - x
        sub = it.subtitle
        if sub:
            p.setPen(fg)
            p.setFont(font(s(23), W.Medium))
            p.drawText(QRectF(x, r.top() + s(14), tw, s(32)), Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
                       theme.elide(p, it.title, tw))
            p.setPen(fg2)
            p.setFont(font(s(19)))
            p.drawText(QRectF(x, r.top() + s(46), tw, s(28)), Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
                       theme.elide(p, str(sub), tw))
        else:
            p.setPen(fg)
            p.setFont(font(s(23), W.Medium))
            p.drawText(QRectF(x, r.top(), tw, r.height()), Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
                       theme.elide(p, it.title, tw))
        if it.kind == 'toggle':
            on = it.state()
            tw_, th_ = s(52), s(30)
            tr = QRectF(r.right() - s(24) - tw_, r.center().y() - th_ / 2, tw_, th_)
            p.setPen(Qt.PenStyle.NoPen)
            if on:
                p.setBrush(QColor('#1A73E8') if focused else theme.ACCENT)
            else:
                p.setBrush(QColor('#9AA0A6') if focused else theme.SURFACE_3)
            p.drawRoundedRect(tr, th_ / 2, th_ / 2)
            k = th_ - s(8)
            kx = tr.right() - s(4) - k if on else tr.left() + s(4)
            p.setBrush(QColor('white') if (on or focused) else QColor('#C4C7CC'))
            p.drawEllipse(QRectF(kx, tr.top() + s(4), k, k))
        elif it.kind == 'page':
            draw_icon(p, 'chevron_right', QRectF(r.right() - s(56), r.top(), s(36), r.height()), fg2, px=s(30))

    def _paint_tile(self, p, it, r, focused):
        s = self.s
        on = it.state()
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(theme.FOCUS_BG if focused else theme.SURFACE_2)
        p.drawRoundedRect(r, s(18), s(18))
        fg = theme.FOCUS_TEXT if focused else theme.TEXT
        icol = (QColor('#1A73E8') if focused else theme.ACCENT) if on else fg
        draw_icon(p, it.icon or 'settings', QRectF(r.left() + s(18), r.top() + s(16), s(40), s(40)), icol, px=s(34))
        p.setPen(fg)
        p.setFont(font(s(20), W.Medium))
        p.drawText(QRectF(r.left() + s(18), r.top() + s(66), r.width() - s(30), s(28)),
                   Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, theme.elide(p, it.title, r.width() - s(30)))
        sub = it.subtitle
        if sub:
            p.setPen(with_alpha(theme.FOCUS_TEXT, 0.7) if focused else theme.TEXT_2)
            p.setFont(font(s(17)))
            p.drawText(QRectF(r.left() + s(18), r.top() + s(96), r.width() - s(30), s(26)),
                       Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, theme.elide(p, str(sub), r.width() - s(30)))

    def _kbd_geom(self, page, x0, top):
        s = self.s
        x = x0 + s(40)
        w = self.pw - s(80)
        unit = w / 10
        keys = []
        for ri, row in enumerate(page.rows()):
            acc = 0
            for ci, (k, span) in enumerate(row):
                keys.append((ri, ci, k, QRectF(x + acc * unit + s(3), top + ri * s(74) + s(3), span * unit - s(6), s(68))))
                acc += span
        return keys

    def _paint_text_input(self, p, page, x0):
        s = self.s
        top = self._paint_header(p, page, x0)
        x = x0 + s(40)
        w = self.pw - s(80)
        field = QRectF(x, top, w, s(68))
        p.setPen(QPen(theme.ACCENT, s(2)))
        p.setBrush(theme.SURFACE_2)
        p.drawRoundedRect(field, s(12), s(12))
        shown = ('•' * len(page.text)) if page.password else page.text
        p.setPen(theme.TEXT)
        p.setFont(font(s(26)))
        fm = p.fontMetrics()
        avail = w - s(40)
        while fm.horizontalAdvance(shown) > avail and shown:
            shown = shown[1:]
        p.drawText(field.adjusted(s(20), 0, -s(20), 0), Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, shown)
        cx = field.left() + s(20) + fm.horizontalAdvance(shown) + s(2)
        p.fillRect(QRectF(cx, field.top() + s(16), s(2), field.height() - s(32)), theme.ACCENT)
        ktop = top + s(100)
        cur = page.key_at()
        for ri, ci, k, r in self._kbd_geom(page, x0, ktop):
            focused = (ri == page.kr and ci == page.kc)
            special = len(k) > 1
            active = (k == 'shift' and page.shift) or (k == 'mode' and page.symbols)
            p.setPen(Qt.PenStyle.NoPen)
            if focused:
                p.setBrush(theme.FOCUS_BG)
            elif k == 'done':
                p.setBrush(QColor('#1A73E8'))
            else:
                p.setBrush(theme.SURFACE_3 if special else theme.SURFACE_2)
            p.drawRoundedRect(r, s(12), s(12))
            fg = theme.FOCUS_TEXT if focused else (theme.ACCENT if active else theme.TEXT)
            if k == 'shift':
                draw_icon(p, 'shift', r, fg, px=s(30))
            elif k == 'bksp':
                draw_icon(p, 'backspace', r, fg, px=s(28))
            elif k == 'space':
                draw_icon(p, 'space', r, fg, px=s(34))
            elif k == 'done':
                p.setPen(fg if focused else QColor('white'))
                p.setFont(font(s(21), W.Medium))
                p.drawText(r, Qt.AlignmentFlag.AlignCenter, tr('OK'))
            elif k == 'mode':
                p.setPen(fg)
                p.setFont(font(s(21), W.Medium))
                p.drawText(r, Qt.AlignmentFlag.AlignCenter, 'abc' if page.symbols else '?123')
            else:
                p.setPen(fg)
                p.setFont(font(s(26)))
                p.drawText(r, Qt.AlignmentFlag.AlignCenter, k)
            self._hits.append((r, ('key', ri, ci)))
        p.setPen(theme.TEXT_3)
        p.setFont(font(s(18)))
        y = ktop + len(page.rows()) * s(74) + s(20)
        p.drawText(QRectF(x, y, w, s(60)), Qt.TextFlag.TextWordWrap | Qt.AlignmentFlag.AlignLeft,
                   tr('Back to cancel.'))


    def _paint_slider(self, p, it, r, focused, x, fg, fg2):
        s = self.s
        try:
            v = max(0, min(100, int(it.value())))
        except Exception:
            v = 0
        p.setPen(fg)
        p.setFont(font(s(23), W.Medium))
        p.drawText(QRectF(x, r.top() + s(12), r.right() - x - s(90), s(32)),
                   Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, it.title)
        p.setFont(font(s(21), W.Medium))
        p.drawText(QRectF(r.right() - s(100), r.top() + s(12), s(76), s(32)),
                   Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter, f"{v}")
        track = QRectF(x, r.top() + s(64), r.right() - x - s(28), s(8))
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor(0, 0, 0, 50) if focused else theme.SURFACE_3)
        p.drawRoundedRect(track, s(4), s(4))
        p.setBrush(QColor('#1A73E8') if focused else theme.ACCENT)
        p.drawRoundedRect(QRectF(track.left(), track.top(), track.width() * v / 100, track.height()), s(4), s(4))
        k = s(22)
        p.drawEllipse(QRectF(track.left() + track.width() * v / 100 - k / 2, track.center().y() - k / 2, k, k))
        if focused:
            p.setPen(fg2)
            p.setFont(font(s(16)))
            p.drawText(QRectF(x, r.top() + s(76), track.width(), s(24)),
                       Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, tr('◀ ▶ to adjust'))

    def _paint_pin(self, p, page, x0):
        s = self.s
        top = self._paint_header(p, page, x0)
        cx = x0 + self.pw / 2
        d = s(22)
        gap = s(26)
        total = page.length * d + (page.length - 1) * gap
        if page.left:       # in the place of the digits and of the error
            p.setPen(theme.DANGER)
            p.setFont(font(s(22), W.Medium))
            p.drawText(QRectF(x0, top, self.pw, s(34)), Qt.AlignmentFlag.AlignCenter, tr('Too many attempts'))
            p.setPen(theme.TEXT)
            p.setFont(font(s(30), W.Medium))
            p.drawText(QRectF(x0, top + s(36), self.pw, s(46)), Qt.AlignmentFlag.AlignCenter,
                       tr('Wait {0}').format(wait_label(page.left)))
        else:
            for i in range(page.length):
                rr = QRectF(cx - total / 2 + i * (d + gap), top + s(10), d, d)
                p.setPen(QPen(theme.TEXT, s(2)))
                p.setBrush(theme.TEXT if i < len(page.pin) else Qt.BrushStyle.NoBrush)
                p.drawEllipse(rr)
        y = top + s(56)
        if page.error and not page.left:
            p.setPen(theme.DANGER)
            p.setFont(font(s(19), W.Medium))
            p.drawText(QRectF(x0, y, self.pw, s(28)), Qt.AlignmentFlag.AlignCenter, page.error)
        y += s(44)
        k = s(96)
        kg = s(18)
        gx = cx - (3 * k + 2 * kg) / 2
        for ri, row in enumerate(page.KEYS):
            for ci, key in enumerate(row):
                rect = QRectF(gx + ci * (k + kg), y + ri * (k + kg), k, k)
                focused = (ri == page.kr and ci == page.kc)
                if key == 'help' and not page.on_help:
                    continue
                p.setPen(Qt.PenStyle.NoPen)
                p.setBrush(theme.FOCUS_BG if focused else theme.SURFACE_2)
                p.drawEllipse(rect)
                fg = theme.FOCUS_TEXT if focused else theme.TEXT
                if page.left and key != 'help':     # it does nothing now
                    fg = with_alpha(fg, 0.4)
                if key == 'bksp':
                    draw_icon(p, 'backspace', rect, fg, px=s(32))
                elif key == 'help':
                    p.setPen(fg)
                    text = tr('Forgot it?')
                    f = font(s(17), W.Medium)
                    wide = QFontMetrics(f).horizontalAdvance(text)
                    if wide > k - s(8):     # a long word is smaller, not cut
                        f = font(s(17) * (k - s(8)) / wide, W.Medium)
                    p.setFont(f)
                    p.drawText(rect, Qt.AlignmentFlag.AlignCenter, text)
                else:
                    p.setPen(fg)
                    p.setFont(font(s(36)))
                    p.drawText(rect, Qt.AlignmentFlag.AlignCenter, key)
                self._hits.append((rect, ('pin', ri, ci)))

    def _paint_capture(self, p, page, x0):
        s = self.s
        top = self._paint_header(p, page, x0)
        left = max(0, int(page.deadline - time.monotonic()) + 1)
        r = QRectF(x0 + s(48), top + s(20), self.pw - s(96), s(220))
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(theme.SURFACE_2)
        p.drawRoundedRect(r, s(20), s(20))
        draw_icon(p, 'remote', QRectF(r.left(), r.top() + s(30), r.width(), s(80)), theme.ACCENT, px=s(72))
        p.setPen(theme.TEXT)
        p.setFont(font(s(24), W.Medium))
        p.drawText(QRectF(r.left(), r.top() + s(120), r.width(), s(40)), Qt.AlignmentFlag.AlignCenter,
                   tr('Press the button now…'))
        p.setPen(theme.TEXT_2)
        p.setFont(font(s(19)))
        p.drawText(QRectF(r.left(), r.top() + s(165), r.width(), s(30)), Qt.AlignmentFlag.AlignCenter,
                   tr('Cancels in {0} s').format(left))

    def _capture_tick(self):
        page = self.stack[-1] if self.stack else None
        if not isinstance(page, KeyCapture):
            self._capture_timer.stop()
            return
        if time.monotonic() > page.deadline:
            self._capture_timer.stop()
            self.pop()
        self.update()

    def _watch_wait(self):
        """The countdown of the PIN pad on top, if it has one and it is in sight."""
        page = self.stack[-1] if self.stack else None
        if not isinstance(page, PinInput):
            self._wait_timer.stop()
            return
        shown = page.left
        if page.check_wait() != shown:
            self.update()
        if not (page.left and self.isVisible()):
            self._wait_timer.stop()
        elif not self._wait_timer.isActive():
            self._wait_timer.start()

    def showEvent(self, ev):
        super().showEvent(ev)
        self._watch_wait()

    def hideEvent(self, ev):
        super().hideEvent(ev)
        self._wait_timer.stop()

    def _key_pin(self, page, ev):
        key = ev.key()
        if key in BACK_KEYS:
            if not ev.isAutoRepeat():
                self.pop()
            return
        if key == Qt.Key.Key_Up and page.kr > 0:
            page.kr -= 1
        elif key == Qt.Key.Key_Down and page.kr < 3:
            page.kr += 1
        elif key == Qt.Key.Key_Left and page.kc > 0:
            page.kc -= 1
        elif key == Qt.Key.Key_Right and page.kc < 2:
            page.kc += 1
        elif key in OK_KEYS and not ev.isAutoRepeat():
            if page.key_at() == 'help' and not page.on_help:
                return
            if page.key_at() == 'help' or not page.check_wait():
                self._sound('select')
            page.press(page.key_at())
            return
        elif Qt.Key.Key_0 <= key <= Qt.Key.Key_9:
            if not ev.isAutoRepeat():       # held, it would complete wrong PINs
                page.press(chr(key))
            return
        elif key == Qt.Key.Key_Backspace:
            page.press('bksp')
            return
        else:
            return
        if page.key_at() == 'help' and not page.on_help:
            page.kc = 1
        self._sound('navigate')

    # ------------------------------------------------------------------ input
    def keyPressEvent(self, ev: QKeyEvent):
        Item.invalidate_all()      # the key may change what is shown
        if not self.stack:
            return
        page = self.stack[-1]
        key = ev.key()
        if isinstance(page, TextInput):
            self._key_text(page, ev)
            self.update()
            return
        if isinstance(page, PinInput) and page.has_pad:
            self._key_pin(page, ev)
            self._watch_wait()
            self.update()
            return
        if isinstance(page, KeyCapture):
            if not ev.isAutoRepeat():
                self._capture_timer.stop()
                self.pop()
                page.scan_code = ev.nativeScanCode()
                page.on_key(Qt.Key(key) if not isinstance(key, Qt.Key) else key)
            self.update()
            return
        it0 = page.items[page.idx]
        if it0.kind == 'slider' and key in (Qt.Key.Key_Left, Qt.Key.Key_Right):
            try:
                it0.on(it0.step if key == Qt.Key.Key_Right else -it0.step)
            except Exception as e:
                print(f"[panel] slider error: {e}")
            self._sound('navigate')
            self.update()
            return
        if key in BACK_KEYS or (key == Qt.Key.Key_Backspace):
            if not ev.isAutoRepeat():
                self.pop()
            return
        it = page.items[page.idx]
        if key == Qt.Key.Key_Up:
            self._move(page, -1, vertical=True)
        elif key == Qt.Key.Key_Down:
            self._move(page, 1, vertical=True)
        elif key == Qt.Key.Key_Left:
            if it.kind == 'tile':
                self._move(page, -1, vertical=False)
            elif not ev.isAutoRepeat():
                self.pop()
        elif key == Qt.Key.Key_Right:
            if it.kind == 'tile':
                self._move(page, 1, vertical=False)
            elif it.kind == 'notice' and it.dismiss and not ev.isAutoRepeat():
                self._sound('select')
                it.dismiss()
            elif it.kind == 'page' and not ev.isAutoRepeat():
                self._activate(page, it)
        elif key in OK_KEYS:
            if not ev.isAutoRepeat():
                self._activate(page, it)
        elif key in (Qt.Key.Key_HomePage, Qt.Key.Key_S) and not self.locked:
            self.close()
        self.update()

    def _move(self, page, d, vertical):
        items = page.items
        i = page.idx
        it = items[i]
        if it.kind == 'tile':
            start = i
            while start > 0 and items[start - 1].kind == 'tile':
                start -= 1
            end = i
            while end + 1 < len(items) and items[end + 1].kind == 'tile':
                end += 1
            pos = i - start
            if not vertical:
                if pos % 3 + d in (0, 1, 2) and start <= i + d <= end:
                    page.idx = i + d
                    self._sound('navigate')
                return
            ni = i + 3 * d
            if start <= ni <= end:
                page.idx = ni
                self._sound('navigate')
                return
            if d > 0 and (end - start) // 3 > pos // 3:
                page.idx = end
                self._sound('navigate')
                return
            i = end if d > 0 else start
        j = i + d
        while 0 <= j < len(items) and not items[j].focusable:
            j += d
        if 0 <= j < len(items):
            if items[j].kind == 'tile' and d < 0:
                # entering a tile grid from below: land on its first column of last row
                start = j
                while start > 0 and items[start - 1].kind == 'tile':
                    start -= 1
                j = start + ((j - start) // 3) * 3
            page.idx = j
            self._sound('navigate')

    def _activate(self, page, it):
        if not it.enabled or it.kind in ('slider', 'info'):
            return
        self._sound('select')
        if it.kind == 'page' and it.page:
            pg = it.page()
            if pg is not None:
                if not pg.breadcrumb:
                    pg.breadcrumb = page.title
                self.push(pg)
            return
        if it.on:
            try:
                it.on()
            except Exception as e:
                import traceback
                traceback.print_exc()
                print(f"[panel] action error: {e}")
        if self.stack and self.stack[-1] is page:
            page.refresh()
        self.update()

    def _key_text(self, page, ev):
        key = ev.key()
        if key in BACK_KEYS:
            if not ev.isAutoRepeat():
                self.pop()
            return
        rows = page.rows()
        if key == Qt.Key.Key_Up:
            if page.kr > 0:
                x = page.col_x(page.kr, page.kc)
                page.kr -= 1
                page.kc = page.col_at_x(page.kr, x)
                self._sound('navigate')
        elif key == Qt.Key.Key_Down:
            if page.kr < len(rows) - 1:
                x = page.col_x(page.kr, page.kc)
                page.kr += 1
                page.kc = page.col_at_x(page.kr, x)
                self._sound('navigate')
        elif key == Qt.Key.Key_Left:
            if page.kc > 0:
                page.kc -= 1
                self._sound('navigate')
        elif key == Qt.Key.Key_Right:
            if page.kc < len(rows[page.kr]) - 1:
                page.kc += 1
                self._sound('navigate')
        elif key in OK_KEYS:
            if not ev.isAutoRepeat():
                page.pressed = True
            elif not page.pressed or page.key_at() in ('done', 'shift', 'mode'):
                return
            self._press_key(page, page.key_at())
        elif key == Qt.Key.Key_Backspace:
            page.text = page.text[:-1]
        else:
            t = ev.text()
            if t and t.isprintable():
                page.text += t

    def _press_key(self, page, k):
        self._sound('select')
        if page.press(k) == 'done' and page.on_done:
            page.on_done(page.text)

    def mousePressEvent(self, ev):
        Item.invalidate_all()      # the key may change what is shown
        if not self.stack:
            return
        pos = ev.position()
        x0 = self.width() - self.pw
        if pos.x() < x0:
            if not self.locked:
                self.close()
            return
        page = self.stack[-1]
        for r, act in reversed(self._hits):
            if r.contains(QPointF(pos)):
                if act[0] == 'item':
                    page.idx = act[1]
                    self._activate(page, page.items[act[1]])
                elif act[0] == 'pin' and isinstance(page, PinInput):
                    page.kr, page.kc = act[1], act[2]
                    page.press(page.key_at())
                    self._watch_wait()
                elif act[0] == 'key' and isinstance(page, TextInput):
                    page.kr, page.kc = act[1], act[2]
                    self._press_key(page, page.key_at())
                self.update()
                return

    def wheelEvent(self, ev):
        Item.invalidate_all()      # the key may change what is shown
        if not self.stack or isinstance(self.stack[-1], TextInput):
            return
        d = ev.angleDelta().y()
        if d:
            self._move(self.stack[-1], -1 if d > 0 else 1, vertical=True)
            self.update()

    def resizeEvent(self, ev):
        super().resizeEvent(ev)
