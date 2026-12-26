"""
slideshow.py

Photo wallpaper renderer: a static photo, a photo carousel, or an
"ambient mode" like Android TV / Google TV (slow Ken Burns pan & zoom,
long cross-fades, portrait photos on a blurred backdrop or paired side by
side, caption with the photo's title / album).

The widget is a child of the main window, lowered below the home screen
(same layer as the mpv video wallpaper). When OpenGL is available it is a
QOpenGLWidget: its repaints are composited by Qt without repainting the
translucent home screen on top, so the Ken Burns motion stays cheap. Without
GL it falls back to a plain QWidget (30 fps).

Images are decoded and composed in a worker thread (QImage only); the GUI
thread just converts the ready QImage to a QPixmap and paints it.
"""

import os
import re
import random
import threading
from pathlib import Path

from PyQt6.QtCore import Qt, QTimer, QRectF, QElapsedTimer, QObject, pyqtSignal
from PyQt6.QtGui import QImage, QImageReader, QPainter, QPixmap, QColor
from PyQt6.QtWidgets import QWidget, QApplication

try:
    from PyQt6.QtOpenGLWidgets import QOpenGLWidget
except Exception:          # PyQt6 without the OpenGL widgets module
    QOpenGLWidget = None

PHOTO_EXT = {'.jpg', '.jpeg', '.png', '.webp', '.bmp'}
MAX_FILES = 5000
MAX_PIXELS = 60_000_000   # Qt refuses to read more than 256 MB at once
KB_MARGIN = 1.15           # canvas oversize for Ken Burns (max zoom without upscaling)
BG_COLOR = QColor('#0E1012')

_CAMERA_NAME = re.compile(r'^(img|dsc|dscn|dscf|pxl|mvimg|photo|image|screenshot|wp|vid|p)[\s_-]*\d', re.I)


# ====================================================================== files
def scan_folders(folders, limit=MAX_FILES):
    """All photos below the given folders (recursive, hidden dirs skipped),
    in a stable order. A path to a single file is accepted too."""
    out, seen = [], set()
    for f in folders or []:
        root = Path(os.path.expanduser(str(f)))
        # os.path: a disk that went away raises in Path.is_file()
        if os.path.isfile(root):
            if root.suffix.lower() in PHOTO_EXT and str(root) not in seen:
                seen.add(str(root))
                out.append(str(root))
            continue
        if not os.path.isdir(root):
            continue
        for dirpath, dirnames, filenames in os.walk(root):
            dirnames[:] = sorted(d for d in dirnames if not d.startswith('.'))
            for fn in sorted(filenames):
                if fn.startswith('.') or os.path.splitext(fn)[1].lower() not in PHOTO_EXT:
                    continue
                p = os.path.join(dirpath, fn)
                if p not in seen:
                    seen.add(p)
                    out.append(p)
                    if len(out) >= limit:
                        return out
    return out


_CAPTIONS = {}          # path -> caption, for photos with metadata (online photos)


def set_captions(mapping):
    """Registers known captions (e.g. downloaded photos: title, author, licence)."""
    _CAPTIONS.update(mapping or {})


def caption_for(path):
    """'Title · Album' from the file name and its folder; camera-style
    names (IMG_1234, PXL_2024…) give just the album. Registered captions
    (set_captions) win."""
    known = _CAPTIONS.get(str(path))
    if known is not None:
        return known
    p = Path(path)
    stem = p.stem
    title = ''
    if (stem.lower() not in ('default', 'wallpaper', 'background')
            and not _CAMERA_NAME.match(stem) and not re.fullmatch(r'[\d_\-\s.()]+', stem)):
        title = re.sub(r'[_\-]+', ' ', stem).strip()
        title = title[:1].upper() + title[1:]
    album = p.parent.name
    if album.lower() in ('wallpapers', 'wallpaper', 'fondos'):
        album = ''
    return ' · '.join(x for x in (title, album) if x)


