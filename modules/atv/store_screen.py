"""
StoreScreen: sections on top, a grid of apps below. An app opens in the side
panel, where it is installed, opened or removed.
"""
from PyQt6.QtCore import Qt, QRectF, QPointF, QTimer, pyqtSignal
from PyQt6.QtGui import QPainter, QFont, QFontMetricsF, QKeyEvent, QPen, QColor
from PyQt6.QtWidgets import QWidget

from modules import i18n, store, update_progress
from modules.i18n import tr
from modules.atv import theme, installed_apps
from modules.atv.theme import draw_icon, font
from modules.atv.panel import Page, Item
from modules.atv.search import norm
from modules.atv.system_settings import Updates, _bg
from modules.atv.settings import _check_pin, ask_pin

W = QFont.Weight
OK_KEYS = (Qt.Key.Key_Return, Qt.Key.Key_Enter, Qt.Key.Key_Select)
BACK_KEYS = (Qt.Key.Key_Escape, Qt.Key.Key_Back, Qt.Key.Key_Backspace)
COLS = 3
LIMIT = 90          # per section: more is endless scrolling with a remote
SECTION_LABELS = {'integrated': tr('Integrated'), 'popular': tr('Popular'), 'video': tr('Video'),
                  'music': tr('Music'), 'games': tr('Games'), 'installed': tr('Installed'), 'search': tr('Search')}


