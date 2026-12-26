"""
HomeScreen: the Google TV / Android TV home, fully custom painted.

  ┌──────────────────────────────────────────────────────────────────┐
  │ (🔍)  [Home]    Apps                                 (⚙)  18:05 │  top bar
  │  Plantamos nuevos árboles                    ░░ backdrop of the  │  fixed hero:
  │  Rosati · 1,3 K visualizaciones · 18:23      ░░ focused content  │  focused item
  │  Pulsa OK para verlo en YouTube              ░░                  │
  ├──────────────────────────────────────────────────────────────────┤
  │  Tus apps                                                        │  rows scroll
  │  [▣▣▣] [▣▣▣] [▣▣▣] [▣▣▣] [▣▣▣] [ + ]                              │  under the
  │  Recomendado para ti                                             │  hero (D-pad)
  │  [▶▶▶▶] [▶▶▶▶] [▶▶▶▶] ...                                         │
  └──────────────────────────────────────────────────────────────────┘

Rows: Reproduciendo (MPRIS, when something plays) · Continuar (optional)
· Tus apps · YouTube (your Recommendations / Subscriptions) · categories
(optional). Left of a row's first card: Move. The widget is transparent: the video wallpaper lives below.
"""
from datetime import datetime

from PyQt6.QtCore import Qt, QRectF, QPointF, QTimer, pyqtSignal
from PyQt6.QtGui import (QColor, QPainter, QLinearGradient, QFont, QKeyEvent, QPen,
                         QPixmap, QImage, QFontMetricsF)
from PyQt6.QtWidgets import QWidget

from modules import store
from modules.i18n import tr
from modules.keys import remote_action
from modules.atv import theme
from modules.atv.theme import draw_icon, font, with_alpha
from modules.atv.anim import Animator

W = QFont.Weight

DAYS = [tr('Monday'), tr('Tuesday'), tr('Wednesday'), tr('Thursday'), tr('Friday'), tr('Saturday'), tr('Sunday')]
MONTHS = [tr('January'), tr('February'), tr('March'), tr('April'), tr('May'), tr('June'), tr('July'), tr('August'),
          tr('September'), tr('October'), tr('November'), tr('December')]

OK_KEYS = (Qt.Key.Key_Return, Qt.Key.Key_Enter, Qt.Key.Key_Select, Qt.Key.Key_Space)
BACK_KEYS = (Qt.Key.Key_Escape, Qt.Key.Key_Back, Qt.Key.Key_Backspace)
MENU_KEYS = (Qt.Key.Key_Menu, Qt.Key.Key_E, Qt.Key.Key_Context1, Qt.Key.Key_Info)
VOL_KEYS = {Qt.Key.Key_Plus: 5, Qt.Key.Key_Minus: -5}
LONG_PRESS_MS = 550
ADD = 'add'
MEDIA_BTNS = ('m_prev', 'm_play', 'm_next')
ROWS_TOP = 600          # y where the rows region starts (design px)
WEATHER_SOURCE = 'Open-Meteo.com'       # its licence asks to name it wherever the data is


def spanish_date(now=None):
    now = now or datetime.now()
    return tr('{0}, {2} {1}').format(DAYS[now.weekday()], now.day, MONTHS[now.month - 1])


def sentence_date():
    """The date starting with a capital (capitalize() would lower the one of the month)."""
    text = spanish_date()
    return text[:1].upper() + text[1:]


def greeting(now=None):
    h = (now or datetime.now()).hour
    if 6 <= h < 13:
        return tr('Good morning')
    if 13 <= h < 21:
        return tr('Good afternoon')
    return tr('Good evening')


def is_video(item):
    return isinstance(item, dict) and 'id' in item and 'title' in item


def is_source(item):
    """A card of a row that another app provides (it is a video-like card too)."""
    return is_video(item) and 'src' in item


