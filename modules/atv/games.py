"""
GamesScreen - every game of every emulator as covers, in place of the emulators' windows.
GameMenu    - over a running game: carry on, save, load or quit.
"""
from PyQt6.QtCore import Qt, QRect, QRectF, QTimer, pyqtSignal
from PyQt6.QtGui import QColor, QPainter, QFont, QFontMetrics, QPen, QPixmap, QLinearGradient, QPainterPath
from PyQt6.QtWidgets import QWidget

from modules.i18n import tr
from modules.atv import theme, glyphs, games_look
from modules.atv.anim import Animator
from modules.atv.art import ArtCache
from modules.atv.cover_picker import CoverPicker
from modules.atv.resume_prompt import ResumePrompt, when_text
from modules.atv.theme import draw_icon, font
from modules.games import library as game_library, playtime
from modules.games.emulators import EMULATORS

OK_KEYS = (Qt.Key.Key_Return, Qt.Key.Key_Enter, Qt.Key.Key_Select, Qt.Key.Key_Space)
BACK_KEYS = (Qt.Key.Key_Escape, Qt.Key.Key_Back, Qt.Key.Key_Backspace)
GRID_WIDTH = 1060           # of a console list; the photo takes the rest
PREV_LETTER, NEXT_LETTER = Qt.Key.Key_BracketLeft, Qt.Key.Key_BracketRight     # LT / RT on a pad
LETTER_MS = 1100            # how long the letters stay after a jump


