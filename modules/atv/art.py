"""
App artwork (16:9 banners, like Android TV app banners): resolution of the
image file for an app, rounded/cover-fit pixmap cache and a generated
fallback banner (coloured card with the app name) for apps without art.
"""
import hashlib
import os
from pathlib import Path

from PyQt6.QtCore import Qt, QRectF
from PyQt6.QtGui import (QColor, QPainter, QPainterPath, QPixmap, QLinearGradient,
                         QFont, QImage, QImageReader)

from modules import cards
from modules.atv import theme, games_look

# own banners and the generated ones; not part of the repository
ART_DIR = Path(__file__).resolve().parents[2] / 'assets' / 'art'

# stands for the path of a card, which is not a file
CARD = 'card:'

IMAGE_EXT = {'.png', '.jpg', '.jpeg', '.webp', '.bmp', '.gif', '.tif', '.tiff', '.svg', '.xpm', '.ico'}

# Muted Material colours used for generated banners
_FALLBACK_COLORS = ['#1A73E8', '#D93025', '#188038', '#E37400', '#9334E6',
                    '#007B83', '#C5221F', '#1967D2', '#B06000', '#5F6368']


def safe_name(name):
    s = "".join(c for c in name if c.isalnum() or c in (' ', '-', '_'))
    return s.strip().replace(' ', '_')