class HomeScreen(QWidget):
    request_search = pyqtSignal()
    request_quick_settings = pyqtSignal()

    def __init__(self, launcher, scale, art):
        super().__init__(launcher)
        self.L = launcher
        self.s = scale
        self.art = art
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setAutoFillBackground(False)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.a = Animator(self, speed=16.0)

        self.tab = 0                 # 0 = Inicio, 1 = Apps
        self.zone = 'content'        # 'top' | 'content'
        self.has_store = store.available()
        self.top_items = ['search', 'tab0', 'tab1'] + ['store'] * self.has_store + ['bell', 'settings']
        self.top_idx = 1
        self.rows = []
        self.row = 0
        self.cols = {}
        self.grid_idx = 0
        self.menu = None
        self.moving = None
        self.moving_row = None      # key of the row being moved
        self.ambient = False
        self.media = None            # MPRIS now-playing dict
        self._ok_down = False
        self._long_fired = False
        self._hits = []
        self._minute = None
        self._backdrop_key = None
        self._backdrop_cache = {}

        self._long_timer = QTimer(self)
        self._long_timer.setSingleShot(True)
        self._long_timer.timeout.connect(self._on_long_press)
        self._clock = QTimer(self)
        self._clock.timeout.connect(self._tick_clock)
        self._clock.start(1000)
        self.rebuild()

    # ------------------------------------------------------------------ model
    def apps(self):
        return self.L.apps

    @staticmethod
    def _row_key(r):
        # two apps may give a row the same title
        return (r['kind'], r.get('key'), r['title'] if r['kind'] != 'media' else '')

    def rebuild(self, keep_app=None):
        prev_key = self._row_key(self.rows[self.row]) if self.rows and self.row < len(self.rows) else None
        prev_item = self.focused_item() if self.rows else None
        if keep_app is not None:
            prev_item = keep_app
        elif self.rows and self.row == self._top_row_index() and not self.cols.get(self.row):
            prev_key = prev_item = None
        apps = self.apps()
        cfg = self.L.config_data
        rows = []
        if self.media:
            rows.append({'title': tr('Playing on {0}').format(self.media.get('player', '')), 'items': list(MEDIA_BTNS),
                         'kind': 'media'})
        open_apps = getattr(self.L, 'running', {})
        if open_apps:
            front = open_apps.get(getattr(self.L, 'front', None))
            ordered = sorted(reversed(list(open_apps.values())), key=lambda a: a is not front)
            every = apps + self._unlisted()
            idx = [i for a in ordered for i, other in enumerate(every) if other is a]
            rows.append({'title': tr('Open apps'), 'items': idx, 'kind': 'open'})
        if cfg.get('recent_row', False):
            rec = [i for n in getattr(self.L, 'recents', []) for i, a in enumerate(apps) if a.get('name') == n][:6]
            if rec:
                rows.append({'title': tr('Continue'), 'items': rec, 'kind': 'recent'})
        yt = getattr(self.L, 'yt', None)
        provided = {k: (s_, r_) for k, s_, r_ in self._source_rows()}
        for key in self.L.home_order():
            if key == '@apps':
                favs = self._ordered([i for i, a in enumerate(apps) if self.L.is_favorite(a)], 'fav_order')
                rows.append({'title': tr('Favorite apps'), 'items': favs + [ADD], 'kind': 'apps', 'key': key})
            elif key == '@youtube':
                if yt and cfg.get('youtube_rows', True):
                    rows += [{'title': r['title'], 'items': list(r['videos']), 'kind': 'yt', 'key': key}
                             for r in yt.rows if r.get('videos')]
            elif key in provided:
                rows.append({'title': provided[key][1]['title'], 'items': list(provided[key][1]['items']),
                             'kind': 'yt', 'key': key})
            elif cfg.get('category_rows', False) and self.L.category_visible(key):
                idx = self._ordered([i for i, a in enumerate(apps) if self.L.in_category(a, key)], 'cat_order')
                rows.append({'title': self.L.category_label(key), 'items': idx + [ADD], 'kind': 'cat', 'key': key})
        old_cols = {self._row_key(r): self.cols.get(i, 0) for i, r in enumerate(self.rows)}
        self.rows = rows
        self.cols = {i: max(-1 if 'key' in r else 0, min(old_cols.get(self._row_key(r), 0), len(r['items']) - 1))
                     for i, r in enumerate(rows)}
        self.row = next((i for i, r in enumerate(rows) if self._row_key(r) == prev_key), self._top_row_index())
        items = rows[self.row]['items']
        if prev_item is not None and not is_video(prev_item) and prev_item in items:
            self.cols[self.row] = items.index(prev_item)
        elif is_video(prev_item):
            ids = [v.get('id') if is_video(v) else None for v in items]
            if prev_item['id'] in ids:
                self.cols[self.row] = ids.index(prev_item['id'])
        if self.moving_row and rows[self.row].get('key') != self.moving_row:
            self.moving_row = None
        self.grid_idx = min(self.grid_idx, len(apps))
        self._check_targets()
        self.a.forget('card')
        self._layout()
        self._update_scroll(animate=False)
        self.update()

    def _source_rows(self):
        feed = getattr(self.L, 'sources', None)
        try:
            return list(feed.rows()) if feed else []
        except TypeError:
            return []

    def _image(self, item, kind='card'):
        """The picture file of a YouTube or source card, if it is already here."""
        if is_source(item):
            return self.L.sources.image_path(item, kind)
        yt = getattr(self.L, 'yt', None)
        return yt.thumb_path(item['id']) if yt else None

    def _check_targets(self):
        """The menu and the app being moved go by position: drop them if it is now another's."""
        items = self.rows[self.row]['items'] if self.tab == 0 else range(len(self.apps()))
        if self.menu and isinstance(self.menu['item'], int):
            i = self.menu['item']
            if i not in items or self.app(i) is not self.menu['app']:
                self.menu = None
        if self.moving is not None and (self.moving not in items or self.moving >= len(self.apps())):
            self.moving = None

    def _unlisted(self):
        """Open apps that are not in the list (a video, a system settings page)."""
        return [a for a in getattr(self.L, 'running', {}).values() if not any(a is b for b in self.apps())]

    def app(self, i):
        """The app of a card: indexes past the list are the unlisted ones."""
        apps = self.apps()
        return apps[i] if i < len(apps) else self._unlisted()[i - len(apps)]

    def _ordered(self, indexes, field):
        """Each row keeps its own order; apps never moved in it go last."""
        apps = self.apps()
        return sorted(indexes, key=lambda i: (apps[i].get(field, len(apps)), i))

    def _top_row_index(self):
        """Where Home rests: the first row of the user's order."""
        return next((i for i, r in enumerate(self.rows) if r['kind'] not in ('media', 'recent')), 0)

    def set_media(self, info):
        had = self.media is not None
        self.media = info
        if had != (info is not None):
            self.rebuild()
        else:
            if info and self.rows and self.rows[0]['kind'] == 'media':
                self.rows[0]['title'] = tr('Playing on {0}').format(info.get('player', ''))
            self.update()

    def on_handle(self):
        """The focus is on the Move button of a row."""
        return self.zone == 'content' and self.tab == 0 and self.cols.get(self.row) == -1

    def focused_item(self):
        if self.zone != 'content':
            return None
        if self.tab == 0:
            if not self.rows or self.row >= len(self.rows):
                return None
            items = self.rows[self.row]['items']
            c = self.cols.get(self.row, 0)
            return items[c] if 0 <= c < len(items) else None
        items = list(range(len(self.apps()))) + [ADD]
        return items[self.grid_idx] if self.grid_idx < len(items) else None

    def focused_app_index(self):
        it = self.focused_item()
        return it if isinstance(it, int) else None

    # ------------------------------------------------------------------ geometry
    def _card_size(self, kind):
        s = self.s
        if kind == 'grid':
            return s(264), s(149)
        if kind == 'media':
            return s(84), s(84)
        return s(264), s(149)

    def _row_height(self, r):
        s = self.s
        if r['kind'] == 'media':
            return s(54) + s(130) + s(36)
        return s(54) + r['ch'] + s(64)

    def _layout(self):
        y = self.s(ROWS_TOP)
        for r in self.rows:
            w, h = self._card_size(r['kind'])
            r['y'] = y
            r['cw'], r['ch'] = w, h
            y += self._row_height(r)

    def _grid_metrics(self):
        s = self.s
        w, h = self._card_size('grid')
        return w, h, 6, s(28), h + s(78)

    def _item_x(self, r, ci):
        s = self.s
        if r['kind'] == 'media':
            return s(96) + s(130) + s(40) + s(560) + ci * (r['cw'] + s(28))
        return s(96) + ci * (r['cw'] + s(28))

    def _update_scroll(self, animate=True):
        s = self.s
        set_ = self.a.set if animate else self.a.jump
        if self.tab == 0:
            # Google TV: the hero stays put; the focused row moves to the top of the rows region
            sy = 0.0 if (self.zone == 'top' or not self.rows) else float(self.rows[self.row]['y'] - s(ROWS_TOP))
            set_('scrollY', sy)
            for ri in range(len(self.rows)):
                set_(('sx', ri), float(self._row_scroll_target(ri)))
        else:
            w, h, cols, gap, row_h = self._grid_metrics()
            set_('gridY', float(max(0, self.grid_idx // cols - 1) * row_h))
        set_('tabmix', float(self.tab))

    def _row_scroll_target(self, ri):
        s = self.s
        r = self.rows[ri]
        if r['kind'] == 'media':
            return 0.0
        col = self.cols.get(ri, 0)
        if col < 0:
            return 0.0
        cw = r['cw']
        cur = self.a.target(('sx', ri), 0.0)
        x = self._item_x(r, col)
        right_limit = self.width() - s(96) - cw * 0.35
        if x + cw - cur > right_limit:
            cur = x + cw - right_limit
        if x - cur < s(96):
            cur = x - s(96)
        return max(0.0, cur)

    # ------------------------------------------------------------------ clock / ambient
    def _tick_clock(self):
        m = datetime.now().strftime('%H:%M')
        if m != self._minute:
            self._minute = m
            self.update()

    def set_ambient(self, on):
        if on == self.ambient:
            return
        self.ambient = on
        self.a.set('amb', 1.0 if on else 0.0, speed=3.0 if on else 9.0)
        bm = getattr(self.L, 'background_manager', None)
        if bm is not None:
            bm.on_ambient(on)
        self.update()

    # ------------------------------------------------------------------ painting
    def paintEvent(self, ev):
        p = QPainter(self)
        p.setRenderHints(QPainter.RenderHint.Antialiasing | QPainter.RenderHint.TextAntialiasing
                         | QPainter.RenderHint.SmoothPixmapTransform)
        self._hits = []
        amb = self.a.get('amb', 0.0)
        if amb < 0.999:
            base = 1.0 - amb
            tabmix = self.a.get('tabmix', float(self.tab))
            p.setOpacity(base * (1 - tabmix))
            self._paint_backdrop(p)
            p.setOpacity(base)
            self._paint_scrims(p)
            if tabmix < 0.999:
                p.setOpacity(base * (1.0 - tabmix))
                self._paint_home(p)
            if tabmix > 0.001:
                p.setOpacity(base * tabmix)
                self._paint_apps_grid(p)
            p.setOpacity(base)
            self._paint_topbar(p)
            if self.menu:
                self._paint_menu(p)
            p.setOpacity(1.0)
        if amb > 0.001:
            p.setOpacity(amb)
            self._paint_ambient(p)
            p.setOpacity(1.0)
        p.end()

    def _backdrop_pixmap(self, path):
        s = self.s
        pm = self._backdrop_cache.get(path)
        if pm is not None:
            return pm
        src = QImage(path)
        if src.isNull():
            return None
        w, h = int(self.width() * 0.68), s(620)
        img = src.scaled(w, h, Qt.AspectRatioMode.KeepAspectRatioByExpanding,
                         Qt.TransformationMode.SmoothTransformation).convertToFormat(QImage.Format.Format_ARGB32_Premultiplied)
        img = img.copy(int((img.width() - w) / 2), int((img.height() - h) / 2), w, h)
        q = QPainter(img)
        q.setCompositionMode(QPainter.CompositionMode.CompositionMode_DestinationIn)
        g = QLinearGradient(0, 0, w, 0)
        g.setColorAt(0, QColor(0, 0, 0, 0))
        g.setColorAt(0.45, QColor(0, 0, 0, 255))
        q.fillRect(0, 0, w, h, g)
        g = QLinearGradient(0, 0, 0, h)
        g.setColorAt(0.55, QColor(0, 0, 0, 255))
        g.setColorAt(1, QColor(0, 0, 0, 0))
        q.fillRect(0, 0, w, h, g)
        q.end()
        pm = QPixmap.fromImage(img)
        if len(self._backdrop_cache) > 12:
            self._backdrop_cache.clear()
        self._backdrop_cache[path] = pm
        return pm

    def _paint_backdrop(self, p):
        item = self.focused_item() if self.tab == 0 else None
        path = None
        if is_video(item):
            path = self._image(item, 'backdrop')
        if path != self._backdrop_key:
            self._backdrop_key = path
            self.a.jump('bd', 0.0)
            self.a.set('bd', 1.0, speed=8.0)
        if not path:
            return
        pm = self._backdrop_pixmap(path)
        if pm is None:
            return
        p.save()
        p.setOpacity(p.opacity() * self.a.get('bd', 1.0))
        p.drawPixmap(self.width() - pm.width(), 0, pm)
        p.restore()

    def _paint_scrims(self, p):
        W_, H_ = self.width(), self.height()
        s = self.s
        tabmix = self.a.get('tabmix', float(self.tab))
        g = QLinearGradient(0, 0, 0, s(220))
        g.setColorAt(0, QColor(0, 0, 0, 150))
        g.setColorAt(1, QColor(0, 0, 0, 0))
        p.fillRect(QRectF(0, 0, W_, s(220)), g)
        g = QLinearGradient(0, 0, W_ * 0.7, 0)
        g.setColorAt(0, QColor(0, 0, 0, 205))
        g.setColorAt(0.45, QColor(0, 0, 0, 120))
        g.setColorAt(1, QColor(0, 0, 0, 0))
        p.fillRect(QRectF(0, 0, W_ * 0.7, H_), g)
        top = s(330)
        g = QLinearGradient(0, top, 0, s(ROWS_TOP))
        g.setColorAt(0, with_alpha(theme.BG, 0.0))
        g.setColorAt(1, with_alpha(theme.BG, 0.95))
        p.fillRect(QRectF(0, top, W_, s(ROWS_TOP) - top), g)
        p.fillRect(QRectF(0, s(ROWS_TOP), W_, H_ - s(ROWS_TOP)), with_alpha(theme.BG, 0.95))
        if tabmix > 0.001:
            p.fillRect(self.rect(), with_alpha(theme.BG, 0.92 * tabmix))

    # -- top bar
    def _top_geom(self):
        s = self.s
        geo = {}
        cy = s(76)
        geo['search'] = QRectF(s(96), cy - s(28), s(56), s(56))
        x = s(96) + s(56) + s(28)
        fm = QFontMetricsF(font(s(24), W.Medium))
        for i, name in enumerate([tr('Home'), 'Apps']):
            tw = fm.horizontalAdvance(name) + s(48)
            geo[f'tab{i}'] = QRectF(x, cy - s(24), tw, s(48))
            x += tw + s(8)
        if self.has_store:
            geo['store'] = QRectF(x, cy - s(24), fm.horizontalAdvance(tr('Store')) + s(48), s(48))
        geo['clock'] = QRectF(self.width() - s(96) - s(100), cy - s(24), s(100), s(48))
        left = geo['clock'].left()
        weather = getattr(self.L, 'weather', None)
        if weather and weather.city:            # also without data yet: nothing moves when it arrives
            left -= s(120)
            geo['weather'] = QRectF(left, cy - s(24), s(120), s(48))
        geo['settings'] = QRectF(left - s(32) - s(56), cy - s(28), s(56), s(56))
        geo['bell'] = QRectF(geo['settings'].left() - s(16) - s(56), cy - s(28), s(56), s(56))
        return geo

    def _paint_topbar(self, p):
        s = self.s
        sy = self.a.get('scrollY', 0.0) if self.tab == 0 else 0.0
        fade = max(0.0, 1.0 - sy / s(160))
        if fade <= 0.01:
            return
        p.save()
        p.setOpacity(p.opacity() * fade)
        geo = self._top_geom()
        focus_top = self.zone == 'top'
        for key in ('search', 'bell', 'settings'):
            r = geo[key]
            self.a.set(('top', key), 1.0 if (focus_top and self.top_items[self.top_idx] == key) else 0.0)
            f = self.a.get(('top', key), 0.0)
            sc = 1.0 + 0.1 * f
            rr = QRectF(r.center().x() - r.width() * sc / 2, r.center().y() - r.height() * sc / 2,
                        r.width() * sc, r.height() * sc)
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(theme.lerp_color(QColor(255, 255, 255, 30), theme.FOCUS_BG, f))
            p.drawEllipse(rr)
            draw_icon(p, 'notifications' if key == 'bell' else key, rr,
                      theme.lerp_color(theme.TEXT, theme.FOCUS_TEXT, f), px=s(30) * sc)
            self._hits.append((rr, ('top', key)))
            if key == 'bell':
                self._paint_badge(p, rr, self.L.notices.unread())
                if getattr(self.L, 'sleep_deadline', None):
                    draw_icon(p, 'timer', QRectF(rr.left() - s(48), rr.top(), s(36), rr.height()), theme.ACCENT,
                              px=s(28))
        pills = [('tab0', tr('Home')), ('tab1', 'Apps')] + [('store', tr('Store'))] * self.has_store
        for key, name in pills:
            r = geo[key]
            self.a.set(('top', key), 1.0 if (focus_top and self.top_items[self.top_idx] == key) else 0.0)
            f = self.a.get(('top', key), 0.0)
            selected = (key == f'tab{self.tab}')
            p.setPen(Qt.PenStyle.NoPen)
            if f > 0.01 or selected:
                base = QColor(255, 255, 255, 38) if selected else QColor(255, 255, 255, 0)
                p.setBrush(theme.lerp_color(base, theme.FOCUS_BG, f))
                p.drawRoundedRect(r, r.height() / 2, r.height() / 2)
            col = theme.TEXT if selected else theme.TEXT_2
            p.setPen(theme.lerp_color(col, theme.FOCUS_TEXT, f))
            p.setFont(font(s(24), W.Medium))
            p.drawText(r, Qt.AlignmentFlag.AlignCenter, name)
            self._hits.append((r, ('top', key)))
        now = self.L.weather.now() if 'weather' in geo else None
        if now:
            r = geo['weather']
            self._paint_weather(p, now, r.right(), r, s(30), s(30), s(8), theme.TEXT)
            f = font(s(14))
            r = QRectF(r.left(), r.bottom() - s(6), r.width(), s(20))
            width = QFontMetricsF(f).horizontalAdvance(WEATHER_SOURCE)
            p.setPen(Qt.PenStyle.NoPen)         # so small, it needs its own dark over a light photo
            p.setBrush(QColor(0, 0, 0, 170))
            p.drawRoundedRect(QRectF(r.right() - width - s(8), r.top(), width + s(16), r.height()), s(10), s(10))
            p.setPen(theme.TEXT_2)
            p.setFont(f)
            p.drawText(r, Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignRight, WEATHER_SOURCE)
        if self.L.config_data.get('show_clock', True):
            p.setPen(theme.TEXT)
            p.setFont(font(s(30)))
            p.drawText(geo['clock'], Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignRight,
                       datetime.now().strftime('%H:%M'))
        p.restore()

    @staticmethod
    def _paint_weather(p, now, right, row, icon_px, text_px, gap, color):
        """Icon and temperature centred on the height of `row`, ending at `right`."""
        f = font(text_px)
        x = right - QFontMetricsF(f).horizontalAdvance(now['temp'])
        p.setPen(color)
        p.setFont(f)
        p.drawText(QRectF(x, row.top(), right - x + 1, row.height()),
                   Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft, now['temp'])
        if now['icon']:
            draw_icon(p, now['icon'], QRectF(x - gap - icon_px, row.top(), icon_px, row.height()), color, px=icon_px)

    def _paint_badge(self, p, button, count):
        """How many notifications have not been seen, on the corner of the bell."""
        if not count:
            return
        s = self.s
        r = QRectF(button.right() - s(22), button.top() - s(4), s(26), s(26))
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(theme.DANGER)
        p.drawEllipse(r)
        p.setPen(QColor('white') if theme.DANGER.lightness() < 170 else QColor('#202124'))
        p.setFont(font(s(16), W.Bold))
        p.drawText(r, Qt.AlignmentFlag.AlignCenter, str(count) if count < 10 else '9+')

    # -- home tab
    def _paint_home(self, p):
        s = self.s
        self._paint_hero(p)
        sy = self.a.get('scrollY', 0.0)
        H_ = self.height()
        region_top = s(ROWS_TOP) - s(20)
        focused_row = self.row if self.zone == 'content' else -1
        for ri, r in enumerate(self.rows):
            ty = r['y'] - sy
            rh = self._row_height(r)
            if ty > H_ or ty + rh < region_top - rh:
                continue
            if ty < region_top - s(10):
                fade = max(0.0, 1.0 - (region_top - ty) / s(140))
                if fade <= 0.02:
                    continue
                p.save()
                p.setOpacity(p.opacity() * fade)
                self._paint_row(p, ri, r, ty, False)
                p.restore()
                continue
            self._paint_row(p, ri, r, ty, ri == focused_row)

    @staticmethod
    def _shadow_text(p, rect, flags, text, color, offset):
        p.setPen(QColor(0, 0, 0, 150))
        p.drawText(rect.translated(0, offset), flags, text)
        p.setPen(color)
        p.drawText(rect, flags, text)

    def _hero_content(self):
        item = self.focused_item() if self.tab == 0 else None
        if self.on_handle():
            return self.rows[self.row]['title'], '', '', None
        if self.zone == 'top' or item is None:
            return (greeting(), sentence_date(),
                    self._backdrop_caption(), None)
        if item == ADD:
            return tr('Add app'), '', '', None
        if item in MEDIA_BTNS:
            m = self.media or {}
            state = tr('Playing') if m.get('status') == 'Playing' else tr('Paused')
            return (m.get('title') or tr('Playing'), ' · '.join(x for x in (m.get('artist'), m.get('player')) if x),
                    state, None)
        if is_source(item):
            title = item['title'] + (f"  ·  {item['subtitle']}" if item.get('subtitle') else '')
            meta = ' · '.join(x for x in (item.get('meta'), item.get('duration')) if x)
            over = item.get('overview', '')
            return title, meta, over if len(over) <= 170 else over[:169].rstrip() + '…', 'video'
        if is_video(item):
            meta = ' · '.join(x for x in (item.get('channel'), item.get('meta'), item.get('duration')) if x)
            return item.get('title', ''), meta, '', 'video'
        app = self.app(item)
        running = self.L.is_running(app)
        meta = tr('{0}  ·  App').format(self.L.category_label(app.get('category', 'Other')))
        if running:
            meta += tr('  ·  Running')
        return app.get('name', ''), meta, '', None

    def _paint_hero(self, p):
        s = self.s
        title, meta, desc, kind = self._hero_content()
        x = s(96)
        wmax = self.width() * (0.48 if kind == 'video' else 0.6)
        y = s(176)
        L_ = Qt.AlignmentFlag.AlignLeft
        if kind == 'video':
            p.setFont(font(s(46), W.Bold))
            br = p.boundingRect(QRectF(x, y, wmax, s(400)), L_ | Qt.TextFlag.TextWordWrap, title)
            h = min(br.height(), s(170))
            p.save()
            p.setClipRect(QRectF(x - s(4), y, wmax + s(8), h + s(6)))
            self._shadow_text(p, QRectF(x, y, wmax, s(400)), L_ | Qt.AlignmentFlag.AlignTop | Qt.TextFlag.TextWordWrap,
                              title, theme.TEXT, s(3))
            p.restore()
            y += h + s(22)
        else:
            p.setFont(font(s(64), W.Bold))
            self._shadow_text(p, QRectF(x, y + s(24), wmax, s(84)), L_ | Qt.AlignmentFlag.AlignVCenter,
                              theme.elide(p, title, wmax), theme.TEXT, s(3))
            y += s(24) + s(96)
        p.setFont(font(s(24), W.Medium))
        self._shadow_text(p, QRectF(x, y, wmax, s(34)), L_ | Qt.AlignmentFlag.AlignVCenter,
                          theme.elide(p, meta, wmax), QColor('#D2D5DA'), s(2))
        y += s(46)
        p.setFont(font(s(22)))
        self._shadow_text(p, QRectF(x, y, wmax, s(70)), L_ | Qt.AlignmentFlag.AlignTop | Qt.TextFlag.TextWordWrap,
                          desc, theme.TEXT, s(2))

    def _backdrop_caption(self):
        bm = getattr(self.L, 'background_manager', None)
        cap = bm.caption() if bm is not None else None
        if cap is not None:
            return cap
        vm = getattr(self.L, 'video_wallpaper_manager', None)
        entry = getattr(vm, 'current_entry', None) if vm and vm.enabled else None
        if isinstance(entry, dict):
            t = entry.get('title') or entry.get('location') or ''
            loc = entry.get('location') or ''
            if t and loc and loc.lower() not in t.lower():
                return f"{t} · {loc}"
            return t
        return ''

    def _paint_row(self, p, ri, r, ty, focused_row):
        s = self.s
        p.setPen(theme.TEXT if focused_row else theme.TEXT_2)
        p.setFont(font(s(26), W.Medium))
        p.drawText(QRectF(s(96), ty, self.width(), s(40)),
                   Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, r['title'])
        cy = ty + s(54)
        if r['kind'] == 'media':
            self._paint_media_row(p, ri, r, cy, focused_row)
            return
        cw, ch = r['cw'], r['ch']
        sx = self.a.get(('sx', ri), 0.0)
        fcol = self.cols.get(ri, 0) if focused_row else -1
        focused_draw = None
        self.a.set(('handle', ri), 1.0 if focused_row and self.cols.get(ri) == -1 else 0.0)
        shift = self.a.get(('handle', ri), 0.0)
        if shift > 0.01:
            self._paint_handle(p, ri, r, cy, shift)
        for ci, item in enumerate(r['items']):
            x = self._item_x(r, ci) - sx + shift * s(112)
            if x > self.width() + cw or x + cw < -cw:
                continue
            key = ('card', ri, ci)
            is_f = (ci == fcol)
            self.a.set(key, 1.0 if is_f else 0.0)
            f = self.a.get(key, 0.0)
            rect = QRectF(x, cy, cw, ch)
            self._hits.append((rect, ('card', ri, ci)))
            if is_f:
                focused_draw = (item, rect, f, r['kind'] in ('apps', 'cat'))
            else:
                self._paint_card(p, item, rect, f, label=False)
        if focused_draw:
            item, rect, f, movable = focused_draw
            self._paint_card(p, item, rect, f, label=not is_video(item),
                             moving=(self.moving is not None and movable and item == self.moving))

    def _paint_handle(self, p, ri, r, cy, f):
        s = self.s
        c = s(72)
        circ = QRectF(s(96), cy + (r['ch'] - c) / 2, c, c)
        moving = self.moving_row is not None
        p.save()
        p.setOpacity(p.opacity() * f)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(theme.FOCUS_BG)
        p.drawEllipse(circ)
        draw_icon(p, 'move', circ, theme.FOCUS_TEXT, px=s(36))
        if moving:
            for icon, y in (('arrow_up', circ.top() - s(40)), ('arrow_down', circ.bottom() + s(4))):
                draw_icon(p, icon, QRectF(circ.left(), y, c, s(36)), theme.TEXT, px=s(30))
        p.setPen(theme.TEXT)
        p.setFont(font(s(22), W.Medium))
        text = tr('Move: ▲ ▼  ·  OK when done') if moving else tr('Move')
        p.drawText(QRectF(circ.left(), cy + r['ch'] + s(16), s(600), s(32)),
                   Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignTop, text)
        p.restore()
        self._hits.append((circ, ('card', ri, -1)))

    def _paint_media_row(self, p, ri, r, cy, focused_row):
        s = self.s
        m = self.media or {}
        art_r = QRectF(s(96), cy, s(130), s(130))
        apath = self.L.media_art_path(m)
        p.setPen(Qt.PenStyle.NoPen)
        if apath:
            pm = self.art.image(apath, art_r.width(), art_r.height(), s(12))
            p.drawPixmap(art_r, pm, QRectF(0, 0, pm.width(), pm.height()))
        else:
            p.setBrush(theme.SURFACE_2)
            p.drawRoundedRect(art_r, s(12), s(12))
            draw_icon(p, 'music', art_r, theme.TEXT_2, px=s(56))
        tx = art_r.right() + s(28)
        p.setPen(theme.TEXT)
        p.setFont(font(s(26), W.Medium))
        p.drawText(QRectF(tx, cy + s(18), s(560), s(36)), Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
                   theme.elide(p, m.get('title', ''), s(560)))
        p.setPen(theme.TEXT_2)
        p.setFont(font(s(21)))
        p.drawText(QRectF(tx, cy + s(60), s(560), s(30)), Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
                   theme.elide(p, m.get('artist', ''), s(560)))
        fcol = self.cols.get(ri, 0) if focused_row else -1
        for ci, b in enumerate(r['items']):
            x = self._item_x(r, ci)
            rect = QRectF(x, cy + s(23), r['cw'], r['ch'])
            key = ('card', ri, ci)
            self.a.set(key, 1.0 if ci == fcol else 0.0)
            f = self.a.get(key, 0.0)
            sc = 1 + 0.12 * f
            rr = QRectF(rect.center().x() - rect.width() * sc / 2, rect.center().y() - rect.height() * sc / 2,
                        rect.width() * sc, rect.height() * sc)
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(theme.lerp_color(QColor(255, 255, 255, 36), theme.FOCUS_BG, f))
            p.drawEllipse(rr)
            icon = {'m_prev': 'skip_prev', 'm_next': 'skip_next',
                    'm_play': 'pause' if m.get('status') == 'Playing' else 'play'}[b]
            draw_icon(p, icon, rr, theme.lerp_color(theme.TEXT, theme.FOCUS_TEXT, f), px=s(44) * sc)
            self._hits.append((rect, ('card', ri, ci)))

    def _paint_card(self, p, item, rect, f, label=False, moving=False, always_label=False):
        s = self.s
        sc = 1.0 + 0.10 * f
        cw, ch = rect.width(), rect.height()
        rr = QRectF(rect.center().x() - cw * sc / 2, rect.center().y() - ch * sc / 2, cw * sc, ch * sc)
        radius = s(14) * sc
        if f > 0.02:
            p.setPen(Qt.PenStyle.NoPen)
            for i in range(6, 0, -1):
                spread = s(3) * i
                p.setBrush(QColor(0, 0, 0, int(22 * f)))
                p.drawRoundedRect(rr.adjusted(-spread, -spread + s(8), spread, spread + s(8)),
                                  radius + spread, radius + spread)
        name = ''
        running = False
        big = f > 0.01
        tw, th = (cw * 1.1, ch * 1.1) if big else (cw, ch)
        if item == ADD:
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(theme.lerp_color(QColor(255, 255, 255, 28), QColor(255, 255, 255, 60), f))
            p.drawRoundedRect(rr, radius, radius)
            c = s(64) * sc
            circ = QRectF(rr.center().x() - c / 2, rr.center().y() - c / 2, c, c)
            p.setBrush(theme.lerp_color(QColor(255, 255, 255, 40), theme.FOCUS_BG, f))
            p.drawEllipse(circ)
            draw_icon(p, 'add', circ, theme.lerp_color(theme.TEXT, theme.FOCUS_TEXT, f), px=s(40) * sc)
            name = tr('Add app')
        elif is_video(item):
            path = self._image(item)
            if path:
                pm = self.art.image(path, tw, th, s(14) * (1.1 if big else 1.0))
                if big:
                    p.drawPixmap(rr, pm, QRectF(0, 0, pm.width(), pm.height()))
                else:
                    p.drawPixmap(int(rr.x()), int(rr.y()), pm)
            else:
                p.setPen(Qt.PenStyle.NoPen)
                p.setBrush(theme.SURFACE_2)
                p.drawRoundedRect(rr, radius, radius)
                draw_icon(p, 'play', rr, theme.TEXT_3, px=s(56))
            if is_source(item):
                self._paint_source_extras(p, item, rr, f)
            dur = item.get('duration') if not is_source(item) else ''
            if dur:
                p.setFont(font(s(17), W.Medium))
                dw = p.fontMetrics().horizontalAdvance(dur) + s(16)
                dr = QRectF(rr.right() - dw - s(10), rr.bottom() - s(36), dw, s(26))
                p.setPen(Qt.PenStyle.NoPen)
                p.setBrush(QColor('#CC0000') if item.get('live') else QColor(0, 0, 0, 190))
                p.drawRoundedRect(dr, s(5), s(5))
                p.setPen(QColor('white'))
                p.drawText(dr, Qt.AlignmentFlag.AlignCenter, dur)
            name = item.get('title', '')
        else:
            app = self.app(item)
            name = app.get('name', '')
            running = self.L.is_running(app)
            pm = self.art.banner(app, tw, th, s(14) * (1.1 if big else 1.0))
            if big:
                p.drawPixmap(rr, pm, QRectF(0, 0, pm.width(), pm.height()))
            else:
                p.drawPixmap(int(rr.x()), int(rr.y()), pm)
        if f > 0.02:
            p.setPen(QPen(with_alpha(QColor('white'), f), s(4)))
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.drawRoundedRect(rr.adjusted(-s(2), -s(2), s(2), s(2)), radius + s(2), radius + s(2))
        if running:
            d = s(16) * sc
            p.setPen(QPen(QColor(0, 0, 0, 160), s(2)))
            p.setBrush(QColor('#34A853'))
            p.drawEllipse(QRectF(rr.right() - d - s(10), rr.top() + s(10), d, d))
        if moving:
            for side in (-1, 1):
                c = s(52)
                cx = rr.left() - c / 2 - s(18) if side < 0 else rr.right() + c / 2 + s(18)
                circ = QRectF(cx - c / 2, rr.center().y() - c / 2, c, c)
                p.setPen(Qt.PenStyle.NoPen)
                p.setBrush(theme.FOCUS_BG)
                p.drawEllipse(circ)
                draw_icon(p, 'chevron_left' if side < 0 else 'chevron_right', circ, theme.FOCUS_TEXT, px=s(36))
        if (label and f > 0.02) or always_label:
            col = theme.TEXT if f > 0.5 else theme.TEXT_2
            p.setPen(with_alpha(col, f if not always_label else 1.0))
            p.setFont(font(s(22), W.Medium))
            text = tr('Move: ◀ ▶  ·  OK when done') if moving else name
            p.drawText(QRectF(rr.left() - s(40), rr.bottom() + s(12), rr.width() + s(80), s(32)),
                       Qt.AlignmentFlag.AlignHCenter | Qt.AlignmentFlag.AlignTop,
                       theme.elide(p, text, rr.width() + s(80)))

    def _paint_source_extras(self, p, item, rr, f):
        """Progress bar along the bottom and a badge in the corner of a card."""
        s = self.s
        p.setPen(Qt.PenStyle.NoPen)
        if item.get('progress'):
            bar = QRectF(rr.left() + s(14), rr.bottom() - s(14), rr.width() - s(28), s(5))
            p.setBrush(QColor(255, 255, 255, 80))
            p.drawRoundedRect(bar, s(2.5), s(2.5))
            p.setBrush(QColor('white'))
            p.drawRoundedRect(QRectF(bar.left(), bar.top(), bar.width() * item['progress'], bar.height()),
                              s(2.5), s(2.5))
        badge = item.get('badge')
        if badge:
            p.setFont(font(s(17), W.Medium))
            bw = p.fontMetrics().horizontalAdvance(badge) + s(18)
            br = QRectF(rr.left() + s(10), rr.top() + s(10), min(bw, rr.width() - s(20)), s(28))
            p.setBrush(QColor(0, 0, 0, 190))
            p.drawRoundedRect(br, s(6), s(6))
            p.setPen(QColor('white'))
            p.drawText(br, Qt.AlignmentFlag.AlignCenter, theme.elide(p, badge, br.width() - s(8)))

    # -- apps tab
    def _paint_apps_grid(self, p):
        s = self.s
        w, h, cols, gap, row_h = self._grid_metrics()
        gy = self.a.get('gridY', 0.0)
        top = s(200)
        p.setPen(theme.TEXT)
        p.setFont(font(s(26), W.Medium))
        p.drawText(QRectF(s(96), top - gy, s(800), s(40)),
                   Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, tr('Apps  ·  {0}').format(len(self.apps())))
        items = list(range(len(self.apps()))) + [ADD]
        y0 = top + s(64) - gy
        focus_i = self.grid_idx if (self.zone == 'content' and self.tab == 1) else -1
        focused = None
        for i, item in enumerate(items):
            gr, gc = divmod(i, cols)
            x = s(96) + gc * (w + gap)
            y = y0 + gr * row_h
            if y > self.height() or y + h < s(150) - h:
                continue
            key = ('grid', i)
            self.a.set(key, 1.0 if i == focus_i else 0.0)
            f = self.a.get(key, 0.0)
            rect = QRectF(x, y, w, h)
            if self.tab == 1:
                self._hits.append((rect, ('grid', i)))
            if i == focus_i:
                focused = (item, rect, f)
            else:
                self._paint_card(p, item, rect, f, label=False, always_label=True)
        if focused:
            item, rect, f = focused
            self._paint_card(p, item, rect, f, label=True,
                             moving=(self.moving is not None and item == self.moving))

    # -- context menu
    def _paint_menu(self, p):
        s = self.s
        m = self.menu
        rect = m['rect']
        p.setPen(Qt.PenStyle.NoPen)
        for i in range(5, 0, -1):
            p.setBrush(QColor(0, 0, 0, 30))
            sp = s(3) * i
            p.drawRoundedRect(rect.adjusted(-sp, -sp + s(6), sp, sp + s(6)), s(16) + sp, s(16) + sp)
        p.setBrush(theme.SURFACE)
        p.drawRoundedRect(rect, s(16), s(16))
        y = rect.top() + s(10)
        for i, (key, label, icon) in enumerate(m['items']):
            r = QRectF(rect.left() + s(10), y, rect.width() - s(20), s(60))
            focused = (i == m['idx'])
            if focused:
                p.setBrush(theme.FOCUS_BG)
                p.drawRoundedRect(r, s(12), s(12))
            col = theme.FOCUS_TEXT if focused else theme.TEXT
            draw_icon(p, icon, QRectF(r.left() + s(14), r.top(), s(36), r.height()), col, px=s(28))
            p.setPen(col)
            p.setFont(font(s(22), W.Medium))
            p.drawText(r.adjusted(s(64), 0, 0, 0), Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft, label)
            p.setPen(Qt.PenStyle.NoPen)
            self._hits.append((r, ('menu', i)))
            y += s(64)

    # -- ambient mode
    def _paint_ambient(self, p):
        s = self.s
        W_, H_ = self.width(), self.height()
        g = QLinearGradient(0, H_ * 0.55, 0, H_)
        g.setColorAt(0, QColor(0, 0, 0, 0))
        g.setColorAt(1, QColor(0, 0, 0, 170))
        p.fillRect(QRectF(0, H_ * 0.55, W_, H_ * 0.45), g)
        clock, f = datetime.now().strftime('%H:%M'), font(s(110), W.Light)
        row = QRectF(W_ - s(96) - s(700), H_ - s(96) - s(190), s(700), s(130))
        p.setPen(QColor('white'))
        p.setFont(f)
        p.drawText(row, Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignBottom, clock)
        weather = getattr(self.L, 'weather', None)
        now = weather.now() if weather else None
        if now:
            self._paint_weather(p, now, row.right() - QFontMetricsF(f).horizontalAdvance(clock) - s(40), row,
                                s(56), s(56), s(14), QColor('white'))
            p.setFont(font(s(16)))
            p.setPen(with_alpha(QColor('white'), 0.85))
            p.drawText(QRectF(row.left(), H_ - s(96) - s(4), row.width(), s(24)),
                       Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter, WEATHER_SOURCE)
        p.setFont(font(s(28)))
        p.setPen(with_alpha(QColor('white'), 0.85))
        p.drawText(QRectF(W_ - s(96) - s(700), H_ - s(96) - s(48), s(700), s(44)),
                   Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter, sentence_date())
        cap = self._backdrop_caption()
        if self.media and self.media.get('status') == 'Playing':
            cap = '♪  ' + ' · '.join(x for x in (self.media.get('title'), self.media.get('artist')) if x)
        if cap:
            p.setFont(font(s(24)))
            p.drawText(QRectF(s(96), H_ - s(96) - s(44), W_ * 0.5, s(44)),
                       Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, theme.elide(p, cap, W_ * 0.5))

    # ------------------------------------------------------------------ navigation
    def go_home(self):
        self.menu = None
        if self.moving is not None:
            self._finish_move()
        if self.moving_row is not None:
            self._finish_row_move(keep=False)
        self.tab = 0
        self.zone = 'content'
        self.row = self._top_row_index()
        self.cols[self.row] = 0
        self.top_idx = 1
        self._update_scroll()
        self.update()

    def _sound(self, name):
        try:
            getattr(self.L.sound_manager, name)()
        except Exception:
            pass

    def _move_h(self, d):
        if self.zone == 'top':
            ni = self.top_idx + d
            if 0 <= ni < len(self.top_items):
                self.top_idx = ni
                self._sound('navigate')
            return
        if self.tab == 0:
            items = self.rows[self.row]['items']
            c = self.cols.get(self.row, 0) + d
            if (-1 if 'key' in self.rows[self.row] else 0) <= c < len(items):
                self.cols[self.row] = c
                self._sound('navigate')
        else:
            n = len(self.apps()) + 1
            cols = self._grid_metrics()[2]
            if 0 <= self.grid_idx % cols + d < cols and 0 <= self.grid_idx + d < n:
                self.grid_idx += d
                self._sound('navigate')

    def _move_v(self, d):
        if self.zone == 'top':
            if d > 0:
                self.zone = 'content'
                self._sound('navigate')
            return
        if self.tab == 0:
            nr = self.row + d
            if nr < 0:
                self.zone = 'top'
                self.top_idx = 1
                self._sound('navigate')
            elif nr < len(self.rows):
                cur = self.rows[self.row]
                x_cur = self._item_x(cur, self.cols.get(self.row, 0)) - self.a.target(('sx', self.row), 0.0) + cur['cw'] / 2
                nxt = self.rows[nr]
                sx = self.a.target(('sx', nr), 0.0)
                if self.cols.get(self.row) == -1:
                    self.cols[self.row] = 0
                    self.cols[nr] = -1 if 'key' in nxt else 0
                else:
                    self.cols[nr] = min(range(len(nxt['items'])),
                                        key=lambda c: abs(self._item_x(nxt, c) - sx + nxt['cw'] / 2 - x_cur))
                self.row = nr
                self._sound('navigate')
        else:
            cols = self._grid_metrics()[2]
            n = len(self.apps()) + 1
            ni = self.grid_idx + d * cols
            if ni < 0:
                self.zone = 'top'
                self.top_idx = 2
                self._sound('navigate')
            elif ni < n:
                self.grid_idx = ni
                self._sound('navigate')
            elif d > 0 and (n - 1) // cols > self.grid_idx // cols:
                self.grid_idx = n - 1
                self._sound('navigate')

    def _activate(self):
        if self.zone == 'top':
            key = self.top_items[self.top_idx]
            if key == 'search':
                self.request_search.emit()
            elif key == 'settings':
                self.request_quick_settings.emit()
            elif key == 'bell':
                self.L.open_notifications()
            elif key == 'store':
                self.L.open_store()
            elif key.startswith('tab'):
                self._select_tab(int(key[3:]), focus_content=True)
            return
        item = self.focused_item()
        self._sound('select')
        if self.on_handle():
            self.moving_row = self.rows[self.row]['key']
            self._order_before = self.L.home_order()
        elif item == ADD:
            row = self.rows[self.row] if self.tab == 0 else {}
            self.L.open_add_app(row['key'] if row.get('kind') == 'cat' else None)
        elif item in MEDIA_BTNS:
            self.L.media_command({'m_prev': 'Previous', 'm_play': 'PlayPause', 'm_next': 'Next'}[item])
        elif is_source(item):
            self.L.open_source_item(item)
        elif is_video(item):
            self.L.open_youtube_video(item)
        elif isinstance(item, int):
            self._open(item)

    def _open(self, i):
        if i < len(self.apps()):
            self.L.launch_app(i)
        else:
            self.L.resume_app(self.L.pid_of(self.app(i)))

    def _select_tab(self, t, focus_content=False):
        if t != self.tab:
            self.tab = t
            self._sound('navigate')
        if focus_content:
            self.zone = 'content'
        self._update_scroll()
        self.update()

    # ------------------------------------------------------------------ context menu
    def open_menu(self):
        item = self.focused_item()
        s = self.s
        if is_source(item):
            items = [('src_open', tr('Open'), 'play'), ('src_refresh', tr('Refresh now'), 'refresh')]
        elif is_video(item):
            items = [('watch', tr('Watch on YouTube'), 'play'), ('yt_refresh', tr('Refresh suggestions'), 'refresh'),
                     ('yt_settings', tr('YouTube settings'), 'settings')]
        elif isinstance(item, int):
            app = self.app(item)
            movable = self.tab == 1 or self.rows[self.row]['kind'] in ('apps', 'cat')
            running = self.L.is_running(app)
            items = [('open', tr('Back to the app') if running else tr('Open'), 'open')]
            if running:
                items.append(('close', tr('Close the app'), 'close'))
            if movable:
                items.append(('move', tr('Move'), 'move'))
            kind = self._context_kind()
            if kind == 'open':
                items.append(('close_all', tr('Close all'), 'close'))
            listed = item < len(self.apps())
            if listed and kind != 'apps' and not self.L.is_favorite(app):
                items.append(('fav', tr('Add to favorites'), 'add'))
            elif kind == 'grid':
                items.append(('unfav', tr('Remove from favorites'), 'close'))
            if listed:
                items.append(('info', tr('Edit'), 'edit'))
            if kind != 'open':
                items.append((*self._remove_action(), 'delete'))
        else:
            return
        rect = self._focused_card_rect()
        mw, mh = s(360), s(20) + len(items) * s(64)
        x = min(max(s(48), rect.left()), self.width() - mw - s(48))
        y = rect.bottom() + s(52)
        if y + mh > self.height() - s(24):
            y = rect.top() - mh - s(24)
        self.menu = {'items': items, 'idx': 0, 'rect': QRectF(x, max(s(24), y), mw, mh), 'item': item,
                     'app': self.app(item) if isinstance(item, int) else None}
        self._sound('select')
        self.update()

    def _context_kind(self):
        """Where the focused app is: 'apps' (favorites), 'cat', 'open', 'recent' or 'grid'."""
        return 'grid' if self.tab == 1 else self.rows[self.row]['kind']

    def _remove_action(self):
        """Removing takes the app out of the list it is shown in, nowhere else."""
        return {'apps': ('unfav', tr('Remove from favorites')),
                'cat': ('uncat', tr('Remove from category'))}.get(self._context_kind(),
                                                                 ('remove', tr('Remove from Home')))

    def _remove(self, action, item):
        if action == 'remove':
            self.L.confirm_remove_app(item)
        elif action == 'uncat':
            self.L.update_app(self.apps()[item], categorized=False)
        else:
            self.L.update_app(self.apps()[item], favorite=action == 'fav')

    def _focused_card_rect(self):
        s = self.s
        if self.tab == 0:
            r = self.rows[self.row]
            c = self.cols.get(self.row, 0)
            x = self._item_x(r, c) - self.a.target(('sx', self.row), 0.0)
            y = r['y'] - self.a.target('scrollY', 0.0) + s(54)
            return QRectF(x, y, r['cw'], r['ch'])
        w, h, cols, gap, row_h = self._grid_metrics()
        gr, gc = divmod(self.grid_idx, cols)
        y = s(200) + s(64) - self.a.target('gridY', 0.0) + gr * row_h
        return QRectF(s(96) + gc * (w + gap), y, w, h)

    def _menu_key(self, key):
        m = self.menu
        if key == Qt.Key.Key_Up:
            m['idx'] = (m['idx'] - 1) % len(m['items'])
            self._sound('navigate')
        elif key == Qt.Key.Key_Down:
            m['idx'] = (m['idx'] + 1) % len(m['items'])
            self._sound('navigate')
        elif key in OK_KEYS:
            self._menu_activate(m['idx'])
        elif key in BACK_KEYS or key in MENU_KEYS or key in (Qt.Key.Key_Left, Qt.Key.Key_Right):
            self.menu = None
            self._sound('back')
        self.update()

    def _menu_activate(self, idx):
        action = self.menu['items'][idx][0]
        item = self.menu['item']
        self.menu = None
        self._sound('select')
        if action == 'open':
            self._open(item)
        elif action == 'close_all':
            self.L.close_all_apps()
        elif action == 'close':
            self.L.close_app(self.app(item))
        elif action == 'move':
            self.moving = item
        elif action == 'info':
            self.L.open_app_info(item)
        elif action in ('remove', 'fav', 'unfav', 'uncat'):
            self._remove(action, item)
        elif action == 'src_open':
            self.L.open_source_item(item)
        elif action == 'src_refresh':
            self.L.sources.refresh()
        elif action == 'watch':
            self.L.open_youtube_video(item)
        elif action == 'yt_refresh':
            self.L.refresh_youtube(manual=True)
        elif action == 'yt_settings':
            self.L.open_youtube_settings()
        self.update()

    # ------------------------------------------------------------------ move mode
    def _move_key(self, key):
        apps = self.apps()
        i = self.moving
        delta = 0
        if key == Qt.Key.Key_Left:
            delta = -1
        elif key == Qt.Key.Key_Right:
            delta = 1
        elif self.tab == 1 and key == Qt.Key.Key_Up:
            delta = -self._grid_metrics()[2]
        elif self.tab == 1 and key == Qt.Key.Key_Down:
            delta = self._grid_metrics()[2]
        elif key in OK_KEYS or key in BACK_KEYS:
            self._finish_move()
            return
        if not delta:
            return
        if self.tab == 1:
            j = i + delta
            if not 0 <= j < len(apps):
                return
            apps.insert(j, apps.pop(i))
            self.moving = self.grid_idx = j
        else:
            row = self.rows[self.row]
            shown = [x for x in row['items'] if x != ADD]
            k = shown.index(i)
            if not 0 <= k + delta < len(shown):
                return
            shown[k], shown[k + delta] = shown[k + delta], shown[k]
            field = 'fav_order' if row['kind'] == 'apps' else 'cat_order'
            for n, x in enumerate(shown):
                apps[x][field] = n
        self.a.forget('grid')
        self._sound('navigate')
        self.rebuild(keep_app=self.moving)

    def _finish_move(self):
        self.moving = None
        self._sound('select')
        self.L.save_config()
        self.rebuild()

    def _move_row(self, d):
        """Swap the row with the one shown above or below (hidden ones are skipped)."""
        shown = list(dict.fromkeys(r['key'] for r in self.rows if 'key' in r))
        i = shown.index(self.moving_row)
        if not 0 <= i + d < len(shown):
            return
        order = self.L.home_order()
        order.remove(self.moving_row)
        order.insert(order.index(shown[i + d]) + (d > 0), self.moving_row)
        self.L.config_data['home_rows'] = order
        self._sound('navigate')
        self.rebuild()

    def _finish_row_move(self, keep=True):
        self.moving_row = None
        if keep:
            self._sound('select')
            self.L.save_config()
        else:
            self._sound('back')
            self.L.config_data['home_rows'] = self._order_before
            self.rebuild()

    # ------------------------------------------------------------------ input
    def keyPressEvent(self, ev: QKeyEvent):
        key = ev.key()
        if not self.L.inputs_enabled:
            return
        if self.ambient:
            self.L.wake_from_ambient()
            return
        self.L.note_activity()
        if key in VOL_KEYS:
            self.L.change_volume(VOL_KEYS[key])
            return
        if self.menu:
            if not ev.isAutoRepeat() or key in (Qt.Key.Key_Up, Qt.Key.Key_Down):
                self._menu_key(key)
            return
        if self.moving is not None:
            # the press that chose Move, still held, must not drop the app
            if not ev.isAutoRepeat() or key not in (*OK_KEYS, *BACK_KEYS):
                self._move_key(key)
            return
        if self.moving_row is not None:
            if key in (Qt.Key.Key_Up, Qt.Key.Key_Down):
                self._move_row(-1 if key == Qt.Key.Key_Up else 1)
            elif (key in OK_KEYS or key in BACK_KEYS) and not ev.isAutoRepeat():
                self._finish_row_move(keep=key in OK_KEYS)
            self._update_scroll()
            self.update()
            return
        if key in OK_KEYS:
            if not ev.isAutoRepeat():
                self._ok_down = True
                self._long_fired = False
                it = self.focused_item()
                if self.zone == 'content' and (isinstance(it, int) or is_video(it)):
                    self._long_timer.start(LONG_PRESS_MS)
            return
        if key == Qt.Key.Key_Left:
            self._move_h(-1)
        elif key == Qt.Key.Key_Right:
            self._move_h(1)
        elif key == Qt.Key.Key_Up:
            self._move_v(-1)
        elif key == Qt.Key.Key_Down:
            self._move_v(1)
        elif key in MENU_KEYS:
            if not ev.isAutoRepeat():
                self.open_menu()
        elif key in BACK_KEYS:
            if not ev.isAutoRepeat():
                self._back()
        elif key in (Qt.Key.Key_F, Qt.Key.Key_F3, Qt.Key.Key_Slash):
            self.request_search.emit()
        elif key == Qt.Key.Key_S:
            self.request_quick_settings.emit()
        elif key == Qt.Key.Key_HomePage:
            self.go_home()
        elif key in (Qt.Key.Key_MediaPlay, Qt.Key.Key_MediaPause, Qt.Key.Key_MediaTogglePlayPause):
            self.L.media_command('PlayPause')
        elif key == Qt.Key.Key_MediaNext:
            self.L.media_command('Next')
        elif key == Qt.Key.Key_MediaPrevious:
            self.L.media_command('Previous')
        elif key == Qt.Key.Key_Delete:
            it = self.focused_item()
            if isinstance(it, int) and self._context_kind() == 'open':
                self.L.close_app(self.app(it))
            elif isinstance(it, int):
                self._remove(self._remove_action()[0], it)
        elif key == Qt.Key.Key_R:
            it = self.focused_item()
            if isinstance(it, int) and (self.tab == 1 or self.rows[self.row]['kind'] in ('apps', 'cat')):
                self.moving = it
        elif key == Qt.Key.Key_Tab:
            self._select_tab(1 - self.tab)
        elif not ev.isAutoRepeat() and self._remote_button(remote_action(ev.nativeScanCode())):
            pass
        else:
            return
        self._update_scroll()
        self.update()

    def _remote_button(self, action):
        """A TV remote's own button (the ones Qt has no key for). False if it is not one."""
        if action == 'settings':
            self.request_quick_settings.emit()
        elif action == 'options':
            self.open_menu()
        elif action == 'home':
            self.go_home()
        elif action == 'tab':
            self._select_tab(1 - self.tab)
        elif action in ('previous', 'next'):
            self.L.media_command(action.capitalize())
        else:
            return False
        return True

    def keyReleaseEvent(self, ev: QKeyEvent):
        if ev.isAutoRepeat():
            return
        if ev.key() in OK_KEYS and self._ok_down:
            self._ok_down = False
            self._long_timer.stop()
            if not self._long_fired and self.L.inputs_enabled and not self.menu and not self.ambient:
                self._activate()
                self._update_scroll()
                self.update()

    def _on_long_press(self):
        if self._ok_down and self.L.inputs_enabled:
            self._long_fired = True
            self.open_menu()

    def _back(self):
        self._sound('back')
        if self.zone == 'top':
            if self.tab != 0:
                self._select_tab(0)
            self.zone = 'content'
        elif self.tab == 1:
            self._select_tab(0)
        elif self.on_handle():
            self.cols[self.row] = 0
        else:
            self.row = self._top_row_index()
            self.cols[self.row] = 0

    def focusOutEvent(self, ev):
        self._ok_down = False
        self._long_timer.stop()
        super().focusOutEvent(ev)

    # ------------------------------------------------------------------ mouse
    def _hit(self, pos):
        for rect, act in reversed(self._hits):
            if rect.contains(QPointF(pos)):
                return act
        return None

    def mousePressEvent(self, ev):
        if not self.L.inputs_enabled:
            return
        if self.ambient:
            self.L.wake_from_ambient()
            return
        self.L.note_activity()
        act = self._hit(ev.position())
        if self.moving is not None:
            if act in (('card', self.row, self.cols.get(self.row)), ('grid', self.grid_idx)):
                self._finish_move()
            return
        if self.moving_row is not None:
            if act == ('card', self.row, -1):
                self._finish_row_move()
                self.update()
            return
        if ev.button() == Qt.MouseButton.RightButton:
            if act and act[0] in ('card', 'grid'):
                self._focus_hit(act)
                self.open_menu()
            return
        if self.menu:
            if act and act[0] == 'menu':
                self._menu_activate(act[1])
            else:
                self.menu = None
            self.update()
            return
        if not act:
            return
        if act[0] == 'top':
            self.zone = 'top'
            self.top_idx = self.top_items.index(act[1])
            self._activate()
        elif self._focus_hit(act):
            self._activate()
        self._update_scroll()
        self.update()

    def _focus_hit(self, act):
        if act[0] == 'card':
            _, ri, ci = act
            already = self.zone == 'content' and self.row == ri and self.cols.get(ri) == ci
            self.zone, self.row = 'content', ri
            self.cols[ri] = ci
            return already or self.rows[ri]['kind'] == 'media'
        if act[0] == 'grid':
            already = self.zone == 'content' and self.grid_idx == act[1]
            self.zone = 'content'
            self.grid_idx = act[1]
            return already
        return False

    def wheelEvent(self, ev):
        if not self.L.inputs_enabled or self.menu or self.moving_row or self.moving is not None:
            return
        d = ev.angleDelta().y() or ev.angleDelta().x()
        if d == 0:
            return
        self.zone = 'content'
        if self.tab == 0 and ev.angleDelta().x():
            self._move_h(1 if d < 0 else -1)
        else:
            self._move_v(1 if d < 0 else -1)
        self._update_scroll()
        self.update()

    def resizeEvent(self, ev):
        self._layout()
        self._update_scroll(animate=False)
        super().resizeEvent(ev)
