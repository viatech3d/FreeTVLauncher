#!/usr/bin/env python3
"""Draws the images of the boot animation (system/boot-splash). Only needed to
change how it looks: the images come with the launcher. Needs PyQt6 and Pillow.

  venv/bin/python scripts/make-boot-splash.py            the images and their places
  venv/bin/python scripts/make-boot-splash.py --video F  all of it as a video (ffmpeg)

Three strokes of light close in and become the TV of the logo; the name comes
out from behind it. The colours then go around the frame until the system is up.
Every image is a part of a black 1920x1080 screen.
"""
import math
import re
import subprocess
import sys
from pathlib import Path

from PIL import Image, ImageChops, ImageFilter
from PyQt6.QtCore import QPointF, QRectF, Qt
from PyQt6.QtGui import (QBrush, QColor, QConicalGradient, QFont, QFontDatabase, QFontMetricsF, QGuiApplication,
                         QImage, QPainter, QPainterPath, QPen, QPolygonF)

ROOT = Path(__file__).resolve().parent.parent
THEME = ROOT / 'system' / 'boot-splash' / 'plymouth'
SPLASH = ROOT / 'system' / 'boot-splash' / 'ksplash' / 'contents' / 'splash' / 'Splash.qml'
NAME, BY, AUTHOR = 'FreeTVLauncher', 'by ', 'Viatech3d'

W, H, FPS = 1920, 1080, 25
INTRO_S, LOOP_S, OFF_S = 3.36, 4.0, 1.72
COLORS = [QColor(c) for c in ('#5C9DFF', '#2FD6C3', '#A98BFA')]
WHITE, GREY = QColor('#E8EAED'), QColor('#8A9098')
CENTER_Y = 500
ALONE, BESIDE = 1.35, 0.78          # size of the logo: alone, and with the name beside
GAP = 56
HALF_W, HALF_H, RADIUS, STROKE = 148, 97, 17, 26        # the frame of the TV, from its centre
STEPS = 1200                        # points around the frame
BLACK = Image.new('RGB', (W, H))

app = QGuiApplication([sys.argv[0], '-platform', 'offscreen'])
_family = QFontDatabase.applicationFontFamilies(
    QFontDatabase.addApplicationFont(str(ROOT / 'assets/fonts/Roboto-Medium.ttf')))[0]


def font(px, spacing=0.0):
    f = QFont(_family)
    f.setPixelSize(px)
    f.setWeight(QFont.Weight.Medium)
    f.setLetterSpacing(QFont.SpacingType.AbsoluteSpacing, spacing)
    return f


NAME_FONT, BY_FONT = font(104), font(36, 1.5)
NAME_W = QFontMetricsF(NAME_FONT).horizontalAdvance(NAME)
LOGO_W = (2 * HALF_W + STROKE) * BESIDE
LOGO_X = 960 - (LOGO_W + GAP + NAME_W) / 2 + LOGO_W / 2


# ---------------------------------------------------------------- movement
def clamp(x):
    return max(0.0, min(1.0, x))


def part(t, start, end):
    return clamp((t - start) / (end - start))


def lerp(a, b, k):
    return a + (b - a) * k


def ease_out(x):
    return 1 - (1 - x) ** 3


def ease(x):
    return x * x * (3 - 2 * x)


def pop(x):
    """Goes a little past 1 before it stops."""
    return 1 + 2.2 * (x - 1) ** 3 + 1.2 * (x - 1) ** 2 if x > 0 else 0


def mix(a, b, k):
    return QColor(*[int(lerp(x, y, k)) for x, y in zip(a.getRgb()[:3], b.getRgb()[:3])])


# ---------------------------------------------------------------- drawing
def _frame_points():
    """Around the frame, clockwise from the middle of its top side."""
    w, h, r, p = HALF_W, HALF_H, RADIUS, QPainterPath()
    p.moveTo(0, -h)
    p.lineTo(w - r, -h)
    p.quadTo(w, -h, w, -h + r)
    p.lineTo(w, h - r)
    p.quadTo(w, h, w - r, h)
    p.lineTo(-w + r, h)
    p.quadTo(-w, h, -w, h - r)
    p.lineTo(-w, -h + r)
    p.quadTo(-w, -h, -w + r, -h)
    p.closeSubpath()
    return [p.pointAtPercent(i / STEPS) for i in range(STEPS + 1)]


FRAME = _frame_points()


def _angle(q):
    return (math.atan2(-q.y(), q.x()) / (2 * math.pi)) % 1