class GamesScreen(QWidget):
    play = pyqtSignal(object)           # a game
    options = pyqtSignal(object)        # a game: its page
    settings = pyqtSignal()
    find = pyqtSignal()                 # scan again (nothing found yet)
    closed = pyqtSignal()

    def __init__(self, parent, scale, art, store, library, covers):
        super().__init__(parent)
        self.s, self.art, self.store, self.library, self.covers = scale, art, store, library, covers
        self.games, self.shown, self.cover_files = [], [], {}
        self.tab, self.idx, self.zone = 'all', 0, 'grid'
        self.tabs = []
        self._pix = {}
        self._wanted = None             # asked for before the scan found it
        self._back, self._back_tab = None, None
        self._letters = []              # of the list, shown for a moment after a jump
        self.anim = Animator(self)
        self._letter_timer = QTimer(self, singleShot=True, interval=LETTER_MS)
        self._letter_timer.timeout.connect(self._hide_letter)
        self.picker = CoverPicker(self, scale, covers)
        self.prompt = ResumePrompt(self, scale)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.hide()

    def focusNextPrevChild(self, forward):
        return False                    # Tab changes the list, not the focus

    # ------------------------------------------------------------------ content
    def open(self, tab=None, select=None):
        self.setGeometry(self.parentWidget().rect())
        self.set_games(self.library.snapshot(), keep=False)
        known = any(t[0] == tab for t in self.tabs)
        if known or select:             # a list that is gone: the game is still among all
            self.tab = tab if known else 'all'
            self._filter(select)
        self._wanted = select if not any(g['path'] == select for g in self.games) else None
        self.zone = 'grid'
        self.picker.close()
        self.prompt.hide()
        self.show()
        self.raise_()
        self.setFocus()

    def close(self):
        self.hide()
        self.closed.emit()

    def restyle(self):
        self._back = None
        self.update()

    def set_games(self, games, keep=True):
        selected = self.shown[self.idx]['path'] if keep and self.shown and self.idx < len(self.shown) else None
        if keep and self._wanted and any(g['path'] == self._wanted for g in games):
            selected, self._wanted = self._wanted, None
        near = self.idx if keep else 0
        self.games = games
        self.cover_files = {}               # looked for when drawn: a large library may be on a slow disk
        order = [e.id for e in EMULATORS.values()]
        have = [e for e in order if any(g['emu'] == e for g in games)]
        self.tabs = [('all', tr('All games'))]
        if any(self.store.last_played(g['path']) for g in games):
            self.tabs.append(('recent', tr('Recent')))
        if any(self.store.is_favorite(g['path']) for g in games):
            self.tabs.append(('fav', tr('Favorites')))
        self.tabs += [(e, EMULATORS[e].platform) for e in have]
        if self.tab not in [t[0] for t in self.tabs]:
            self.tab = 'all'
        self._filter(selected, near)

    def _filter(self, keep=None, near=0):
        """The games of the list, on the game `keep`; when it is not there, on the one at `near`."""
        self._letter_timer.stop()
        self.anim.jump('letters', 0.0)
        tab, store = self.tab, self.store
        games = self.games
        if tab == 'recent':
            games = sorted((g for g in games if store.last_played(g['path'])),
                           key=lambda g: -store.last_played(g['path']))[:60]
        elif tab == 'fav':
            games = [g for g in games if store.is_favorite(g['path'])]
        elif tab != 'all':
            games = [g for g in games if g['emu'] == tab]
        if tab not in ('recent',):
            games = sorted(games, key=lambda g: g['title'].casefold())
        self.shown = games
        near = max(0, min(near, len(games) - 1))
        self.idx = next((i for i, g in enumerate(games) if g['path'] == keep), near) if keep else 0
        self.update()

    def cover_ready(self, path, file):
        self.art.forget(file)               # a new picture may have the name of the old one
        self.cover_files[path] = file
        self._pix = {k: v for k, v in self._pix.items() if k[0] != path}
        self.update()

    def current(self):
        return self.shown[self.idx] if self.shown and self.idx < len(self.shown) else None

    # ------------------------------------------------------------------ geometry
    def _metrics(self):
        s = self.s
        gap, margin = s(30), s(96)
        room = self.width() - 2 * margin
        cover_w, cover_h = 210, 290
        if self.tab in EMULATORS:   # covers shaped like the boxes, and the right side left to the photo
            cover_w, cover_h = EMULATORS[self.tab].cover_size
            room = min(room, s(GRID_WIDTH))
        w, h = s(cover_w), s(cover_h)
        cols = max(1, int((room + gap) // (w + gap)))
        return w, h, gap, margin, cols, h + s(92)

    def _photo_area(self):
        """Right of the covers, between the tabs and the hints."""
        s = self.s
        w, _, gap, margin, cols, _ = self._metrics()
        left = margin + cols * (w + gap) + s(20)
        return QRectF(left, s(240), max(0, self.width() - s(40) - left), max(0, self.height() - s(240) - s(110)))

    # ------------------------------------------------------------------ keys
    def keyPressEvent(self, ev):
        if not getattr(self.window(), 'inputs_enabled', True):
            return                      # a game is opening: closing it must land where it was
        for over in (self.picker, self.prompt):
            if over.isVisible():
                over.keyPressEvent(ev)
                return
        self._wanted = None
        key = ev.key()
        n, cols = len(self.shown), self._metrics()[4]
        tab_ids = [t[0] for t in self.tabs]
        if key in (Qt.Key.Key_Tab, Qt.Key.Key_PageDown, Qt.Key.Key_Backtab, Qt.Key.Key_PageUp):
            back = key in (Qt.Key.Key_Backtab, Qt.Key.Key_PageUp)
            self.tab = tab_ids[(tab_ids.index(self.tab) + (-1 if back else 1)) % len(tab_ids)]
            self._filter()
        elif key in (PREV_LETTER, NEXT_LETTER):
            self._jump(1 if key == NEXT_LETTER else -1)
        elif key in BACK_KEYS:                          # from anywhere, back to the launcher
            if not ev.isAutoRepeat():                   # held since it closed a question or the panel
                self.close()
        elif self.zone == 'tabs' and key in (Qt.Key.Key_Left, Qt.Key.Key_Right, Qt.Key.Key_Up,
                                             Qt.Key.Key_Down, *OK_KEYS):
            i = tab_ids.index(self.tab)
            if key == Qt.Key.Key_Left and i > 0:
                self.tab = tab_ids[i - 1]
                self._filter()
            elif key == Qt.Key.Key_Right and i < len(tab_ids) - 1:
                self.tab = tab_ids[i + 1]
                self._filter()
            elif key == Qt.Key.Key_Down and self.shown:
                self.zone = 'grid'
            elif key in OK_KEYS and not ev.isAutoRepeat() and self.shown:
                self.zone = 'grid'
        elif key in (Qt.Key.Key_Left, Qt.Key.Key_Right, Qt.Key.Key_Up, Qt.Key.Key_Down):
            step = {Qt.Key.Key_Left: -1, Qt.Key.Key_Right: 1, Qt.Key.Key_Up: -cols, Qt.Key.Key_Down: cols}[key]
            if 0 <= self.idx + step < n and not (step == -1 and self.idx % cols == 0) \
                    and not (step == 1 and (self.idx + 1) % cols == 0):
                self.idx += step
            elif key == Qt.Key.Key_Up:
                self.zone = 'tabs'
            elif key == Qt.Key.Key_Down and n and self.idx // cols < (n - 1) // cols:
                self.idx = n - 1
        elif key in OK_KEYS and not ev.isAutoRepeat():
            game = self.current()
            if game:
                self.play.emit(game)
            else:
                self.find.emit()
        elif key in (Qt.Key.Key_Menu, Qt.Key.Key_E) and not ev.isAutoRepeat():
            game = self.current()
            if game:
                self.options.emit(game)
            else:
                self.settings.emit()
        elif key == Qt.Key.Key_F and not ev.isAutoRepeat() and self.current():
            self.store.toggle_favorite(self.current()['path'])
            self.set_games(self.games)
        elif key == Qt.Key.Key_S and not ev.isAutoRepeat():
            self.settings.emit()
        self.update()

    def _jump(self, step):
        if not self.shown or self.tab == 'recent':      # that list is by date
            return
        titles = [g['title'] for g in self.shown]
        before = game_library.initial(titles[self.idx])
        self.idx = game_library.letter_jump(titles, self.idx, step)
        self.zone = 'grid'
        self._letters = list(dict.fromkeys(game_library.initial(t) for t in titles))
        if self.anim.get('letters') < 0.05:             # coming in: roll from where we were
            self.anim.jump('letter', self._letters.index(before))
        self.anim.set('letter', self._letters.index(game_library.initial(titles[self.idx])), speed=14)
        self.anim.set('letters', 1.0, speed=16)
        self._letter_timer.start()

    def _hide_letter(self):
        self.anim.set('letters', 0.0, speed=7)

    # ------------------------------------------------------------------ painting
    def _cover(self, game, w, h, radius):
        if game['path'] not in self.cover_files:
            self.cover_files[game['path']] = self.covers.local(game)
        file = self.cover_files[game['path']]
        key = (game['path'], file, w, h)
        pm = self._pix.get(key)
        if pm is None:
            src = self.art._load(file) if file else None
            if src is not None and not src.isNull():
                pm = ArtCache._rounded_cover(src, w, h, radius, fit=True)
            else:
                pm = self._placeholder(game, w, h, radius)
            if len(self._pix) > 400:
                self._pix.clear()
            self._pix[key] = pm
        return pm

    def _title_font(self, title, w, h):
        """The largest font, up to the usual one, with which a title fits whole, and how to draw it."""
        flags = Qt.AlignmentFlag.AlignCenter | Qt.TextFlag.TextWordWrap
        for size in range(30, 15, -2):
            f = font(self.s(size), QFont.Weight.Bold)
            metrics = QFontMetrics(f)
            if all(metrics.horizontalAdvance(word) <= w for word in title.split()) and \
                    metrics.boundingRect(QRect(0, 0, int(w), 9999), flags, title).height() <= h:
                return f, flags
        return f, Qt.AlignmentFlag.AlignCenter | Qt.TextFlag.TextWrapAnywhere     # a file name without spaces

    def _placeholder(self, game, w, h, radius):
        """A card with the name, for a game that has no cover yet."""
        s = self.s
        pm = QPixmap(w, h)
        pm.fill(Qt.GlobalColor.transparent)
        p = QPainter(pm)
        p.setRenderHints(QPainter.RenderHint.Antialiasing | QPainter.RenderHint.TextAntialiasing)
        base = ArtCache.color_for(game['emu'] + game['platform'])
        hh, ss, _, _ = base.getHslF()
        grad = QLinearGradient(0, 0, w, h)
        grad.setColorAt(0, QColor.fromHslF(hh, min(1.0, ss * 0.85), 0.30))
        grad.setColorAt(1, QColor.fromHslF(hh, min(1.0, ss * 0.85), 0.15))
        path = QPainterPath()
        path.addRoundedRect(QRectF(0, 0, w, h), radius, radius)
        p.fillPath(path, grad)
        p.setPen(QColor('white'))
        f, flags = self._title_font(game['title'], w - s(28), h - s(80))
        p.setFont(f)
        p.drawText(QRectF(s(14), s(20), w - s(28), h - s(80)), flags, game['title'])
        p.setPen(QColor(255, 255, 255, 150))
        p.setFont(font(s(19)))
        p.drawText(QRectF(0, h - s(54), w, s(34)), Qt.AlignmentFlag.AlignCenter, game['platform'])
        p.end()
        return pm

    def paintEvent(self, ev):
        s = self.s
        p = QPainter(self)
        p.setRenderHints(QPainter.RenderHint.Antialiasing | QPainter.RenderHint.SmoothPixmapTransform
                         | QPainter.RenderHint.TextAntialiasing)
        p.drawPixmap(0, 0, self._background())
        w, h, gap, margin, cols, row_h = self._metrics()
        st = games_look.style()
        games_look.paint_logo(p, tr('Retroteca'), margin, s(86), s(50))
        self._paint_tabs(p, margin)
        if not self.shown:
            self._paint_empty(p)
            return
        sel_row = self.idx // cols
        first = max(0, sel_row - 1) if self.zone == 'grid' else 0
        top = s(250)
        for i in range(first * cols, min(len(self.shown), (first + 3) * cols)):
            row, col = divmod(i, cols)
            r = QRectF(margin + col * (w + gap), top + (row - first) * row_h, w, h)
            if r.top() > self.height():
                break
            game = self.shown[i]
            focused = i == self.idx and self.zone == 'grid'
            if focused:                         # a little bigger than the rest
                r.adjust(-s(7), -s(9), s(7), s(9))
                games_look.paint_focus(p, r, s(14), s)
            pm = self._cover(game, int(w), int(h), s(14))
            p.drawPixmap(r, pm, QRectF(0, 0, pm.width(), pm.height()))
            if self.store.is_favorite(game['path']):
                p.setPen(Qt.PenStyle.NoPen)
                p.setBrush(QColor(0, 0, 0, 150))
                p.drawEllipse(QRectF(r.right() - s(46), r.top() + s(10), s(36), s(36)))
                draw_icon(p, 'star', QRectF(r.right() - s(46), r.top() + s(10), s(36), s(36)), QColor('#FFC83D'), px=s(24))
            y = top + (row - first) * row_h + h
            p.setPen(st.text if focused else st.text_2)
            p.setFont(font(s(21), QFont.Weight.Bold if focused else QFont.Weight.Medium))
            x = margin + col * (w + gap)
            p.drawText(QRectF(x, y + s(18), w, s(30)), Qt.AlignmentFlag.AlignHCenter,
                       theme.elide(p, game['title'], w))
            p.setPen(st.text_2)
            p.setFont(font(s(17)))
            p.drawText(QRectF(x, y + s(48), w, s(26)), Qt.AlignmentFlag.AlignHCenter, game['platform'])
        self._paint_hint(p)
        shown = self.anim.get('letters')
        if shown > 0.01 and self._letters:
            games_look.paint_letters(p, self._letters, self.anim.get('letter'), shown,
                                     self.width() / 2, self.s(82), self.s)

    def _paint_tabs(self, p, margin):
        s, st = self.s, games_look.style()
        x = margin
        p.setFont(font(s(24), QFont.Weight.Medium))
        for tid, label in self.tabs:
            tw = p.fontMetrics().horizontalAdvance(label) + s(48)
            r = QRectF(x, s(150), tw, s(60))
            on = tid == self.tab
            focused = on and self.zone == 'tabs'
            if focused:
                games_look.paint_focus(p, r, s(30), s)
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(st.accent if on else st.chip)
            p.drawRoundedRect(r, s(30), s(30))
            p.setPen(st.on_accent if on else st.text_2)
            p.drawText(r, Qt.AlignmentFlag.AlignCenter, label)
            x += tw + s(12)
        count = games_look.games_text(len(self.shown))
        p.setPen(st.text_2)
        p.setFont(font(s(22)))
        p.drawText(QRectF(self.width() - margin - s(400), s(150), s(400), s(60)),
                   Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter, count)

    def _paint_empty(self, p):
        s, st = self.s, games_look.style()
        busy = self.library.busy
        if self.tab != 'all':
            lines = [(tr('Nothing here yet'), 34, st.text)]
        elif busy:
            lines = [(tr('Looking for games…'), 34, st.text)]
        else:
            lines = [(tr('No games yet'), 38, st.text), (tr('Put them in the roms folder'), 26, st.text_2),
                     (str(self.store.home / 'roms'), 24, st.text_2), (tr('OK: scan again'), 26, st.text_2)]
        y = self.height() / 2 - s(80)
        for text, size, color in lines:
            p.setPen(color)
            p.setFont(font(s(size), QFont.Weight.Medium))
            p.drawText(QRectF(0, y, self.width(), s(60)), Qt.AlignmentFlag.AlignCenter, text)
            y += s(64)

    def _paint_hint(self, p):
        s = self.s
        st = games_look.style()
        p.fillRect(QRectF(0, self.height() - s(84), self.width(), s(84)), st.bottom)
        letters = [] if self.tab == 'recent' else [('prev_letter', ''), ('next_letter', tr('Letter'))]
        glyphs.draw_row(p, s(96), self.height() - s(38), s(30),
                        [('confirm', tr('Play')), ('menu', tr('Options')), ('favorite', tr('Favorite')),
                         ('prev', ''), ('next', tr('Lists')), *letters, ('start', tr('Settings'))],
                        s(34), font(s(21)), st.text_2)
        game = self.current()
        if game and self.zone == 'grid':
            self._paint_facts(p, game)

    def _paint_facts(self, p, game):
        """At the bottom right: times played and time played, each with its icon."""
        s, st = self.s, games_look.style()
        plays = self.store.plays(game['path'])
        facts = [('play', playtime.times_text(plays))]
        if plays:
            facts.append(('timer', playtime.duration_text(self.store.played(game['path']))))
        p.setFont(font(s(21)))
        widths = [p.fontMetrics().horizontalAdvance(text) for _, text in facts]
        icon, gap, between = s(28), s(10), s(34)
        x = self.width() - s(96) - sum(widths) - len(facts) * (icon + gap) - (len(facts) - 1) * between
        y, h = self.height() - s(58), s(40)
        for (name, text), w in zip(facts, widths):
            draw_icon(p, name, QRectF(x, y, icon, h), st.accent, px=s(26))
            x += icon + gap
            p.setPen(st.text_2)
            p.setFont(font(s(21)))
            p.drawText(QRectF(x, y, w + s(4), h), Qt.AlignmentFlag.AlignVCenter, text)
            x += w + between

    def _background(self):
        if self._back is None or self._back.size() != self.size() or self._back_tab != self.tab:
            self._back, self._back_tab = QPixmap(self.size()), self.tab
            p = QPainter(self._back)
            p.setRenderHint(QPainter.RenderHint.Antialiasing)
            games_look.paint_background(p, self.width(), self.height())
            if self.tab in EMULATORS:
                games_look.paint_console(p, self.tab, self._photo_area())
            p.end()
        return self._back


class GameMenu(QWidget):
    """Its own window, above the paused game, which stays visible behind."""
    picked = pyqtSignal(str)            # 'resume' | 'save' | 'load' | 'quit'
    slot_changed = pyqtSignal(int)

    def __init__(self, scale):
        super().__init__(None, Qt.WindowType.FramelessWindowHint | Qt.WindowType.WindowStaysOnTopHint)
        self.s = scale
        self.title, self.idx, self.slot, self.slots, self.states, self.note = '', 0, 1, 8, True, ''
        self._info, self._seen = None, {}
        self.items = [('resume', tr('Resume'), 'play'), ('save', tr('Save state'), 'backup'),
                      ('load', tr('Load state'), 'restore'), ('slot', tr('State slot'), 'tune'),
                      ('quit', tr('Quit game'), 'close')]
        self.setWindowTitle('FreeTVLauncher')        # left alone by the app window script
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)

    def open(self, title, slot=1, slots=8, states=True, info=None):
        """states: whether this game can save and load (the options show either way).
        info(slot): (time, picture) of the state in a slot, or None when it is empty."""
        self.title, self.idx, self.slot, self.slots, self.states, self.note = title, 0, slot, slots, states, ''
        self._info, self._seen = info, {}
        self.showFullScreen()
        self.raise_()
        self.activateWindow()
        self.setFocus()

    def _state(self):
        """(time, pixmap) of the chosen slot, read once each time the menu opens."""
        if self.slot not in self._seen:
            found = self._info(self.slot) if self._info else None
            self._seen[self.slot] = found and (found[0], games_look.pixmap_of(found[1]))
        return self._seen[self.slot]

    def _paint_slot(self, p, left, top):
        s, st = self.s, games_look.style()
        found = self._state()
        height = min(s(270), self.height() - top - s(150))
        if height < s(90):
            return
        empty = tr('No picture') if found else tr('Empty slot')
        r = games_look.paint_shot(p, QRectF(left, top, s(576), height), found and found[1], empty, s)
        text = tr('Slot {0}').format(self.slot)
        if found:
            text += f'  ·  {when_text(found[0])}'
        p.setPen(st.text_2)
        p.setFont(font(s(21)))
        p.drawText(QRectF(left, r.bottom() + s(10), s(576), s(32)), Qt.AlignmentFlag.AlignCenter, text)

    def say(self, text):
        """A line at the bottom of the menu (a toast would stay behind the game)."""
        self.note = text
        self.update()

    def _step(self, d):
        self.slot = (self.slot - 1 + d) % self.slots + 1
        self.slot_changed.emit(self.slot)

    def keyPressEvent(self, ev):
        key, name = ev.key(), self.items[self.idx][0]
        if key == Qt.Key.Key_Up:
            self.idx = (self.idx - 1) % len(self.items)
        elif key == Qt.Key.Key_Down:
            self.idx = (self.idx + 1) % len(self.items)
        elif key in (Qt.Key.Key_Left, Qt.Key.Key_Right):
            if name in ('slot', 'save', 'load'):
                self._step(1 if key == Qt.Key.Key_Right else -1)
        elif key in OK_KEYS and not ev.isAutoRepeat():
            if name == 'slot':
                self._step(1)
            else:
                self.picked.emit(name)
        elif key in BACK_KEYS and not ev.isAutoRepeat():
            self.picked.emit('resume')
        self.update()

    def paintEvent(self, ev):
        s, st = self.s, games_look.style()
        p = QPainter(self)
        p.setRenderHints(QPainter.RenderHint.Antialiasing | QPainter.RenderHint.TextAntialiasing)
        p.fillRect(self.rect(), QColor(0, 0, 0, 140))
        panel = QRectF(self.width() - s(640), 0, s(680), self.height())
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(st.panel)
        p.drawRoundedRect(panel, s(28), s(28))
        p.setPen(st.text)
        p.setFont(font(s(36), QFont.Weight.Bold))
        p.drawText(QRectF(panel.left() + s(48), s(70), s(540), s(60)), Qt.AlignmentFlag.AlignVCenter,
                   theme.elide(p, self.title, s(540)))
        p.setPen(st.text_2)
        p.setFont(font(s(22)))
        p.drawText(QRectF(panel.left() + s(48), s(126), s(540), s(36)), Qt.AlignmentFlag.AlignVCenter, tr('Paused'))
        y = s(200)
        for i, (name, label, icon) in enumerate(self.items):
            r = QRectF(panel.left() + s(32), y, s(576), s(80))
            focused = i == self.idx
            dim = name in ('save', 'load') and not self.states
            p.setPen(Qt.PenStyle.NoPen)
            if focused:
                p.setBrush(st.accent)
                p.drawRoundedRect(r, s(16), s(16))
            color = st.on_accent if focused else st.text_2 if dim else st.text
            draw_icon(p, icon, QRectF(r.left() + s(20), r.top(), s(36), r.height()), color, px=s(30))
            p.setPen(color)
            p.setFont(font(s(25), QFont.Weight.Medium))
            p.drawText(r.adjusted(s(76), 0, 0, 0), Qt.AlignmentFlag.AlignVCenter, label)
            if name in ('save', 'load', 'slot'):
                text = tr('Slot {0}').format(self.slot)
                if name == 'slot':
                    text = f'\u25C0   {self.slot}   \u25B6'
                p.setFont(font(s(22)))
                p.drawText(r.adjusted(0, 0, -s(28), 0), Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignRight, text)
            y += s(92)
        self._paint_slot(p, panel.left() + s(32), y + s(20))
        if self.note:
            p.setPen(QColor('#FFC83D'))
            p.setFont(font(s(21)))
            p.drawText(QRectF(panel.left() + s(48), self.height() - s(70), s(560), s(36)), Qt.AlignmentFlag.AlignVCenter,
                       self.note)
        else:
            glyphs.draw_row(p, panel.left() + s(48), self.height() - s(52), s(30),
                            [('confirm', tr('Choose')), ('back', tr('Resume'))], s(30), font(s(21)), st.text_2)
