"""
Video wallpaper: libmpv drawing into an OpenGL widget behind the interface.

Videos come from a remote JSON catalog (a list of {location, title, tags,
url_<quality>}), from assets/wallpapers_video/local_videos.json (same format,
file names allowed as URLs) and from the user's own videos folder.
"""
import json
import locale
import os
import random
import subprocess
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import requests
from PyQt6.QtCore import QByteArray, QObject, Qt, QTimer, pyqtSignal
from PyQt6.QtGui import QOpenGLContext
from PyQt6.QtOpenGLWidgets import QOpenGLWidget

from modules.i18n import tr

try:
    import mpv
except (ImportError, OSError):      # python-mpv or libmpv missing
    mpv = None

DEFAULT_CATALOG_URL = ('https://raw.githubusercontent.com/spocky/'
                       'projectivy-plugin-wallpaper-overflight/main/videos.json')
LOCAL_DIR = Path(__file__).resolve().parent.parent / 'assets' / 'wallpapers_video'
CACHE_FILE = Path(os.environ.get('XDG_CACHE_HOME', Path.home() / '.cache')) / 'FreeTVLauncher' / 'videos.json'
CACHE_SECONDS = 7 * 24 * 3600
VIDEO_EXT = ('.mp4', '.mkv', '.webm', '.mov', '.m4v')
WATCH_MS = 1000
COVER_S = 5
STALL_S = 20
CATALOG_RETRY_S = 60
MAX_FAILURES = 5

# quality -> catalog fields to try, best match first
_SD, _HDR, _UHD, _UHDR = 'url_1080p', 'url_1080p_hdr', 'url_4k', 'url_4k_hdr'
QUALITY_CHAINS = {
    '1080p': (_SD, _HDR, _UHD, _UHDR),
    '1080p_hdr': (_HDR, _SD, _UHDR, _UHD),
    '4k': (_UHD, _UHDR, _SD, _HDR),
    '4k_hdr': (_UHDR, _UHD, _HDR, _SD),
    'auto': (_SD, _UHD, _HDR, _UHDR),
}


def user_videos_dir():
    """<videos folder>/FreeTVLauncher-Fondos, created on demand."""
    try:
        out = subprocess.run(['xdg-user-dir', 'VIDEOS'], capture_output=True, text=True, timeout=2).stdout.strip()
    except (OSError, subprocess.SubprocessError):
        out = ''
    base = Path(out) if out and Path(out) != Path.home() else Path.home() / 'Videos'
    folder = base / 'FreeTVLauncher-Fondos'
    try:
        folder.mkdir(parents=True, exist_ok=True)
    except OSError as e:            # a full or read-only disk
        print(f"[video] {folder}: {e}")
    return folder


def _read_list(path):
    try:
        data = json.loads(path.read_text(encoding='utf-8'))
    except (OSError, ValueError):
        return []
    return [e for e in data if isinstance(e, dict)] if isinstance(data, list) else []


def _own_entries():
    entries = []
    for entry in _read_list(LOCAL_DIR / 'local_videos.json'):
        for field in QUALITY_CHAINS['auto']:
            url = entry.get(field)
            if url and '://' not in url:
                entry[field] = str(LOCAL_DIR / url)     # absolute paths stay as they are
        entries.append(entry)
    try:
        for f in sorted(user_videos_dir().iterdir()):
            if f.is_file() and f.suffix.lower() in VIDEO_EXT:
                title = ' '.join(f.stem.replace('_', ' ').replace('-', ' ').split()).capitalize()
                entries.append({'location': tr('My videos'), 'title': title, _SD: str(f)})
    except OSError as e:
        print(f"[video] own videos: {e}")
    return entries


def _labels(entry):
    return [str(x) for x in [entry.get('location'), *(entry.get('tags') or [])] if x]


def _get_proc_address(_, name):
    context = QOpenGLContext.currentContext()
    return int(context.getProcAddress(QByteArray(name))) if context else 0


class Surface(QOpenGLWidget):
    frame_ready = pyqtSignal()      # emitted from mpv's thread
    failed = pyqtSignal()

    def __init__(self, player, parent):
        super().__init__(parent)
        self.player = player
        self.render = None
        self.frame_ready.connect(self.update)

    def initializeGL(self):
        # an exception here would abort the whole process
        try:
            self._resolver = mpv.MpvGlGetProcAddressFn(_get_proc_address)
            self.render = mpv.MpvRenderContext(self.player, 'opengl',
                                               opengl_init_params={'get_proc_address': self._resolver})
            self.render.update_cb = self.frame_ready.emit
        except Exception as e:
            print(f"[video] OpenGL: {e}")
            self.failed.emit()

    def paintGL(self):
        if self.render:
            ratio = self.devicePixelRatioF()
            self.render.render(flip_y=True, opengl_fbo={
                'fbo': self.defaultFramebufferObject(),
                'w': int(self.width() * ratio), 'h': int(self.height() * ratio)})

    def release(self):
        if self.render:
            self.makeCurrent()
            self.render.free()
            self.render = None
            self.doneCurrent()


