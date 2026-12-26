"""
Theme for the Android TV (Google TV) style UI: palette, typography (Roboto),
Material Icons and a scaling helper based on a 1920x1080 design canvas.
"""
from pathlib import Path

from PyQt6.QtCore import Qt, QRectF
from PyQt6.QtGui import QColor, QFont, QFontDatabase, QPainter

_ASSETS = Path(__file__).resolve().parent.parent.parent / 'assets'
FONTS_DIR = _ASSETS / 'fonts'

# ---------------------------------------------------------------- palette
# Google TV dark theme values (Material dark surfaces + Google blue accent).
BG = QColor('#0E1012')            # home background
SURFACE = QColor('#1F2125')       # side panels / menus
SURFACE_2 = QColor('#2B2E33')     # raised elements on panels (tiles, keys)
SURFACE_3 = QColor('#3A3D42')
TEXT = QColor('#E8EAED')          # primary text
TEXT_2 = QColor('#A8ADB4')        # secondary text
TEXT_3 = QColor('#7A8088')        # disabled / hints
FOCUS_BG = QColor('#E8EAED')      # focused pill / list item background
FOCUS_TEXT = QColor('#1F2125')    # text on focused pill
ACCENT = QColor('#8AB4F8')        # Google blue (dark theme)
ACCENT_ON = QColor('#7FCFA0')     # "on" switch tint
DANGER = QColor('#F28B82')

FONT_FAMILY = 'Roboto'
ICON_FAMILY = 'Material Icons'

# Material Icons codepoints (font: MaterialIcons-Regular.ttf, Apache 2.0)
ICONS = {
    'skip_prev': '', 'pause': '', 'volume_down': '', 'volume_mute': '',
    'subscriptions': '', 'history': '', 'smart_display': '', 'timer_off': '',
    'arrow_up': '', 'arrow_down': '',
    'search': '', 'settings': '', 'power': '', 'add': '',
    'wifi': '', 'wifi_off': '', 'apps': '', 'home': '',
    'restart': '', 'bedtime': '', 'edit': '', 'delete': '',
    'open': '', 'move': '', 'info': '', 'check': '',
    'chevron_right': '', 'chevron_left': '', 'keyboard': '',
    'videocam': '', 'wallpaper': '', 'volume': '', 'volume_off': '',
    'tv': '', 'gamepad': '', 'lock': '', 'backup': '',
    'restore': '', 'lan': '', 'wifi_full': '', 'label': '',
    'image': '', 'download': '', 'refresh': '', 'backspace': '',
    'space': '', 'shift': '', 'caps': '', 'close': '',
    'folder': '', 'schedule': '', 'display': '', 'music': '',
    'check_circle': '', 'radio_off': '', 'radio_on': '',
    'checkbox_on': '', 'checkbox_off': '', 'account': '',
    'palette': '', 'timer': '', 'night': '', 'movie': '',
    'arrow_back': '', 'arrow_forward': '', 'skip_next': '',
    'landscape': '', 'photo_library': '', 'slideshow': '',
    'notifications': '', 'desktop': '', 'update': '',
    'tune': '', 'remote': '', 'key': '', 'category': '',
    'play': '', 'memory': '', 'language': '', 'router': '',
    'logout': '', 'swap': '', 'drag': '', 'cloud_download': '',
    'wifi_lock': '', 'dns': '', 'visibility': '',
    'bluetooth': '', 'bluetooth_connected': '', 'bluetooth_disabled': '',
    'bluetooth_searching': '', 'headset': '', 'speaker': '', 'mouse': '',
    'hdr': '', 'hdmi': '', 'aspect_ratio': '', 'high_quality': '',
    'contrast': '', 'surround': '', 'link_off': '', 'devices': '',
    'cast': '', 'phone': '',
    'security': '', 'fit_screen': '',
    # the weather; 'partly_cloudy' is made of two of them in draw_icon
    'wb_sunny': '\ue430', 'nights_stay': '\uea46', 'cloud': '\ue2bd', 'dehaze': '\ue3c7',
    'grain': '\ue3ea', 'ac_unit': '\ueb3b', 'opacity': '\ue91c', 'flash_on': '\ue3e7',
}

_fonts_loaded = False


def load_fonts():
    """Register the bundled Roboto + Material Icons fonts (idempotent)."""
    global _fonts_loaded, FONT_FAMILY, ICON_FAMILY
    if _fonts_loaded:
        return
    _fonts_loaded = True
    families = set()
    for ttf in sorted(FONTS_DIR.glob('*.ttf')):
        fid = QFontDatabase.addApplicationFont(str(ttf))
        if fid >= 0:
            families.update(QFontDatabase.applicationFontFamilies(fid))
    if 'Roboto' not in families:
        FONT_FAMILY = 'Noto Sans'
        print('[atv] Roboto not available, falling back to Noto Sans')
    if 'Material Icons' not in families:
        print('[atv] WARNING: Material Icons font missing, icons will not render')


class Scale:
    """Maps the 1920x1080 design canvas to the real screen."""

    def __init__(self, width, height):
        self.f = min(width / 1920.0, height / 1080.0)

    def __call__(self, v):
        return int(round(v * self.f))

    def fl(self, v):
        return v * self.f


def font(px, weight=QFont.Weight.Normal, family=None):
    f = QFont(family or FONT_FAMILY)
    f.setPixelSize(max(1, int(px)))
    f.setWeight(weight)
    f.setHintingPreference(QFont.HintingPreference.PreferNoHinting)
    return f


def icon_font(px):
    f = QFont(ICON_FAMILY)
    f.setPixelSize(max(1, int(px)))
    return f


def draw_icon(p: QPainter, name, rect: QRectF, color: QColor, px=None):
    """Draw a Material icon centred in rect."""
    px = px or min(rect.width(), rect.height())
    if name == 'partly_cloudy':
        box = QRectF(rect.center().x() - px / 2, rect.center().y() - px / 2, px, px)
        sun, cloud = px * 0.6, px * 0.8
        draw_icon(p, 'wb_sunny', QRectF(box.right() - sun, box.top(), sun, sun), color)
        draw_icon(p, 'cloud', QRectF(box.left(), box.bottom() - cloud, cloud, cloud), color)
        return
    glyph = ICONS.get(name, name)
    p.save()
    p.setFont(icon_font(px))
    p.setPen(color)
    p.drawText(rect, Qt.AlignmentFlag.AlignCenter, glyph)
    p.restore()


def with_alpha(c: QColor, a: float) -> QColor:
    c2 = QColor(c)
    c2.setAlphaF(max(0.0, min(1.0, c.alphaF() * a)))
    return c2


def lerp_color(a: QColor, b: QColor, t: float) -> QColor:
    t = max(0.0, min(1.0, t))
    return QColor.fromRgbF(
        a.redF() + (b.redF() - a.redF()) * t,
        a.greenF() + (b.greenF() - a.greenF()) * t,
        a.blueF() + (b.blueF() - a.blueF()) * t,
        a.alphaF() + (b.alphaF() - a.alphaF()) * t,
    )


def elide(p: QPainter, text, width):
    return p.fontMetrics().elidedText(text, Qt.TextElideMode.ElideRight, int(width))
