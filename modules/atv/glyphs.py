"""Button pictures for the games screen, drawn for an Xbox, PlayStation or Nintendo pad."""
from PyQt6.QtCore import Qt, QRectF, QPointF
from PyQt6.QtGui import QColor, QPainter, QPainterPath, QPen, QFont

from modules.atv.theme import font

LAYOUTS = ('xbox', 'playstation', 'nintendo')
_layout = 'xbox'

# what each action presses: the button's place on the pad (south, east, west, north) or a named one
FACE = {'confirm': 'south', 'back': 'east', 'menu': 'west', 'favorite': 'north'}

_XBOX = {'south': ('A', '#5FB760'), 'east': ('B', '#E0574F'), 'west': ('X', '#4C8FE0'), 'north': ('Y', '#E5B93C')}
_NINTENDO = {'south': ('B', '#8A8F98'), 'east': ('A', '#8A8F98'), 'west': ('Y', '#8A8F98'), 'north': ('X', '#8A8F98')}
_PLAY = {'south': ('cross', '#6FA3E8'), 'east': ('circle', '#E8706A'),
         'west': ('square', '#DB93C8'), 'north': ('triangle', '#4FC9A8')}
_PILLS = {
    'xbox': {'prev': 'LB', 'next': 'RB', 'prev_letter': 'LT', 'next_letter': 'RT', 'start': 'Menu', 'select': 'View'},
    'playstation': {'prev': 'L1', 'next': 'R1', 'prev_letter': 'L2', 'next_letter': 'R2', 'start': 'Options', 'select': 'Share'},
    'nintendo': {'prev': 'L', 'next': 'R', 'prev_letter': 'ZL', 'next_letter': 'ZR', 'start': '+', 'select': '-'},
}


def set_layout(name):
    global _layout
    _layout = name if name in LAYOUTS else 'xbox'


def apply(pref, pads):
    """Pick the layout from the setting, or from the first pad when it is 'auto'."""
    set_layout(guess(pads[0] if pads else '') if pref == 'auto' else pref)


def layout():
    return _layout


def guess(pad_name):
    """The layout that suits a pad, from the name SDL gives it."""
    n = (pad_name or '').lower()
    if any(k in n for k in ('playstation', 'dualshock', 'dualsense', 'ps2', 'ps3', 'ps4', 'ps5', 'sony', 'wireless controller')):
        return 'playstation'
    if any(k in n for k in ('nintendo', 'switch', 'pro controller', 'joy-con', 'wii')):
        return 'nintendo'
    return 'xbox'


def face_for(action):
    """Place of the button that does `action`. Nintendo pads confirm with the right-hand button."""
    place = FACE[action]
    if _layout == 'nintendo' and place in ('south', 'east'):
        place = 'east' if place == 'south' else 'south'
    return place


def width(action, size):
    if action in FACE:
        return size
    if action == 'combo':
        return size * 2.9 + 8
    return size * (1.0 + 0.32 * len(_PILLS[_layout].get(action, '')))


def draw(p, x, y, size, action):
    """Paint the button for `action` with its left edge at x and centred on y. Returns its width."""
    p.save()
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    try:
        if action in FACE:
            _face(p, QRectF(x, y - size / 2, size, size), face_for(action))
            return size
        if action == 'combo':                     # start and select together
            w = _pill(p, x, y, size, 'start')
            return w + _pill(p, x + w + 6, y, size, 'select') + 6
        return _pill(p, x, y, size, action)
    finally:
        p.restore()


def _face(p, r, place):
    table = {'xbox': _XBOX, 'playstation': _PLAY, 'nintendo': _NINTENDO}[_layout]
    mark, color = table[place]
    p.setPen(Qt.PenStyle.NoPen)
    p.setBrush(QColor(color) if _layout == 'xbox' else QColor('#4A4F5A'))
    if _layout == 'nintendo':
        p.setBrush(QColor('#5A606B'))
    p.drawEllipse(r)
    if _layout != 'playstation':
        p.setPen(QColor('#FFFFFF'))
        p.setFont(font(max(8, int(r.height() * 0.52)), QFont.Weight.Bold))
        p.drawText(r, Qt.AlignmentFlag.AlignCenter, mark)
        return
    pen = QPen(QColor(color), max(1.6, r.height() * 0.1), Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap,
               Qt.PenJoinStyle.RoundJoin)
    p.setPen(pen)
    p.setBrush(Qt.BrushStyle.NoBrush)
    c, k = r.center(), r.height() * 0.2
    if mark == 'cross':
        p.drawLine(QPointF(c.x() - k, c.y() - k), QPointF(c.x() + k, c.y() + k))
        p.drawLine(QPointF(c.x() - k, c.y() + k), QPointF(c.x() + k, c.y() - k))
    elif mark == 'circle':
        p.drawEllipse(c, k * 1.1, k * 1.1)
    elif mark == 'square':
        p.drawRect(QRectF(c.x() - k, c.y() - k, 2 * k, 2 * k))
    else:
        path = QPainterPath()
        path.moveTo(c.x(), c.y() - k * 1.15)
        path.lineTo(c.x() + k * 1.2, c.y() + k * 0.85)
        path.lineTo(c.x() - k * 1.2, c.y() + k * 0.85)
        path.closeSubpath()
        p.drawPath(path)


def _pill(p, x, y, size, action):
    text = _PILLS[_layout].get(action, '')
    p.setFont(font(max(8, int(size * 0.42)), QFont.Weight.Bold))
    w = max(size, p.fontMetrics().horizontalAdvance(text) + size * 0.55)
    r = QRectF(x, y - size * 0.36, w, size * 0.72)
    p.setPen(Qt.PenStyle.NoPen)
    p.setBrush(QColor('#5A606B'))
    p.drawRoundedRect(r, r.height() / 2, r.height() / 2)
    p.setPen(QColor('#FFFFFF'))
    p.drawText(r, Qt.AlignmentFlag.AlignCenter, text)
    return w


def draw_row(p, x, y, size, items, gap, label_font, color):
    """[(action, text)] as 'button text' pairs in one line. Returns the end x."""
    for action, text in items:
        x += draw(p, x, y, size, action) + size * 0.3
        p.setPen(color)
        p.setFont(label_font)
        w = p.fontMetrics().horizontalAdvance(text)
        p.drawText(QRectF(x, y - size, w + 4, size * 2), Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft, text)
        x += w + (size * 0.25 if not text else gap)
    return x