class _Signals(QObject):
    catalog_ready = pyqtSignal()


class VideoWallpaper:
    def __init__(self, parent, config_data, background_manager):
        self.parent = parent
        self.background = background_manager
        cfg = config_data.get('video_wallpaper') or {}
        self.enabled = bool(cfg.get('enabled', False))
        self.quality = cfg.get('quality') if cfg.get('quality') in QUALITY_CHAINS else '1080p'
        self.interval_seconds = max(30, int(cfg.get('interval_seconds', 600)))
        self.categories = list(cfg.get('categories') or [])
        self.catalog_url = cfg.get('catalog_url') or DEFAULT_CATALOG_URL
        self.muted = bool(cfg.get('muted', True))
        self.volume = int(cfg.get('volume', 50))
        self.available = mpv is not None
        self.current_entry = None
        self.surface = None
        self.player = None
        self._remote = []
        self._failures = 0
        self._paused = False
        self._signals = _Signals()
        self._signals.catalog_ready.connect(self._on_catalog)
        self._rotation = QTimer(parent)
        self._rotation.timeout.connect(self.next_video)
        self.playing = False        # else a photo is over it
        self._since = 0.0           # when the current video was asked for
        self._watch = QTimer(parent)
        self._watch.timeout.connect(self._check)
        self._load_cache()

    def get_config(self):
        return {'enabled': self.enabled, 'quality': self.quality, 'interval_seconds': self.interval_seconds,
                'categories': self.categories, 'catalog_url': self.catalog_url, 'muted': self.muted,
                'volume': self.volume}

    # ------------------------------------------------------------------ catalog
    @property
    def catalog(self):
        return self._remote + _own_entries()

    def _load_cache(self):
        """Returns True if the cached copy of this catalog is still fresh."""
        try:
            data = json.loads(CACHE_FILE.read_text(encoding='utf-8'))
            if data['url'] != self.catalog_url:
                return False
            self._remote = [e for e in data['entries'] if isinstance(e, dict)]
            return bool(self._remote) and time.time() - data['fetched'] < CACHE_SECONDS
        except (OSError, ValueError, KeyError, TypeError):
            return False

    def fetch_catalog(self, force=False):
        """Blocks on the network: call it from a worker thread."""
        if not force and self._load_cache():
            return True
        try:
            r = requests.get(self.catalog_url, timeout=20)
            r.raise_for_status()
            entries = [e for e in r.json() if isinstance(e, dict)]
            if not entries:
                raise ValueError('no videos in it')
            self._remote = entries
        except (requests.RequestException, OSError, ValueError, TypeError) as e:
            print(f"[video] catalog: {e}")
            return bool(self._remote)
        tmp = CACHE_FILE.with_suffix('.tmp')
        try:
            CACHE_FILE.parent.mkdir(parents=True, exist_ok=True)
            tmp.write_text(json.dumps({'url': self.catalog_url, 'fetched': time.time(),
                                       'entries': entries}), encoding='utf-8')
            os.replace(tmp, CACHE_FILE)
        except OSError as e:                # a full disk: it is asked for again next time
            print(f"[video] catalog cache: {e}")
        return True

    def validate_catalog(self):
        """Drop remote videos that do not answer. Returns (alive, dead). Blocks."""
        def alive(entry):
            url = self._url(entry)
            if not url or '://' not in url:
                return bool(url)
            try:
                return requests.head(url, timeout=5, allow_redirects=True).status_code < 400
            except requests.RequestException:
                return False

        with ThreadPoolExecutor(16) as pool:
            ok = list(pool.map(alive, self._remote))
        dead = ok.count(False)
        self._remote = [e for e, good in zip(self._remote, ok) if good]
        return len(self.catalog), dead

    def set_catalog_url(self, url):
        self.catalog_url = url
        self._remote = []

    def get_available_categories(self):
        return sorted({tag.title() for e in self._remote for tag in e.get('tags') or []})

    def _url(self, entry):
        return next((entry[f] for f in QUALITY_CHAINS[self.quality] if entry.get(f)), None)

    def _choices(self):
        entries = [e for e in self.catalog if self._url(e)]
        wanted = {c.casefold() for c in self.categories}
        if wanted:
            matching = [e for e in entries if wanted & {x.casefold() for x in _labels(e)}]
            entries = matching or entries
        return entries

    def _refresh_in_background(self):
        def work():
            self.fetch_catalog()
            self._signals.catalog_ready.emit()
        threading.Thread(target=work, daemon=True).start()

    def _on_catalog(self):
        if self.enabled and self.player and self.current_entry is None:
            self.next_video()

    # ------------------------------------------------------------------ playback
    def _start(self):
        if self.player:
            return True
        if not self.available:
            return False
        try:
            locale.setlocale(locale.LC_NUMERIC, 'C')       # required by libmpv
            self.player = mpv.MPV(vo='libmpv', hwdec='auto-safe', loop_file='inf', panscan=1.0,
                                  mute=self.muted, volume=self.volume, osc=False, ytdl=False,
                                  input_default_bindings=False)
            self.surface = Surface(self.player, self.parent)
            self.surface.failed.connect(self._on_render_failed, Qt.ConnectionType.QueuedConnection)
            self.resize_to_parent()
            self.surface.lower()
            self.surface.show()
            return True
        except Exception as e:
            print(f"[video] cannot start mpv: {e}")
            self._stop()
            return False

    def _stop(self):
        self._rotation.stop()
        self._watch.stop()
        self.playing = False
        if self.surface:
            self.surface.release()
            self.surface.hide()
            self.surface.deleteLater()
            self.surface = None
        if self.player:
            self.player.terminate()
            self.player = None
        self.current_entry = None

    def _on_render_failed(self):
        self.available = False
        self.toggle_enabled(False)

    def toggle_enabled(self, enabled):
        """Returns False if the video could not be started."""
        if not enabled:
            self.enabled = False
            self._stop()
            self.background.resume_after_video()
            return True
        if not self._start():
            self.enabled = False
            return False
        self.enabled = True
        self._failures = 0
        self._since = time.monotonic()
        self.background.cover_video()       # until there is something to see
        self._refresh_in_background()
        if self._choices():
            self.next_video()
        if not self._paused:
            self._run_timers()
        return True

    def _run_timers(self):
        self._rotation.start(self.interval_seconds * 1000)
        self._watch.start(WATCH_MS)

    def next_video(self):
        if not (self.enabled and self.player):
            return
        choices = self._choices()
        if len(choices) > 1:
            choices = [e for e in choices if e != self.current_entry]
        if not choices:
            return
        self.current_entry = random.choice(choices)
        self.player.play(self._url(self.current_entry))
        self.player.pause = self._paused
        self._since = time.monotonic()
        self.background.on_change and self.background.on_change()

    def _check(self):
        """A photo covers the video while there is none to see. One that does not
        start, or that ends (no network): try another, give up after a few."""
        if not self.player:
            return
        waited = time.monotonic() - self._since
        if self.player.time_pos is not None:
            self._failures = 0
            if not self.playing:
                self.playing = True
                self.background.suspend_for_video()
            return
        if self.playing and (waited > COVER_S or (waited > 1.5 and self.player.idle_active)):
            self.playing = False
            self.background.cover_video()
        if self.current_entry is None:
            if waited > CATALOG_RETRY_S:
                self._since = time.monotonic()
                self._refresh_in_background()
        elif waited > STALL_S and self._failures < MAX_FAILURES:
            self._failures += 1
            if self._failures < MAX_FAILURES:
                self.next_video()

    def pause_for_app_focus(self):
        self._paused = True
        if self.player:
            self.player.pause = True
            self._rotation.stop()
            self._watch.stop()

    def resume_from_app_focus(self):
        self._paused = False
        if self.player and self.enabled:
            self.player.pause = False
            self._since, self._failures = time.monotonic(), 0
            self._run_timers()

    def resize_to_parent(self):
        if self.surface:
            self.surface.setGeometry(self.parent.rect())

    def set_interval(self, seconds):
        self.interval_seconds = max(30, int(seconds))
        if self._rotation.isActive():
            self._rotation.start(self.interval_seconds * 1000)

    def set_quality(self, quality):
        if quality in QUALITY_CHAINS:
            self.quality = quality
            self.next_video()

    def set_categories(self, categories):
        self.categories = list(categories)

    def set_muted(self, muted):
        self.muted = bool(muted)
        if self.player:
            self.player.mute = self.muted

    def cleanup(self):
        self._stop()