STOPS = sorted(((_angle(FRAME[i * STEPS // 3 + STEPS // 6]), COLORS[i]) for i in range(3)), key=lambda s: s[0])


def colors_around(turn):
    g = QConicalGradient(0, 0, -360 * turn)
    (first, c0), (last, c1) = STOPS[0], STOPS[-1]
    joint = mix(c1, c0, (1 - last) / (1 - last + first))
    g.setColorAt(0, joint)
    g.setColorAt(1, joint)
    for at, c in STOPS:
        g.setColorAt(at, c)
    return QBrush(g)


def stroke(i, closed, length, orbit):
    """One of the three strokes, between a wide orbit (closed=0) and its third of the frame (1)."""
    points = []
    for j in range(121):
        u = (i / 3 + orbit + length * j / 120) % 1
        q, a = FRAME[int(u * STEPS)], 2 * math.pi * u - math.pi / 2
        points.append(QPointF(lerp(430 * math.cos(a), q.x(), closed), lerp(215 * math.sin(a), q.y(), closed)))
    return QPolygonF(points)


def scene(closed=1.0, length=1 / 3, orbit=0.0, fade=1.0, ring=0.0, turn=0.0, play=0.0, base=0.0, name=0.0, by=0.0):
    """closed, length, orbit, fade: the strokes. ring: the whole frame, its colours turned by
    `turn`. name: from the logo alone (0) to the logo with the name beside (1)."""
    img = QImage(W, H, QImage.Format.Format_RGB888)
    img.fill(QColor(0, 0, 0))
    p = QPainter(img)
    p.setRenderHints(QPainter.RenderHint.Antialiasing | QPainter.RenderHint.TextAntialiasing)
    size, x = lerp(ALONE, BESIDE, name), lerp(960, LOGO_X, name)
    if name > 0:
        k = clamp((name - .25) / .75)
        left = x + (HALF_W + STROKE / 2) * size + GAP
        p.save()
        p.setClipRect(QRectF(left - 12, 0, W, H))
        p.setOpacity(k)
        p.setFont(NAME_FONT)
        p.setPen(WHITE)
        p.drawText(QRectF(left - 130 * (1 - k), CENTER_Y - 100, NAME_W + 50, 200),
                   Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft, NAME)
        p.restore()
    p.save()
    p.translate(x, CENTER_Y - 18 * size * ring * name)
    p.scale(size, size)
    if ring < 1:
        p.setOpacity(fade)
        for i, color in enumerate(COLORS):
            p.setPen(QPen(color, lerp(9, STROKE, closed), Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap,
                          Qt.PenJoinStyle.RoundJoin))
            p.drawPolyline(stroke(i, closed, length, orbit))
    if ring > 0:
        p.setOpacity(ring)
        p.setPen(QPen(colors_around(turn), STROKE))
        p.drawRoundedRect(QRectF(-HALF_W, -HALF_H, 2 * HALF_W, 2 * HALF_H), RADIUS, RADIUS)
    p.setOpacity(1)
    p.setPen(Qt.PenStyle.NoPen)
    p.setBrush(WHITE)
    if play > 0:
        p.save()
        p.scale(play, play)
        p.drawPolygon(QPolygonF([QPointF(-36, -50), QPointF(-36, 50), QPointF(54, 0)]))
        p.restore()
    if base > 0:
        p.drawRoundedRect(QRectF(-76 * base, 140, 152 * base, 24), 12, 12)
    p.restore()
    if by > 0:
        m = QFontMetricsF(BY_FONT)
        first = m.horizontalAdvance(BY)
        left, y = 960 - (first + m.horizontalAdvance(AUTHOR)) / 2, 960 + 14 * (1 - by)
        p.setFont(BY_FONT)
        p.setOpacity(by)
        p.setPen(GREY)
        p.drawText(QPointF(left, y), BY)
        p.setPen(WHITE)
        p.drawText(QPointF(left + first, y), AUTHOR)
    p.end()
    data = img.constBits()
    data.setsize(img.sizeInBytes())
    im = Image.frombuffer('RGB', (W, H), bytes(data), 'raw', 'RGB', img.bytesPerLine(), 1)
    glow = im.resize((W // 4, H // 4), Image.BOX).filter(ImageFilter.GaussianBlur(16))
    return ImageChops.screen(im, glow.point(lambda v: int(v * .22 + .5)).resize((W, H), Image.BICUBIC))


def intro(t):
    if t < 1.75:
        return scene(closed=ease(part(t, .35, 1.45)), length=lerp(.05, 1 / 3, ease(part(t, .1, 1.7))),
                     orbit=-1.15 * (1 - ease_out(part(t, 0, 1.7))), fade=ease(part(t, 0, .35)))
    return scene(ring=part(t, 1.75, 2.1), play=pop(part(t, 1.75, 2.15)), base=ease_out(part(t, 1.9, 2.25)),
                 name=ease(part(t, 2.25, 2.95)), by=ease_out(part(t, 2.75, 3.3)))


def loop(turn):
    return scene(ring=1, turn=turn, play=1, base=1, name=1, by=1)


def off(t):
    if t < .75:
        return scene(ring=1 - part(t, .5, .75), play=1 - ease_out(part(t, .35, .65)),
                     base=1 - ease_out(part(t, .35, .65)), name=1 - ease(part(t, 0, .45)),
                     by=1 - ease_out(part(t, 0, .3)))
    k = part(t, .75, 1.7)
    return scene(closed=1 - ease(k), length=lerp(1 / 3, .03, ease_out(k)), orbit=.8 * k * k,
                 fade=1 - part(t, 1.3, 1.7))


def intro_frames():
    return (intro(i / FPS) for i in range(round(INTRO_S * FPS)))


def loop_frames():
    n = round(LOOP_S * FPS)
    return (loop(i / n) for i in range(n))


def off_frames():
    whole = loop(0)
    for i in range(8):                  # it comes out of the black the session leaves
        yield Image.blend(BLACK, whole, ease(i / 8))
    for i in range(round(OFF_S * FPS)):
        yield off(i / FPS)


# ---------------------------------------------------------------- files
def visible_box(im):
    box = im.convert('L').point(lambda v: 255 if v > 1 else 0).getbbox()
    return box or (W // 2, H // 2, W // 2 + 1, H // 2 + 1)


def save(im, name, box):
    im.crop(box).save(THEME / f'{name}.png', optimize=True)


def write_between_marks(path, lines):
    """The generated part of a file, between two lines with "places" in them."""
    text = path.read_text(encoding='utf-8')
    new, n = re.subn(r'(// places: .*\n)(?s:.*?)(.*// end of places\n)', lambda m: m[1] + lines + m[2], text)
    if n != 1:
        sys.exit(f'{path}: no marks')
    path.write_text(new, encoding='utf-8')


def write_images():
    for old in THEME.glob('*.png'):
        old.unlink()
    places = []
    for name, frames in (('intro', intro_frames()), ('off', off_frames())):
        count = 0
        for im in frames:
            box = visible_box(im)
            save(im, f'{name}-{count}', box)
            places.append(f'{name}_x[{count}] = {box[0] - W // 2}; {name}_y[{count}] = {box[1] - H // 2};\n')
            count += 1
        places.append(f'{name}_count = {count};\n')
    whole = loop(0)
    box = visible_box(whole)
    save(whole, 'logo', box)
    logo = box[0] - W // 2, box[1] - H // 2
    # only the frame of the TV and its glow change
    half_w, half_h = HALF_W * BESIDE + 70, HALF_H * BESIDE + 70
    cy = CENTER_Y - 18 * BESIDE
    box = int(LOGO_X - half_w), int(cy - half_h), int(LOGO_X + half_w), int(cy + half_h)
    count = 0
    for im in loop_frames():
        save(im, f'loop-{count}', box)
        count += 1
    turn = box[0] - W // 2, box[1] - H // 2
    places.append(f'logo_x = {logo[0]}; logo_y = {logo[1]};\n')
    places.append(f'loop_x = {turn[0]}; loop_y = {turn[1]}; loop_count = {count};\n')
    write_between_marks(THEME / 'freetvlauncher.script', ''.join(places))
    write_between_marks(SPLASH, f'    readonly property point logoAt: Qt.point({logo[0]}, {logo[1]})\n'
                                f'    readonly property point loopAt: Qt.point({turn[0]}, {turn[1]})\n'
                                f'    readonly property int loopCount: {count}\n')


def write_video(path):
    ffmpeg = subprocess.Popen(['ffmpeg', '-v', 'error', '-y', '-f', 'rawvideo', '-pix_fmt', 'rgb24', '-s', f'{W}x{H}',
                               '-r', str(FPS), '-i', '-', '-c:v', 'libx264', '-crf', '16', '-pix_fmt', 'yuv420p', path],
                              stdin=subprocess.PIPE)
    turns = list(loop_frames())
    for im in [*intro_frames(), *turns, *turns, *off_frames(), *[BLACK] * 12]:
        ffmpeg.stdin.write(im.tobytes())
    ffmpeg.stdin.close()
    sys.exit(ffmpeg.wait())


if __name__ == '__main__':
    if sys.argv[1:2] == ['--video'] and len(sys.argv) == 3:
        write_video(sys.argv[2])
    elif len(sys.argv) == 1:
        write_images()
    else:
        sys.exit(__doc__)
