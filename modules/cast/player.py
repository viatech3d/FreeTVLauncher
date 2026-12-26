"""
The screen that plays what phones send by address: videos, music and photos.

libmpv draws into an OpenGL widget, as the video wallpaper does, but with a player
of its own. It is made when the first thing arrives and kept, idle, for the next
ones.
"""
import ctypes
import locale

from PyQt6.QtCore import QRectF, Qt, QTimer, pyqtSignal
from PyQt6.QtGui import QColor, QFont, QLinearGradient, QPainter
from PyQt6.QtWidgets import QWidget

from modules.atv import theme
from modules.atv.theme import draw_icon, font, with_alpha
from modules.video import Surface, mpv

JUMP_S = 10
BAR_MS = 3500
TICK_MS = 500
NEXT_MS = 1500              # for the phone to send the next one of its list
TRIM_MS = 2000
BACK_KEYS = (Qt.Key.Key_Escape, Qt.Key.Key_Back, Qt.Key.Key_Backspace, Qt.Key.Key_MediaStop)
PAUSE_KEYS = (Qt.Key.Key_Return, Qt.Key.Key_Enter, Qt.Key.Key_Select, Qt.Key.Key_Space,
              Qt.Key.Key_MediaTogglePlayPause, Qt.Key.Key_MediaPlay, Qt.Key.Key_MediaPause)
OPTIONS = {
    'vo': 'libmpv', 'hwdec': 'auto-safe', 'osc': False, 'ytdl': False, 'load_scripts': False,
    'input_default_bindings': False, 'input_vo_keyboard': False, 'idle': True, 'keep_open': False,
    'demuxer_max_bytes': '64MiB', 'demuxer_max_back_bytes': '16MiB',
    'image_display_duration': 'inf', 'audio_client_name': 'FreeTVLauncher', 'network_timeout': 20,
    # a list that comes from the network must not open files of this computer
    'load_unsafe_playlists': False, 'audio_file_auto': False, 'sub_auto': False,
}


def available():
    return mpv is not None


def _give_back_memory():
    """What the video used: the C library would keep hundreds of megabytes for later."""
    try:
        ctypes.CDLL(None).malloc_trim(0)
    except (OSError, AttributeError):       # not glibc
        pass


def clock(seconds):
    s = max(0, int(seconds or 0))
    return f'{s // 3600}:{s // 60 % 60:02}:{s % 60:02}' if s >= 3600 else f'{s // 60}:{s % 60:02}'


class _Bar(QWidget):
    """Title, position and what it is doing, over the picture."""

    def __init__(self, player):
        super().__init__(player)
        self.player = player
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)

    def paintEvent(self, ev):
        pl = self.player
        s, w, h = pl.s, self.width(), self.height()
        p = QPainter(self)
        p.setRenderHints(QPainter.RenderHint.Antialiasing | QPainter.RenderHint.TextAntialiasing)
        shade = QLinearGradient(0, 0, 0, h)
        shade.setColorAt(0, QColor(0, 0, 0, 0))
        shade.setColorAt(1, QColor(0, 0, 0, 220))
        p.fillRect(self.rect(), shade)
        x, right = s(80), w - s(80)
        p.setPen(theme.TEXT)
        p.setFont(font(s(34), QFont.Weight.Medium))
        left = Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter
        p.drawText(QRectF(x, h - s(200), right - x, s(48)), left,
                   p.fontMetrics().elidedText(pl.title, Qt.TextElideMode.ElideRight, right - x))
        p.setPen(theme.TEXT_2)
        p.setFont(font(s(22)))
        if pl.artist:
            p.drawText(QRectF(x, h - s(152), right - x, s(32)), left,
                       p.fontMetrics().elidedText(pl.artist, Qt.TextElideMode.ElideRight, right - x))
        if pl.kind != 'image':
            y = h - s(72)
            draw_icon(p, 'play' if pl.paused else 'pause', QRectF(x, y - s(22), s(44), s(44)), theme.TEXT, px=s(44))
            p.setPen(theme.TEXT_2)
            p.drawText(QRectF(x + s(60), y - s(20), s(130), s(40)), left, clock(pl.position))
            if pl.duration:
                p.drawText(QRectF(right - s(130), y - s(20), s(130), s(40)),
                           Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter, clock(pl.duration))
                line = QRectF(x + s(200), y - s(3), right - x - s(340), s(6))
                p.setPen(Qt.PenStyle.NoPen)
                p.setBrush(with_alpha(theme.TEXT, 0.25))
                p.drawRoundedRect(line, s(3), s(3))
                done = QRectF(line)
                done.setWidth(line.width() * min(1.0, pl.position / pl.duration))
                p.setBrush(theme.ACCENT)
                p.drawRoundedRect(done, s(3), s(3))
        p.end()


