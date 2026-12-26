"""
The look of the games screen: its styles, logo, background, focus frame and home tile.
Everything is drawn here, except the console photos in assets/games/.
"""
from pathlib import Path

from PyQt6.QtCore import Qt, QRectF, QPointF
from PyQt6.QtGui import QImage, QColor, QPainter, QPainterPath, QPixmap, QLinearGradient, QRadialGradient, QFont, QPen

from modules.i18n import tr
from modules.atv import theme
from modules.games import sealed
from modules.games.emulators import EMULATORS

PHOTOS = Path(__file__).resolve().parents[2] / 'assets' / 'games'


class Style:
    def __init__(self, top, bottom, light, panel, text, text_2, accent, on_accent, chip):
        self.top, self.bottom = QColor(top), QColor(bottom)    # background
        self.light = QColor(light)                             # a soft light from above
        self.panel = QColor(panel)
        self.text, self.text_2 = QColor(text), QColor(text_2)
        self.accent, self.on_accent = QColor(accent), QColor(on_accent)
        self.chip = QColor(chip)                               # a tab that is not selected


STYLES = {
    'graphite': Style('#1B1D21', '#0F1012', '#14FFFFFF', '#1D1F23', '#ECEDEF', '#969BA3',
                      '#ECEDEF', '#17181B', '#0FFFFFFF'),
    'midnight': Style('#152038', '#0A0F1B', '#1C86A8E8', '#141D31', '#E6ECF7', '#8F9DB8',
                      '#9DBBF0', '#0E1626', '#12A9C2F0'),
    'amber': Style('#241C15', '#120E0B', '#1CE0A860', '#221B14', '#F2E8DA', '#A8998A',
                   '#E0AC66', '#20170D', '#12F0D0A0'),
    'paper': Style('#F4F1EA', '#E4DFD4', '#60FFFFFF', '#F7F4EE', '#25231F', '#6F6A61',
                   '#35322C', '#F7F4EE', '#10000000'),
}
DEFAULT = 'graphite'
_current = STYLES[DEFAULT]


def names():
    return {'graphite': tr('Graphite'), 'midnight': tr('Midnight'), 'amber': tr('Amber'), 'paper': tr('Paper')}


def apply(name):
    global _current
    _current = STYLES.get(name, STYLES[DEFAULT])


def style():
    return _current


def games_text(n):
    return tr('1 game') if n == 1 else tr('{0} games').format(n)


def _alpha(color, a):
    c = QColor(color)
    c.setAlpha(a)
    return c


def paint_background(p, w, h):
    st = _current
    base = QLinearGradient(0, 0, 0, h)
    base.setColorAt(0, st.top)
    base.setColorAt(1, st.bottom)
    p.fillRect(QRectF(0, 0, w, h), base)
    light = QRadialGradient(QPointF(w * 0.22, -h * 0.15), w * 0.65)
    light.setColorAt(0, st.light)
    light.setColorAt(1, _alpha(st.light, 0))
    p.fillRect(QRectF(0, 0, w, h), light)


def console_photo(emu_id):
    return PHOTOS / f'{EMULATORS[emu_id].photo}.dat'


def paint_console(p, emu_id, area):
    """The photo of the console, as large as fits in the area, centred."""
    photo = QImage.fromData(sealed.read(console_photo(emu_id)))
    if photo.isNull() or area.width() < 1 or area.height() < 1:
        return
    photo = photo.scaled(int(area.width()), int(area.height()), Qt.AspectRatioMode.KeepAspectRatio,
                         Qt.TransformationMode.SmoothTransformation)
    p.drawImage(QPointF(area.center().x() - photo.width() / 2, area.center().y() - photo.height() / 2), photo)


def paint_mark(p, rect):
    """The logo: the four buttons of a gamepad, the top one pressed."""
    st = _current
    size = min(rect.width(), rect.height())
    c, r, d = rect.center(), size * 0.17, size * 0.32
    p.save()
    for dx, dy, pressed in ((0, -d, True), (d, 0, False), (0, d, False), (-d, 0, False)):
        centre = c + QPointF(dx, dy)
        if pressed:
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(st.accent)
            p.drawEllipse(centre, r, r)
        else:
            width = size * 0.055
            p.setPen(QPen(st.text_2, width))
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.drawEllipse(centre, r - width / 2, r - width / 2)
    p.restore()


def _wordmark(name, px):
    """The name in lower case, its second half bolder."""
    name = name.lower()
    cut = 5 if len(name) > 6 else len(name)
    path = QPainterPath()
    x = 0.0
    for part, weight in ((name[:cut], QFont.Weight.Light), (name[cut:], QFont.Weight.DemiBold)):
        if not part:
            continue
        f = theme.font(px, weight)
        f.setLetterSpacing(QFont.SpacingType.PercentageSpacing, 101)
        piece = QPainterPath()
        piece.addText(x, 0, f, part)
        path.addPath(piece)
        x = piece.boundingRect().right() + px * 0.04
    return path


def paint_logo(p, name, x, cy, px):
    """Mark and name in a row, its left edge at x."""
    mark = px * 1.15
    paint_mark(p, QRectF(x, cy - mark / 2, mark, mark))
    path = _wordmark(name, px)
    f = theme.font(px)
    x_height = px * 0.53 if f.pixelSize() else px
    path.translate(x + mark + px * 0.38 - path.boundingRect().left(), cy + x_height / 2)
    p.fillPath(path, _current.text)