class ArtCache:
    def __init__(self, tiles_dir=None):
        self.tiles_dir = Path(tiles_dir) if tiles_dir else None
        self._src = {}        # path -> QPixmap (original, possibly downscaled)
        self._cache = {}      # (path|name, w, h, r) -> QPixmap

    def clear(self):
        self._src.clear()
        self._cache.clear()

    def art_path(self, app):
        """The launcher's own card, else the configured 'icon' image, else
        tiles/<SafeName>.<ext> (downloaded covers). The launcher's own tiles only
        take an image the user picked. A card stands in for a downloaded cover,
        but not for an image the user picked."""
        icon = str(app.get('icon') or '')
        if cards.has(app) and not (icon and not self._in_tiles(icon)):
            return CARD + cards.app_id(app)
        if icon and Path(icon).suffix.lower() in IMAGE_EXT and Path(icon).is_file():
            return icon
        if self.tiles_dir and not app.get('builtin'):
            sn = safe_name(app.get('name', ''))
            for ext in ('.png', '.jpg', '.jpeg', '.webp'):
                p = self.tiles_dir / f"{sn}{ext}"
                if p.exists():
                    return str(p)
        return None

    def _in_tiles(self, path):
        """Whether an image file is one of the downloaded covers or the launcher's own art."""
        return Path(path).parent in (self.tiles_dir, ART_DIR)

    def _load(self, path):
        pm = self._src.get(path)
        if pm is None and path.startswith(CARD):
            data = cards.card({'path': path[len(CARD):]})
            img = QImage.fromData(data) if data else QImage()
            pm = self._src[path] = QPixmap.fromImage(img) if not img.isNull() else QPixmap()
        if pm is None:
            reader = QImageReader(path)
            reader.setAutoTransform(True)
            size = reader.size()
            if size.isValid() and size.width() > 1280:
                reader.setScaledSize(size.scaled(1280, 1280, Qt.AspectRatioMode.KeepAspectRatio))
            img = reader.read()
            pm = QPixmap.fromImage(img) if not img.isNull() else QPixmap()
            self._src[path] = pm
        return pm

    def forget(self, path):
        """Read an image file again the next time it is needed."""
        self._src.pop(path, None)
        for key in [k for k in self._cache if k[0] == path]:
            del self._cache[key]

    def banner(self, app, w, h, radius):
        w, h = int(w), int(h)
        cover = str(app.get('cover') or '') if app.get('game') else ''
        cover = cover if cover and os.path.isfile(cover) else ''     # a running game
        path = cover or self.art_path(app)
        key = (path or ('#gen', app.get('name', '')), w, h, int(radius))
        pm = self._cache.get(key)
        if pm is not None:
            return pm
        src = self._load(path) if path else None
        if cover and not src.isNull():
            pm = self._boxart(src, w, h, radius)
        elif src is not None and not src.isNull():
            pm = self._rounded_cover(src, w, h, radius)
        elif app.get('builtin') == 'games':
            pm = games_look.banner(app.get('name', ''), w, h, radius)
        else:
            pm = self._generated(app.get('name', '?'), w, h, radius, self.system_icon(app))
        self._cache[key] = pm
        return pm

    def image(self, path, w, h, radius):
        """Any image file (YouTube thumbnail, album art) as a rounded cover pixmap."""
        w, h = int(w), int(h)
        key = ('#img', path, w, h, int(radius))
        pm = self._cache.get(key)
        if pm is None:
            src = self._load(path)
            pm = self._rounded_cover(src, w, h, radius, fit=False) if not src.isNull() else self._generated('', w, h, radius)
            if len(self._cache) > 600:
                self._cache.clear()
            self._cache[key] = pm
        return pm

    def forget(self, path):
        self._src.pop(path, None)
        for k in [k for k in self._cache if path in k]:
            del self._cache[k]

    @staticmethod
    def _rounded_cover(src, w, h, radius, fit=True):
        out = QPixmap(w, h)
        out.fill(Qt.GlobalColor.transparent)
        p = QPainter(out)
        p.setRenderHints(QPainter.RenderHint.Antialiasing | QPainter.RenderHint.SmoothPixmapTransform)
        path = QPainterPath()
        path.addRoundedRect(QRectF(0, 0, w, h), radius, radius)
        p.setClipPath(path)
        src_ratio = src.width() / max(1, src.height())
        dst_ratio = w / max(1, h)
        if fit and abs(src_ratio / dst_ratio - 1) > 0.08:
            # Different aspect (e.g. 920x430 Steam capsules): fit the whole
            # image over its own border colour instead of cropping the logo.
            p.fillRect(QRectF(0, 0, w, h), ArtCache._border_color(src))
            scaled = src.scaled(w, h, Qt.AspectRatioMode.KeepAspectRatio,
                                Qt.TransformationMode.SmoothTransformation)
        else:
            scaled = src.scaled(w, h, Qt.AspectRatioMode.KeepAspectRatioByExpanding,
                                Qt.TransformationMode.SmoothTransformation)
        p.drawPixmap(int((w - scaled.width()) / 2), int((h - scaled.height()) / 2), scaled)
        p.end()
        return out

    @staticmethod
    def _boxart(src, w, h, radius):
        """A game's cover, whole, over a blurred and darkened copy of itself."""
        out = QPixmap(w, h)
        out.fill(Qt.GlobalColor.transparent)
        p = QPainter(out)
        p.setRenderHints(QPainter.RenderHint.Antialiasing | QPainter.RenderHint.SmoothPixmapTransform)
        path = QPainterPath()
        path.addRoundedRect(QRectF(0, 0, w, h), radius, radius)
        p.setClipPath(path)
        smooth = Qt.TransformationMode.SmoothTransformation
        back = src.scaled(16, 16, Qt.AspectRatioMode.IgnoreAspectRatio, smooth)
        p.drawPixmap(QRectF(0, 0, w, h), back, QRectF(back.rect()))
        p.fillRect(QRectF(0, 0, w, h), QColor(0, 0, 0, 110))
        front = src.scaled(w, int(h * 0.9), Qt.AspectRatioMode.KeepAspectRatio, smooth)
        p.drawPixmap(int((w - front.width()) / 2), int((h - front.height()) / 2), front)
        p.end()
        return out

    @staticmethod
    def _border_color(src):
        img = src.toImage().scaled(24, 24, Qt.AspectRatioMode.IgnoreAspectRatio,
                                   Qt.TransformationMode.SmoothTransformation)
        r = g = b = n = 0
        for x in range(24):
            for y in range(24):
                if x in (0, 23) or y in (0, 23):
                    c = img.pixelColor(x, y)
                    a = c.alphaF()
                    r += c.red() * a + 32 * (1 - a)
                    g += c.green() * a + 34 * (1 - a)
                    b += c.blue() * a + 37 * (1 - a)
                    n += 1
        return QColor(int(r / n), int(g / n), int(b / n))

    @staticmethod
    def system_icon(app):
        """Icon from the .desktop entry (theme name or absolute path)."""
        from PyQt6.QtGui import QIcon
        name = str(app.get('sys_icon') or '')
        if not name:
            icon = str(app.get('icon') or '')
            if icon and Path(icon).suffix.lower() in ('.svg', '.png', '.xpm') and Path(icon).is_file():
                name = icon
        if not name:
            return None
        if os.path.isabs(name):
            ic = QIcon(name) if Path(name).exists() else QIcon()
        else:
            ic = QIcon.fromTheme(name)
            if ic.isNull():
                for base in ('/var/lib/flatpak/exports/share/icons/hicolor',
                             str(Path.home() / '.local/share/flatpak/exports/share/icons/hicolor'),
                             '/usr/share/icons/hicolor', '/usr/share/pixmaps'):
                    for sub in ('scalable/apps', '256x256/apps', '128x128/apps', '64x64/apps', ''):
                        for ext in ('.svg', '.png', '.xpm'):
                            f = Path(base) / sub / f"{name}{ext}"
                            if f.exists():
                                return QIcon(str(f))
        return None if ic.isNull() else ic

    @staticmethod
    def color_for(name):
        idx = int(hashlib.md5(name.encode('utf-8')).hexdigest(), 16) % len(_FALLBACK_COLORS)
        return QColor(_FALLBACK_COLORS[idx])

    @staticmethod
    def _dominant(img):
        """Average colour of the opaque pixels of an icon (for the banner background)."""
        small = img.scaled(24, 24, Qt.AspectRatioMode.IgnoreAspectRatio, Qt.TransformationMode.SmoothTransformation)
        r = g = b = n = 0
        for x in range(24):
            for y in range(24):
                c = small.pixelColor(x, y)
                if c.alpha() > 200 and not (c.red() > 235 and c.green() > 235 and c.blue() > 235):
                    r += c.red(); g += c.green(); b += c.blue(); n += 1
        if not n:
            return None
        return QColor(r // n, g // n, b // n)

    @classmethod
    def _generated(cls, name, w, h, radius, icon=None):
        """Android TV style banner: app icon on the left, name on the right,
        background derived from the icon colour (like make-banners.sh)."""
        out = QPixmap(w, h)
        out.fill(Qt.GlobalColor.transparent)
        p = QPainter(out)
        p.setRenderHints(QPainter.RenderHint.Antialiasing | QPainter.RenderHint.TextAntialiasing
                         | QPainter.RenderHint.SmoothPixmapTransform)
        ipm = icon.pixmap(256, 256) if icon is not None else None
        base = None
        if ipm is not None and not ipm.isNull():
            base = cls._dominant(ipm.toImage())
        if base is None:
            base = cls.color_for(name or '?')
        hh, ss, ll, _ = base.getHslF()
        bg_top = QColor.fromHslF(hh, min(1.0, ss * 0.85), 0.30)
        bg_bot = QColor.fromHslF(hh, min(1.0, ss * 0.85), 0.16)
        g = QLinearGradient(0, 0, w, h)
        g.setColorAt(0, bg_top)
        g.setColorAt(1, bg_bot)
        path = QPainterPath()
        path.addRoundedRect(QRectF(0, 0, w, h), radius, radius)
        p.fillPath(path, g)
        p.setPen(QColor('white'))
        smallest = max(10, int(h * 0.07))       # the saved banner is large: 10 px there cannot be read on a card
        if ipm is not None and not ipm.isNull():
            isz = int(h * 0.5)
            ix = int(w * 0.08)
            p.drawPixmap(QRectF(ix, (h - isz) / 2, isz, isz), ipm, QRectF(0, 0, ipm.width(), ipm.height()))
            tx = ix + isz + int(w * 0.06)
            avail = w - tx - int(w * 0.06)
            px = max(10, int(h * 0.17))
            p.setFont(theme.font(px, QFont.Weight.Bold))
            while p.fontMetrics().horizontalAdvance(name) > avail and px > smallest:
                px -= 1
                p.setFont(theme.font(px, QFont.Weight.Bold))
            text = p.fontMetrics().elidedText(name, Qt.TextElideMode.ElideRight, int(avail))
            p.drawText(QRectF(tx, 0, avail, h), Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft, text)
            p.end()
            return out
        px = max(12, int(h * 0.2))
        p.setFont(theme.font(px, QFont.Weight.Bold))
        while p.fontMetrics().horizontalAdvance(name) > w * 0.86 and px > smallest:
            px -= 1
            p.setFont(theme.font(px, QFont.Weight.Bold))
        text = p.fontMetrics().elidedText(name, Qt.TextElideMode.ElideRight, int(w * 0.92))
        p.drawText(QRectF(0, 0, w, h), Qt.AlignmentFlag.AlignCenter, text)
        p.end()
        return out

    def save_generated_banner(self, app, folder):
        """Writes the generated banner as a 1280x720 PNG (persistent cover)."""
        folder = Path(folder)
        folder.mkdir(parents=True, exist_ok=True)
        pm = self._generated(app.get('name', '?'), 1280, 720, 0, self.system_icon(app))
        dst = folder / f"{safe_name(app.get('name', 'app')).lower()}.png"
        pm.save(str(dst), 'PNG')
        return str(dst)