class Player(QWidget):
    closed = pyqtSignal()
    changed = pyqtSignal()              # state, position or duration
    failed = pyqtSignal()
    _told = pyqtSignal(int, str, int)   # from mpv's thread: which file, how it ended, which one of its list

    def __init__(self, parent, scale):
        super().__init__(parent)
        self.s = scale
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setAutoFillBackground(True)
        pal = self.palette()
        pal.setColor(self.backgroundRole(), QColor('black'))
        self.setPalette(pal)
        self.mpv = self.surface = None
        self.bar = _Bar(self)
        self._number = 0                # of the file being played
        self._clear()
        self._told.connect(self._on_end, Qt.ConnectionType.QueuedConnection)
        self._tick = QTimer(self)
        self._tick.setInterval(TICK_MS)
        self._tick.timeout.connect(self._read)
        self._hide_bar = QTimer(self)
        self._hide_bar.setSingleShot(True)
        self._hide_bar.timeout.connect(self._bar_off)
        self._leave = QTimer(self)
        self._leave.setSingleShot(True)
        self._leave.timeout.connect(self.close)
        self.hide()

    def _clear(self):
        self.title = self.artist = self.kind = ''
        self.state = 'stopped'          # stopped | loading | playing | paused
        self.position = self.duration = 0.0
        self.paused = False
        self._seen = {}
        self._loaded = False
        self._start_at = None           # a jump asked for before it was loaded

    @property
    def playing(self):
        """Somebody is watching or listening: not the moment to sleep."""
        return self.state in ('loading', 'playing') and self.kind != 'image'

    # ------------------------------------------------------------ orders
    def open(self, url, title='', artist='', kind=''):
        """Play an address. False if there is no way to play anything."""
        self._leave.stop()
        if not self.mpv and not self._start():
            return False
        self._clear()
        self._number += 1
        self.title, self.artist, self.kind, self.state = title, artist, kind, 'loading'
        self.setGeometry(self.parentWidget().rect())
        self.resizeEvent(None)
        self.show()
        self.raise_()
        self.setFocus()
        self.mpv.pause = False
        self.mpv.command('loadfile', url, 'replace')
        self._tick.start()
        self.show_bar()
        self.changed.emit()
        return True

    def set_paused(self, paused):
        if self.mpv and self.state != 'stopped':
            self.mpv.pause = paused
            self._seen['pause'] = paused
            self._read()
            self.show_bar()

    def seek(self, position):
        if self.mpv and self.state != 'stopped' and self.kind != 'image':
            if self.state == 'loading' and not self._loaded:
                self._start_at = position
                return
            limit = max(0.0, self.duration - 1) if self.duration else position
            self.position = max(0.0, min(position, limit))
            self._seen['time-pos'] = self.position
            try:
                self.mpv.command('seek', self.position, 'absolute')
            except Exception as e:          # live: it has no other position
                print(f'[cast] seek: {e}')
            self.show_bar()
            self.changed.emit()

    def close(self):
        if self.isHidden():
            return
        for timer in (self._tick, self._hide_bar, self._leave):
            timer.stop()
        self._number += 1
        self.mpv.command('stop')
        QTimer.singleShot(TRIM_MS, _give_back_memory)
        self._clear()
        self.hide()
        self.changed.emit()
        self.closed.emit()

    # ------------------------------------------------------------ mpv
    def _start(self):
        if not available():
            return False
        try:
            locale.setlocale(locale.LC_NUMERIC, 'C')        # required by libmpv
            self.mpv = mpv.MPV(**OPTIONS)
            for name in ('time-pos', 'duration', 'pause', 'paused-for-cache', 'video-format', 'media-title',
                         'core-idle'):
                self.mpv.observe_property(name, self._observed)

            @self.mpv.event_callback('end-file')
            def ended(event):
                data = event.as_dict()
                reason = data.get('reason', b'')
                self._told.emit(self._number, reason.decode() if isinstance(reason, bytes) else str(reason),
                                data.get('playlist_entry_id') or 0)

            @self.mpv.event_callback('file-loaded')
            def loaded(_):
                self._told.emit(self._number, 'loaded', 0)
            self.surface = Surface(self.mpv, self)
            self.surface.setGeometry(self.rect())
            self.surface.lower()
            self.surface.show()
            return True
        except Exception as e:
            print(f'[cast] cannot start mpv: {e}')
            self._stop()
            return False

    def _stop(self):
        if self.surface:
            self.surface.release()
            self.surface.hide()
            self.surface.deleteLater()
            self.surface = None
        if self.mpv:
            self.mpv.terminate()
            self.mpv = None

    def _observed(self, name, value):
        self._seen[name] = value        # in mpv's thread; read by the timer

    def _read(self):
        if self.state == 'stopped':
            return
        seen = self._seen
        self.position = float(seen.get('time-pos') or self._start_at or 0.0)
        self.duration = float(seen.get('duration') or 0.0)
        self.paused = bool(seen.get('pause'))
        # the last picture of the one before would stay behind the music
        picture = bool(seen.get('video-format')) or self.state == 'loading'
        if self.surface and self.surface.isHidden() == picture:
            self.surface.setVisible(picture)
            self.bar.raise_()
        if not self.title and seen.get('media-title'):
            self.title = str(seen['media-title'])
        started = seen.get('time-pos') is not None or not seen.get('core-idle', True)
        state = ('loading' if not started or seen.get('paused-for-cache') else 'paused' if self.paused else 'playing')
        if state != self.state:
            self.state = state
            self.show_bar()
        if not self.kind and state != 'loading':
            self.kind = 'video' if seen.get('video-format') else 'audio'
        self.bar.update()
        self.changed.emit()

    def _on_end(self, number, reason, entry=0):
        if number != self._number or reason not in ('eof', 'error', 'loaded'):
            return                      # of the one before, or asked for
        if reason == 'loaded':
            # what is the same as in the one before is not told again
            for name in ('duration', 'video-format', 'media-title'):
                self._seen[name] = getattr(self.mpv, name.replace('-', '_'))
            if not self.kind and any(t.get('image') and t.get('selected') and not t.get('albumart')
                                     for t in self.mpv.track_list):
                self.kind = 'image'
            self._loaded = True
            self._read()
            if self._start_at is not None:
                start, self._start_at = self._start_at, None
                self.seek(start)
            return
        if entry:
            entries = [e.get('id') for e in self.mpv.playlist]
            if entry not in entries or entry != entries[-1]:
                return                  # of the one before, or a list with more to play
        if reason == 'error':
            print('[cast] it cannot be played')
            self.failed.emit()
        self._tick.stop()
        self.state, self.position = 'stopped', 0.0
        self.changed.emit()
        self._leave.start(NEXT_MS)

    # ------------------------------------------------------------ screen
    def paintEvent(self, ev):
        if self.surface and self.surface.isHidden():
            p = QPainter(self)
            size = self.s(200)
            draw_icon(p, 'music', QRectF((self.width() - size) / 2, (self.height() - size) / 2 - self.s(60), size, size),
                      theme.TEXT_3, px=size)
            p.end()

    def show_bar(self):
        self.bar.setVisible(True)
        self.bar.raise_()
        self.bar.update()
        self._hide_bar.start(BAR_MS)

    def _bar_off(self):
        # music has nothing else to show; paused, it tells so
        if self.kind == 'audio' or self.state in ('paused', 'loading'):
            return
        self.bar.hide()

    def resizeEvent(self, ev):
        h = self.s(320)
        self.bar.setGeometry(0, self.height() - h, self.width(), h)
        if self.surface:
            self.surface.setGeometry(self.rect())

    def keyPressEvent(self, ev):
        key = ev.key()
        if key in BACK_KEYS:
            self.close()
        elif key in PAUSE_KEYS:
            if not ev.isAutoRepeat():
                self.set_paused(not self.paused if key != Qt.Key.Key_MediaPause else True)
        elif self.state == 'loading':
            self.show_bar()             # jumps would pile up
        elif key in (Qt.Key.Key_Left, Qt.Key.Key_MediaPrevious):
            self.seek(self.position - JUMP_S)
        elif key in (Qt.Key.Key_Right, Qt.Key.Key_MediaNext):
            self.seek(self.position + JUMP_S)
        else:
            self.show_bar()