class StoreScreen(QWidget):
    closed = pyqtSignal()

    def __init__(self, launcher, scale, art, cache_dir):
        super().__init__(launcher)
        self.L = launcher
        self.s = scale
        self.art = art
        self.cache_dir = cache_dir
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.apps = {}
        self.ranks = {}
        self.where = {}            # app id -> how it is installed
        self.sizes = {}
        self.loading = False
        self.busy = None           # (app id, installing)
        self.job = update_progress.Job()
        self.section = 0
        self.zone = 'tabs'         # 'tabs' | 'grid'
        self.idx = 0
        self.query = ''
        self._top_row = 0
        self._hits = []
        self._tick = QTimer(self)
        self._tick.timeout.connect(self._refresh)
        self.hide()

    # ------------------------------------------------------------------ model
    def open(self):
        self.section, self.zone, self.idx, self.query, self._top_row = 0, 'tabs', 0, '', 0
        self.setGeometry(self.parentWidget().rect())
        self.show()
        self.raise_()
        self.setFocus()
        self.load()

    def close(self):
        self.hide()
        self.closed.emit()

    def load(self):
        if self.loading:
            return
        self.loading = True

        def on_disk():
            # what is already here first: the network may take minutes to answer, or to fail
            apps = store.load_catalog(i18n.LANGUAGE) if store.appstream_dir() else None
            return apps, store.saved_ranking(self.cache_dir)[0], self._installed()

        def fresh():
            fetched = False
            try:
                fetched = store.refresh_appstream()
            except Exception as e:
                print(f'[store] refresh: {e}')
            apps = store.load_catalog(i18n.LANGUAGE) if fetched or not self.apps else None
            return apps, store.ranking(self.cache_dir), self._installed()

        def take(res):
            def change():
                apps, ranks, where = res
                self.apps = apps or self.apps
                self.ranks = ranks or self.ranks
                self.where = self.where if where is None else where
            if res:
                self._keep_focus(change)
            self.update()

        def then(res):
            take(res)
            _bg(fresh, done)

        def done(res):
            self.loading = False
            take(res)
        _bg(on_disk, then)
        self.update()

    @staticmethod
    def _installed():
        """What is installed, or None when flatpak cannot tell."""
        try:
            return store.installed()
        except Exception as e:
            print(f'[store] installed: {e}')
            return None

    def _keep_focus(self, change):
        """Run `change`, which may reorder or empty the list, with the focus on the same app."""
        res = self.results()
        focused = res[self.idx]['id'] if self.zone == 'grid' and self.idx < len(res) else None
        change()
        ids = [a['id'] for a in self.results()]
        if focused in ids:
            self.idx = ids.index(focused)
        elif not ids:
            self.zone, self.idx = 'tabs', 0

    def sections(self):
        return list(SECTION_LABELS)

    def results(self):
        key = self.sections()[self.section]
        if key == 'integrated':
            return store.integrated(self.apps)
        if key == 'installed':
            return [a for a in store.ordered(self.apps, self.ranks) if a['id'] in self.where]
        if key == 'search':
            q = norm(self.query.strip())
            if not q:
                return []
            found = [a for a in store.ordered(self.apps, self.ranks) if q in norm(a['name'])]
            return found[:LIMIT]
        return store.ordered(self.apps, self.ranks, None if key == 'popular' else key)[:LIMIT]

    def _refresh(self):
        self.L.panel.refresh()
        self.update()

    # ------------------------------------------------------------------ app page
    def app_page(self, app):
        app_id = app['id']

        def build():
            where = self.where.get(app_id)
            waiting = self.busy or Updates.running
            items = []
            if self.busy and self.busy[0] == app_id:
                text = tr('Installing… {0}%') if self.busy[1] else tr('Removing… {0}%')
                left = self.job.minutes()
                items.append(Item('info', text.format(self.job.percent or 0),
                                  tr('About {0} min left').format(left) if left else None, icon='download'))
            elif where:
                entry = self._entry(app_id)
                if entry:
                    items.append(Item('action', tr('Open'), icon='open', on=lambda: self._open_app(app_id)))
                    if not any(installed_apps.is_same_app(a, entry) for a in self.L.apps):
                        items.append(Item('action', tr('Add to Home'), icon='add', on=lambda: self._add(app_id)))
                if where == 'system':
                    items.append(Item('info', tr('Installed for all users'), icon='lock'))
                else:
                    items.append(Item('action', tr('Uninstall'), icon='delete', danger=True,
                                      enabled=not waiting, on=lambda: self._ask_uninstall(app)))
            else:
                items.append(Item('action', tr('Install'), self.sizes.get(app_id) or None, icon='download',
                                  enabled=not waiting, on=lambda: self._guard(lambda: self._start(app, True))))
            if app['developer']:
                items.append(Item('info', tr('Developer'), app['developer'], icon='account'))
            source = 'Flathub' if app['source'] == store.REMOTE else 'GitHub'
            items.append(Item('info', tr('Source'), source, icon='cloud_download'))
            return items
        return Page(app['name'], build=build, desc=app['summary'] or None, breadcrumb=tr('Store'))

    def show_app(self, app):
        app_id = app['id']
        self.L.panel.open(self.app_page(app))
        if app['source'] == store.REMOTE and app_id not in self.sizes and app_id not in self.where:
            self.sizes[app_id] = ''

            def done(size):
                if size:
                    self.sizes[app_id] = size
                else:
                    del self.sizes[app_id]      # asked again the next time
                self._refresh()
            _bg(lambda: store.download_size(app_id), done)

    def _guard(self, action):
        """Installing and removing need the PIN when parental control is on."""
        if not self.L.parental_control.is_enabled:
            action()
            return

        def ok(pin):
            err = _check_pin(self.L, pin)
            if err:
                return err
            self.L.panel.pop()
            action()
            self.L.panel.refresh()
            return None
        self.L.panel.push(ask_pin(self.L, ok))

    def _ask_uninstall(self, app):
        self.L.panel.confirm(tr('Uninstall {0}?').format(app['name']), None, tr('Uninstall'),
                             lambda: self._guard(lambda: self._start(app, False)), danger=True, icon='delete')

    def _start(self, app, installing):
        if self.busy or Updates.running:
            return
        app_id, name = app['id'], app['name']
        where = self.where.get(app_id)
        entry = None if installing else self._entry(app_id)
        if entry:
            for a in [a for a in self.L.running.values() if installed_apps.is_same_app(a, entry)]:
                self.L.close_app(a, silent=True)
        self.busy = (app_id, installing)
        self.job.reset()
        self._tick.start(1000)

        def work():
            if installing:
                ok = store.install(app, self.job.set)
            else:
                ok = store.uninstall(app_id, where, self.job.set)
            return ok, self._installed()

        def done(res):
            self.busy = None
            self._tick.stop()
            ok = bool(res) and res[0]
            where = res[1] if res else None
            if where is None:
                where = dict(self.where)
                if ok and installing:
                    where[app_id] = 'release' if app['source'] == 'release' else 'user'
                elif ok:
                    where.pop(app_id, None)
            self._keep_focus(lambda: setattr(self, 'where', where))
            if not ok:
                text = tr('Could not install {0}') if installing else tr('Could not uninstall {0}')
            elif installing:
                text = tr('{0} installed')
                self._add(app_id, quiet=True)
            else:
                text = tr('{0} uninstalled')
                if entry and app_id not in self.where:
                    for a in [a for a in self.L.apps if installed_apps.is_same_app(a, entry)]:
                        self.L.apps.remove(a)
                    self.L.save_config()
                    self.L.home.rebuild()
            if ok:
                self.L.emulators_changed()
            self.L.toast(text.format(name), 'check_circle' if ok else 'info', 5000)
            self._refresh()
        _bg(work, done)
        self.L.panel.refresh()

    # ------------------------------------------------------------------ installed entry
    @staticmethod
    def _entry(app_id):
        return installed_apps.find_installed(f'{app_id}.desktop')

    def _add(self, app_id, quiet=False):
        entry = self._entry(app_id)
        if entry and not any(installed_apps.is_same_app(a, entry) for a in self.L.apps):
            self.L.add_app(entry)
            if not quiet:
                self.L.toast(tr('{0} added to Home').format(entry['name']), 'add')

    def _open_app(self, app_id):
        entry = self._entry(app_id)
        if not entry:
            return
        entry = next((a for a in self.L.apps if installed_apps.is_same_app(a, entry)), entry)
        self.L.panel.close(silent=True)
        self.close()
        self.L.launch_entry(entry)

    # ------------------------------------------------------------------ paint
    def paintEvent(self, ev):
        s = self.s
        p = QPainter(self)
        p.setRenderHints(QPainter.RenderHint.Antialiasing | QPainter.RenderHint.TextAntialiasing
                         | QPainter.RenderHint.SmoothPixmapTransform)
        self._hits = []
        p.fillRect(self.rect(), theme.BG)
        p.setPen(theme.TEXT)
        p.setFont(font(s(40), W.Medium))
        p.drawText(QRectF(s(96), s(48), s(600), s(56)),
                   Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, tr('Store'))
        # sections
        x = s(96)
        label_font = font(s(23), W.Medium)
        metrics = QFontMetricsF(label_font)
        for i, key in enumerate(self.sections()):
            text = SECTION_LABELS[key]
            if key == 'search' and self.query:
                text = metrics.elidedText(f'{text}: {self.query}', Qt.TextElideMode.ElideRight,
                                          self.width() - s(96) - x - s(52))
            r = QRectF(x, s(132), metrics.horizontalAdvance(text) + s(52), s(52))
            focused = self.zone == 'tabs' and i == self.section
            p.setPen(Qt.PenStyle.NoPen)
            if focused:
                p.setBrush(theme.FOCUS_BG)
            else:
                p.setBrush(QColor(255, 255, 255, 38 if i == self.section else 12))
            p.drawRoundedRect(r, r.height() / 2, r.height() / 2)
            p.setPen(theme.FOCUS_TEXT if focused else theme.TEXT)
            p.setFont(label_font)
            p.drawText(r, Qt.AlignmentFlag.AlignCenter, text)
            self._hits.append((r, ('tab', i)))
            x = r.right() + s(12)
        self._paint_grid(p)
        p.end()

    def _paint_grid(self, p):
        s = self.s
        res = self.results()
        top, h, gap = s(224), s(128), s(20)
        w = (self.width() - s(192) - gap * (COLS - 1)) / COLS
        if not res:
            if self.loading:
                text = tr('Loading…')
            elif self.sections()[self.section] == 'search' and not self.query:
                text = tr('Press OK to search')
            elif not any(a['source'] == store.REMOTE for a in self.apps.values()):
                text = tr('Could not download the catalog')
            else:
                text = tr('No items')
            p.setPen(theme.TEXT_2)
            p.setFont(font(s(26)))
            p.drawText(QRectF(s(96), top, self.width() - s(192), s(60)),
                       Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, text)
            return
        self.idx = min(self.idx, len(res) - 1)
        rows = max(1, int((self.height() - top - s(40) + gap) // (h + gap)))
        row = self.idx // COLS
        self._top_row = min(max(self._top_row, row - rows + 1), row)
        first = self._top_row * COLS
        for i in range(first, min(len(res), first + rows * COLS)):
            app = res[i]
            r, c = divmod(i - first, COLS)
            rect = QRectF(s(96) + c * (w + gap), top + r * (h + gap), w, h)
            focused = self.zone == 'grid' and i == self.idx
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(theme.FOCUS_BG if focused else theme.SURFACE)
            p.drawRoundedRect(rect, s(18), s(18))
            fg = theme.FOCUS_TEXT if focused else theme.TEXT
            icon = QRectF(rect.left() + s(20), rect.top() + s(20), s(88), s(88))
            path = store.icon_path(app['id'])
            if path:
                pm = self.art.image(path, icon.width(), icon.height(), s(12))
                p.drawPixmap(icon, pm, QRectF(0, 0, pm.width(), pm.height()))
            else:
                draw_icon(p, 'apps', icon, fg, px=s(56))
            tx = icon.right() + s(20)
            tw = rect.right() - tx - s(52)
            p.setPen(fg)
            p.setFont(font(s(24), W.Medium))
            p.drawText(QRectF(tx, rect.top() + s(28), tw, s(34)),
                       Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, theme.elide(p, app['name'], tw))
            p.setPen(theme.FOCUS_TEXT if focused else theme.TEXT_2)
            p.setFont(font(s(19)))
            p.drawText(QRectF(tx, rect.top() + s(68), tw, s(30)),
                       Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
                       theme.elide(p, app['summary'], tw))
            if app['id'] in self.where:
                draw_icon(p, 'check_circle', QRectF(rect.right() - s(46), rect.top() + s(14), s(32), s(32)),
                          theme.FOCUS_TEXT if focused else theme.ACCENT, px=s(26))
            if focused:
                p.setPen(QPen(QColor('white'), s(3)))
                p.setBrush(Qt.BrushStyle.NoBrush)
                p.drawRoundedRect(rect.adjusted(-s(2), -s(2), s(2), s(2)), s(20), s(20))
            self._hits.append((rect, ('app', i)))

    # ------------------------------------------------------------------ input
    def _sound(self, name):
        try:
            getattr(self.L.sound_manager, name)()
        except Exception:
            pass

    def _search(self):
        def done(text):
            self.query = text.strip()
            self.idx = self._top_row = 0
            self.zone = 'grid' if self.results() else 'tabs'
            self.L.panel.close(silent=True)
            self.update()
        self.L.panel.open(Page(tr('Store'), items=[Item('info', '')]))
        self.L.panel.text_input(tr('Search'), self.query, done)
        # Back leaves the keyboard and the panel at once
        self.L.panel.stack = self.L.panel.stack[-1:]

    def _activate(self):
        self._sound('select')
        res = self.results()
        if self.zone == 'grid' and self.idx < len(res):
            self.show_app(res[self.idx])
        elif self.sections()[self.section] == 'search':
            self._search()
        elif res:
            self.zone, self.idx = 'grid', 0

    def keyPressEvent(self, ev: QKeyEvent):
        key = ev.key()
        self.L.note_activity()
        count = len(self.results())
        if key in BACK_KEYS:
            if not ev.isAutoRepeat():
                self._sound('back')
                if self.zone == 'grid':
                    self.zone = 'tabs'
                else:
                    self.close()
        elif key in OK_KEYS:
            if not ev.isAutoRepeat():
                self._activate()
        elif key in (Qt.Key.Key_Left, Qt.Key.Key_Right):
            d = 1 if key == Qt.Key.Key_Right else -1
            if self.zone == 'tabs':
                new = self.section + d
                if 0 <= new < len(self.sections()):
                    self.section, self.idx, self._top_row = new, 0, 0
                    self._sound('navigate')
            elif 0 <= self.idx % COLS + d < COLS and self.idx + d < count:
                self.idx += d
                self._sound('navigate')
        elif key == Qt.Key.Key_Down:
            if self.zone == 'tabs' and count:
                self.zone, self.idx = 'grid', 0
                self._sound('navigate')
            elif self.zone == 'grid' and (self.idx // COLS) < (count - 1) // COLS:
                self.idx = min(self.idx + COLS, count - 1)
                self._sound('navigate')
        elif key == Qt.Key.Key_Up and self.zone == 'grid':
            if self.idx < COLS:
                self.zone = 'tabs'
            else:
                self.idx -= COLS
            self._sound('navigate')
        self.update()

    def mousePressEvent(self, ev):
        for rect, (kind, i) in self._hits:
            if rect.contains(QPointF(ev.position())):
                if kind == 'tab':
                    self.zone, self.section, self.idx, self._top_row = 'tabs', i, 0, 0
                    if self.sections()[i] == 'search':
                        self._search()
                else:
                    self.zone, self.idx = 'grid', i
                    self._activate()
                self.update()
                return

    def wheelEvent(self, ev):
        d = ev.angleDelta().y()
        if d and self.results():
            self.zone = 'grid'
            self.idx = max(0, min(len(self.results()) - 1, self.idx + (-COLS if d > 0 else COLS)))
            self.update()