def banner(name, w, h, radius):
    """The home screen tile (16:9)."""
    out = QPixmap(w, h)
    out.fill(Qt.GlobalColor.transparent)
    p = QPainter(out)
    p.setRenderHints(QPainter.RenderHint.Antialiasing | QPainter.RenderHint.TextAntialiasing)
    clip = QPainterPath()
    clip.addRoundedRect(QRectF(0, 0, w, h), radius, radius)
    p.setClipPath(clip)
    paint_background(p, w, h)
    px = h * 0.2
    mark, gap = px * 1.15, px * 0.38
    while mark + gap + _wordmark(name, px).boundingRect().width() > w * 0.86 and px > 8:
        px -= 1
        mark, gap = px * 1.15, px * 0.38
    paint_logo(p, name, (w - mark - gap - _wordmark(name, px).boundingRect().width()) / 2, h / 2, px)
    p.end()
    return out


def paint_focus(p, rect, radius, s):
    """The frame of the thing in focus, with a soft shadow."""
    p.save()
    p.setPen(Qt.PenStyle.NoPen)
    for grow, a in ((16, 12), (11, 20), (7, 30)):
        p.setBrush(QColor(0, 0, 0, a))
        p.drawRoundedRect(rect.adjusted(-s(grow), -s(grow) + s(6), s(grow), s(grow) + s(6)),
                          radius + s(grow), radius + s(grow))
    p.setBrush(Qt.BrushStyle.NoBrush)
    p.setPen(QPen(_current.accent, s(4)))
    p.drawRoundedRect(rect.adjusted(-s(5), -s(5), s(5), s(5)), radius + s(5), radius + s(5))
    p.restore()


def paint_letters(p, letters, position, shown, cx, cy, s):
    """The letters of a list on a pill like the tabs, rolled so `position` is under the mark.
    `shown` goes from 0 (gone) to 1; it drops a little as it comes in."""
    st = _current
    cell, height = s(64), s(80)
    width = cell * min(7, max(3, len(letters))) + s(32)
    cy -= (1 - shown) * s(28)
    pill = QRectF(cx - width / 2, cy - height / 2, width, height)
    p.save()
    p.setOpacity(shown)
    p.setPen(Qt.PenStyle.NoPen)
    for grow, a in ((14, 14), (9, 22), (4, 34)):
        p.setBrush(QColor(0, 0, 0, a))
        p.drawRoundedRect(pill.adjusted(-s(grow), -s(grow) + s(6), s(grow), s(grow) + s(6)),
                          height / 2 + s(grow), height / 2 + s(grow))
    p.setBrush(st.panel)
    p.drawRoundedRect(pill, height / 2, height / 2)
    p.setBrush(st.chip)
    p.drawRoundedRect(pill, height / 2, height / 2)
    p.setBrush(st.accent)
    p.drawEllipse(QPointF(cx, cy), s(28), s(28))
    p.setClipRect(pill.adjusted(s(10), 0, -s(10), 0))
    reach = width / 2 / cell
    for i, letter in enumerate(letters):
        away = abs(i - position)
        if away > reach:
            continue
        on = away < 0.5
        p.setOpacity(shown * (1.0 if on else max(0.0, 1 - away / (reach + 0.4))))
        p.setPen(st.on_accent if on else st.text)
        p.setFont(theme.font(s(30 if on else 25), QFont.Weight.Bold if on else QFont.Weight.Medium))
        p.drawText(QRectF(cx + (i - position) * cell - cell / 2, cy - height / 2, cell, height),
                   Qt.AlignmentFlag.AlignCenter, letter)
    p.restore()


def pixmap_of(picture):
    """A QPixmap of a state picture (PNG bytes or (width, height, RGBA)), or None."""
    if not picture:
        return None
    if isinstance(picture, tuple):
        w, h, pixels = picture
        image = QImage(pixels, w, h, w * 4, QImage.Format.Format_RGBX8888).copy()
    else:
        image = QImage.fromData(picture)
    return None if image.isNull() else QPixmap.fromImage(image)


def paint_shot(p, area, shot, empty, s):
    """The screenshot of a save state, 4:3 as on the console, or `empty` in its place."""
    st = _current
    w = min(area.width(), area.height() * 4 / 3)
    r = QRectF(area.center().x() - w / 2, area.top(), w, w * 3 / 4)
    clip = QPainterPath()
    clip.addRoundedRect(r, s(16), s(16))
    p.save()
    p.setClipPath(clip)
    if shot:
        p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
        p.fillRect(r, QColor('black'))
        # the middle, in the frame's shape: a screenshot of a 16:9 window has black sides
        w, h = shot.width(), shot.height()
        cut = min(w, h * 4 / 3)
        p.drawPixmap(r, shot, QRectF((w - cut) / 2, (h - cut * 3 / 4) / 2, cut, cut * 3 / 4))
    else:
        p.fillRect(r, st.chip)
        p.setPen(st.text_2)
        p.setFont(theme.font(s(22)))
        p.drawText(r, Qt.AlignmentFlag.AlignCenter, empty)
    p.restore()
    return r