class Playlist:
    """Photos of a set of folders, shuffled (without repeats until every
    photo has been shown) or in order. Re-scanned at the end of each round,
    so photos copied meanwhile are picked up."""

    def __init__(self, folders, order='shuffle'):
        self.folders = list(folders or [])
        self.order = order
        self.items = []
        self.pos = 0
        self._scan()

    def _scan(self, avoid=None):
        items = scan_folders(self.folders)
        if self.order == 'shuffle':
            random.shuffle(items)
            if avoid and len(items) > 1 and items[0] == avoid:
                items[0], items[-1] = items[-1], items[0]
        self.items = items
        self.pos = 0

    def __len__(self):
        return len(self.items)

    def next(self):
        """Reads the disk: call it from a worker thread."""
        for again in (False, True):
            if again:
                self._scan(avoid=self.items[-1] if self.items else None)
            while self.pos < len(self.items):
                p = self.items[self.pos]
                self.pos += 1
                if os.path.exists(p):       # deleted, or its disk removed, since the scan
                    return p
        return None

    def peek(self):
        return self.items[self.pos] if self.pos < len(self.items) else None


# ====================================================================== composing (worker thread)
def _read(path):
    r = QImageReader(path)
    r.setAutoTransform(True)       # honour EXIF orientation
    size, k = r.size(), 1
    while size.width() * size.height() > MAX_PIXELS * k * k:
        k *= 2
    if k > 1:
        r.setScaledSize(size / k)
    img = r.read()
    if img.isNull():
        print(f"[slideshow] cannot read {path}: {r.errorString()}")
        return None
    return img


def _is_portrait_like(img, W, H):
    """Noticeably narrower than the screen: shown whole on a blurred backdrop."""
    return img.width() / max(1, img.height()) < (W / max(1, H)) * 0.8


def _scaled(img, w, h, cover):
    mode = Qt.AspectRatioMode.KeepAspectRatioByExpanding if cover else Qt.AspectRatioMode.KeepAspectRatio
    if cover:       # only what will be seen: a very long photo would not fit in memory
        k = min(img.width() / w, img.height() / h)
        cw, ch = max(1, round(w * k)), max(1, round(h * k))
        img = img.copy((img.width() - cw) // 2, (img.height() - ch) // 2, cw, ch)
    return img.scaled(max(1, int(w)), max(1, int(h)), mode, Qt.TransformationMode.SmoothTransformation)


def compose(paths, W, H, margin, pair):
    """Builds the canvas for one slide. Returns (QImage, used_second, centered)
    or None. The canvas is W*margin x H*margin (margin > 1 for Ken Burns)."""
    img1 = _read(paths[0])
    if img1 is None:
        return None
    CW, CH = int(W * margin), int(H * margin)
    canvas = QImage(CW, CH, QImage.Format.Format_RGB32)
    canvas.fill(BG_COLOR)
    p = QPainter(canvas)
    p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)

    if not _is_portrait_like(img1, W, H):
        sc = _scaled(img1, CW, CH, cover=True)
        p.drawImage(int((CW - sc.width()) / 2), int((CH - sc.height()) / 2), sc)
        p.end()
        return canvas, False, False

    imgs = [img1]
    if pair and len(paths) > 1 and paths[1]:
        img2 = _read(paths[1])
        if img2 is not None and _is_portrait_like(img2, W, H):
            imgs.append(img2)

    # Blurred, darkened backdrop: shrink a lot, then grow back smoothly.
    tiny = _scaled(img1, max(8, CW // 48), max(8, CH // 48), cover=True)
    mid = tiny.scaled(max(8, CW // 8), max(8, CH // 8), Qt.AspectRatioMode.IgnoreAspectRatio,
                      Qt.TransformationMode.SmoothTransformation)
    big = mid.scaled(CW, CH, Qt.AspectRatioMode.IgnoreAspectRatio, Qt.TransformationMode.SmoothTransformation)
    p.drawImage(0, 0, big)
    p.fillRect(0, 0, CW, CH, QColor(0, 0, 0, 130))

    # Foreground(s) must stay fully visible at the maximum Ken Burns zoom,
    # which is centred for these slides: fit in the central 1/margin area.
    vw, vh = CW / margin, CH / margin
    n = len(imgs)
    gap = vw * 0.02
    slot_w = (vw * 0.96 - gap * (n - 1)) / n
    slot_h = vh * 0.94
    widths = []
    scaled = []
    for im in imgs:
        s = _scaled(im, slot_w, slot_h, cover=False)
        scaled.append(s)
        widths.append(s.width())
    total = sum(widths) + gap * (n - 1)
    x = (CW - total) / 2
    for s in scaled:
        y = (CH - s.height()) / 2
        p.fillRect(QRectF(x + 6, y + 10, s.width(), s.height()), QColor(0, 0, 0, 90))   # soft drop shadow
        p.drawImage(int(x), int(y), s)
        x += s.width() + gap
    p.end()
    return canvas, n > 1, True


class _Bridge(QObject):
    done = pyqtSignal(int, object)


# ====================================================================== widget logic
def _ease(t):
    return t * t * (3 - 2 * t)


class _SlideshowLogic:
    """Shared by the GL and the raster widget (plain mixin, no QObject)."""

    def _setup(self, fps):
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        self.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.on_change = None          # callable: the caption changed
        self.cur = None                # {'pix', 'caption', 'kb', 't0'}
        self.prev = None
        self.pending = None
        self.playlist = None
        self.static_path = None
        self.fallback = None           # photo shown when there is nothing else to show
        self._fell_back = False
        self.gen = 0
        self.loading = False
        self.want_next = False
        self._fails = 0
        self.params = {'interval_ms': 300000, 'transition': 'crossfade', 'trans_ms': 1200,
                       'kenburns': False, 'pair': False}
        self.paused = False
        self._clock = QElapsedTimer()
        self._clock.start()
        self._pause_t0 = 0
        self._paused_total = 0
        self.trans_t0 = None
        self._anim = QTimer(self)
        self._anim.setInterval(int(1000 / fps))
        self._anim.timeout.connect(self._tick)
        self._hold = QTimer(self)
        self._hold.setSingleShot(True)
        self._hold.timeout.connect(self._on_hold_done)
        self._bridge = _Bridge()
        self._bridge.done.connect(self._on_loaded)

    # ------------------------------------------------------------------ public API
    def show_static(self, path, trans_ms=800):
        """One photo, no motion. path=None shows the plain background colour."""
        self._reset()
        self.static_path = path
        self.params.update(kenburns=False, pair=False, transition='crossfade', trans_ms=trans_ms)
        if path:
            self._request([path])
        else:
            self.prev, self.cur = None, None
            self._changed()

    def start_playlist(self, playlist, **params):
        self._reset()
        self.playlist = playlist
        self.params.update(params)
        self.want_next = True
        self._load_next()

    def configure(self, **params):
        """Live changes (interval, transition, motion…) without restarting."""
        old_interval = self.params.get('interval_ms')
        kb = (self.cur or {}).get('kb')
        if kb and params.get('interval_ms', old_interval) != old_interval:
            now = self._now()               # the motion goes on from where it is
            r = self._src_rect(self.cur, now)
            kb.update(f0=r.width() / kb['PW'], c0=(r.center().x(), r.center().y()))
            self.cur['t0'] = now
        self.params.update(params)
        if self.playlist is not None and self._hold.isActive() and self.params['interval_ms'] != old_interval:
            self._hold.start(self.params['interval_ms'])
        if not self.params.get('kenburns') and self.cur:
            self.cur['kb'] = None
        self._update_anim()
        self.update()

    def next_now(self):
        if self.playlist is not None:
            self._hold.stop()
            self._on_hold_done()

    def stop(self):
        self._reset()
        self.prev = self.cur = None

    def pause(self):
        if self.paused:
            return
        self.paused = True
        self._pause_t0 = self._clock.elapsed()
        self._hold.stop()
        self._anim.stop()

    def resume(self):
        if not self.paused:
            return
        self._paused_total += self._clock.elapsed() - self._pause_t0
        self.paused = False
        if self.playlist is not None:
            self._hold.start(self.params['interval_ms'])
            self._load_next()              # no-op if already preloaded
        self._update_anim()
        self.update()

    def current_caption(self):
        return (self.cur or {}).get('caption') or ''

    # ------------------------------------------------------------------ internals
    def _now(self):
        t = self._pause_t0 if self.paused else self._clock.elapsed()
        return t - self._paused_total

    def _reset(self):
        self.gen += 1
        self.loading = False
        self.want_next = False
        self.pending = None
        self.playlist = None
        self.static_path = None
        self._fails = 0
        self._fell_back = False
        self._hold.stop()

    def _changed(self):
        self._update_anim()
        self.update()
        if self.on_change:
            try:
                self.on_change()
            except Exception:
                pass

    def _target_size(self):
        w, h = self.width(), self.height()
        if w < 50 or h < 50:
            g = QApplication.primaryScreen().geometry()
            w, h = g.width(), g.height()
        return w, h

    def _load_next(self):
        if self.playlist is None or self.loading or self.pending is not None:
            return
        self._request()

    def _request(self, paths=None):
        """Loads `paths`, or the next photo of the playlist."""
        self.loading = True
        playlist = self.playlist
        gen = self.gen
        W, H = self._target_size()
        margin = KB_MARGIN if self.params.get('kenburns') else 1.0
        pair = bool(self.params.get('pair'))
        bridge = self._bridge

        def work():
            res = None
            try:
                photos = paths or [playlist.next(), playlist.peek() if pair else None]
                out = compose(photos, W, H, margin, pair) if photos[0] else None
                if out is not None:
                    img, used_second, centered = out
                    res = {'image': img, 'used_second': used_second, 'centered': centered,
                           'margin': margin, 'caption': caption_for(photos[0]),
                           'second': photos[1] if used_second else None}
            except Exception as e:
                print(f"[slideshow] compose error: {e}")
            bridge.done.emit(gen, res)
        threading.Thread(target=work, daemon=True, name='slideshow-loader').start()

    def _on_loaded(self, gen, res):
        if gen != self.gen:
            return
        self.loading = False
        if res is None:
            self._fails += 1
            if self.playlist is not None and self._fails < 8:
                self._load_next()
                return
            if self.playlist is not None and not self.paused:
                self._fails = 0
                self._hold.start(self.params['interval_ms'])     # the disk may come back
            if self.fallback and not self._fell_back and (self.static_path is not None or self.cur is None):
                self._fell_back = True
                self._request([self.fallback])
            return
        self._fails = 0
        if res['used_second'] and self.playlist is not None and self.playlist.peek() == res['second']:
            self.playlist.pos += 1
        pix = QPixmap.fromImage(res['image'])
        kb = self._make_kb(pix, res['centered']) if res['margin'] > 1.0 else None
        self.pending = {'pix': pix, 'caption': res['caption'], 'kb': kb, 't0': 0}
        if self.cur is None or self.want_next or self.static_path is not None:
            self._begin_transition()

    def _make_kb(self, pix, centered):
        PW, PH = pix.width(), pix.height()
        f_small = 1.0 / KB_MARGIN
        f_large = min(1.0, f_small + 0.08)
        f0, f1 = random.choice(((f_large, f_small), (f_small, f_large)))

        def center(f):
            if centered:
                return PW / 2, PH / 2
            hw, hh = PW * f / 2, PH * f / 2
            return random.uniform(hw, PW - hw), random.uniform(hh, PH - hh)
        return {'f0': f0, 'f1': f1, 'c0': center(f0), 'c1': center(f1), 'PW': PW, 'PH': PH}

    def _begin_transition(self):
        slide = self.pending
        if slide is None:
            return
        self.pending = None
        self.want_next = False
        now = self._now()
        slide['t0'] = now
        self.prev, self.cur = self.cur, slide
        if self.prev is None or self.params.get('transition') == 'none':
            self.prev = None
            self.trans_t0 = None
        else:
            self.trans_t0 = now
        if self.playlist is not None and not self.paused:
            self._hold.start(self.params['interval_ms'])
            self._load_next()               # preload the next photo
        self._changed()

    def _on_hold_done(self):
        if self.pending is not None:
            self._begin_transition()
        else:
            self.want_next = True
            self._load_next()

    def _tick(self):
        if self.trans_t0 is not None and self._now() - self.trans_t0 >= self.params.get('trans_ms', 1000):
            self.trans_t0 = None
            self.prev = None
            self._update_anim()
        self.update()

    def _update_anim(self):
        moving = self.trans_t0 is not None or bool(self.cur and self.cur.get('kb'))
        if self.isVisible() and not self.paused and moving:
            if not self._anim.isActive():
                self._anim.start()
        else:
            self._anim.stop()

    def showEvent(self, ev):
        super().showEvent(ev)
        self._update_anim()

    def hideEvent(self, ev):
        super().hideEvent(ev)
        self._anim.stop()

    # ------------------------------------------------------------------ painting
    def _src_rect(self, slide, now):
        pix = slide['pix']
        kb = slide.get('kb')
        if not kb:
            return QRectF(0, 0, pix.width(), pix.height())
        dur = self.params['interval_ms'] + 2 * self.params.get('trans_ms', 1000)
        t = max(0.0, min(1.0, (now - slide['t0']) / max(1, dur)))
        f = kb['f0'] + (kb['f1'] - kb['f0']) * t
        cx = kb['c0'][0] + (kb['c1'][0] - kb['c0'][0]) * t
        cy = kb['c0'][1] + (kb['c1'][1] - kb['c0'][1]) * t
        w, h = kb['PW'] * f, kb['PH'] * f
        x = min(max(0.0, cx - w / 2), kb['PW'] - w)
        y = min(max(0.0, cy - h / 2), kb['PH'] - h)
        return QRectF(x, y, w, h)

    def _draw(self, p, slide, now, dx=0.0, opacity=1.0):
        W, H = self.width(), self.height()
        p.setOpacity(opacity)
        p.drawPixmap(QRectF(dx, 0, W, H), slide['pix'], self._src_rect(slide, now))

    def _paint(self, p):
        p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
        W = self.width()
        p.fillRect(self.rect(), BG_COLOR)
        now = self._now()
        if self.cur is None:
            return
        a = 1.0
        if self.trans_t0 is not None and self.prev is not None:
            a = _ease(max(0.0, min(1.0, (now - self.trans_t0) / max(1, self.params.get('trans_ms', 1000)))))
        if self.prev is not None and a < 1.0:
            if self.params.get('transition') == 'slide':
                self._draw(p, self.prev, now, dx=-a * W)
                self._draw(p, self.cur, now, dx=(1.0 - a) * W)
            else:
                self._draw(p, self.prev, now)
                self._draw(p, self.cur, now, opacity=a)
        else:
            self._draw(p, self.cur, now)
        p.setOpacity(1.0)


class SlideshowRaster(_SlideshowLogic, QWidget):
    def __init__(self, parent=None):
        QWidget.__init__(self, parent)
        self.setAttribute(Qt.WidgetAttribute.WA_OpaquePaintEvent)
        self._setup(fps=30)

    def paintEvent(self, ev):
        p = QPainter(self)
        self._paint(p)
        p.end()


if QOpenGLWidget is not None:
    class SlideshowGL(_SlideshowLogic, QOpenGLWidget):
        def __init__(self, parent=None):
            QOpenGLWidget.__init__(self, parent)
            self._setup(fps=60)

        def paintGL(self):
            p = QPainter(self)
            self._paint(p)
            p.end()
else:
    SlideshowGL = None


def create_slideshow(parent, renderer='gl'):
    """renderer: 'gl' (default, falls back to raster) or 'raster'.
    FREETVLAUNCHER_SLIDESHOW_RASTER=1 forces the raster widget."""
    if renderer != 'raster' and SlideshowGL is not None and not os.environ.get('FREETVLAUNCHER_SLIDESHOW_RASTER'):
        try:
            return SlideshowGL(parent)
        except Exception as e:
            print(f"[slideshow] GL widget unavailable ({e}), using raster")
    return SlideshowRaster(parent)
