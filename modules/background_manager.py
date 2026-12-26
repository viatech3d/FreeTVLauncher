"""
background_manager.py

Single owner of the launcher wallpaper. Modes:

    solid      plain theme colour (cheapest)
    image      one static photo
    slideshow  photo carousel from folders (order, interval, transition,
               optional Ken Burns motion)
    ambient    Android TV / Google TV style: Ken Burns pan & zoom, long
               cross-fades, portrait photos paired / on a blurred backdrop,
               caption with title · album
    video      the mpv video wallpaper (VideoWallpaperManager)

The screensaver ("modo ambiente" of the launcher, entered after N minutes
of inactivity) can use its own wallpaper source and its own, usually faster,
photo interval, like Google TV's ambient mode settings.

Config (launcher_apps.json):

    "wallpaper":   {"mode": "ambient", "image": "...", "folders": [...],
                    "order": "shuffle", "interval_s": 300,
                    "transition": "crossfade", "kenburns": false,
                    "show_caption": true, "renderer": "gl"},
    "screensaver": {"source": "same", "interval_s": 30}

Legacy keys ("background", "auto_change_wallpaper", "wallpaper_interval",
"video_wallpaper.enabled") are migrated on load and still written, so an
older version of the launcher keeps working with the same file.
"""

import os
from pathlib import Path

from PyQt6.QtCore import QTimer
from PyQt6.QtWidgets import QApplication

from modules.atv import system_settings as sysset
from modules.i18n import tr
from modules.slideshow import Playlist, create_slideshow, scan_folders, SlideshowGL, set_captions
from modules.online_photos import OnlinePhotoFeed, SOURCES as ONLINE_SOURCES, DEFAULT_SOURCES

MODES = ('solid', 'image', 'slideshow', 'ambient', 'video')
MODE_LABELS = {
    'solid': tr('Solid color'),
    'image': tr('Photo'),
    'slideshow': tr('Photo carousel'),
    'ambient': tr('Ambient mode'),
    'video': tr('Video'),
}
MODE_DESCRIPTIONS = {
    'solid': tr('Plain dark background'),
    'image': tr('A single image'),
    'slideshow': tr('Photos from your folders'),
    'ambient': tr('Online photos and art'),
    'video': tr('Full-screen aerial videos'),
}
SCREENSAVER_SOURCES = ('same', 'ambient', 'slideshow', 'image', 'video', 'solid')
TRANSITIONS = {'crossfade': tr('Fade'), 'slide': tr('Slide'), 'none': tr('Cut')}
PHOTO_MODES = ('image', 'slideshow', 'ambient')
PHOTO_ORIGINS = {
    'online': tr('Internet'),
    'folders': tr('My folders'),
    'both': tr('Internet and my folders'),
}
ONLINE_REFRESH_MS = 3 * 3600 * 1000
OFFLINE_RETRY_MS = 120 * 1000      # no photo yet and no network
SLOW_SCAN_MS = 2000


class BackgroundManager:
    """Coordinates the photo slideshow widget and the video wallpaper."""

    def __init__(self, parent, config_data, assets_dir):
        self.parent = parent
        self.assets_dir = Path(assets_dir)
        self.wallpaper_folder = self.assets_dir / 'wallpapers'
        self.wallpaper_folder.mkdir(parents=True, exist_ok=True)

        self.video = None              # VideoWallpaperManager, see attach_video()
        self.widget = None             # slideshow widget, created in initialize()
        self.active_mode = None        # mode currently on screen
        self.in_screensaver = False
        self.on_change = None          # callable, e.g. repaint the home caption
        self._switching = False
        self._paused = False
        self._playlist_key = None
        self._scan = 0                 # the search for photos that counts
        self._gl_checked = False
        self.feed = None               # OnlinePhotoFeed, created in initialize()
        self._waiting_online = False   # showing a fallback until the first downloads
        self._refresh_timer = None
        self.load_config(config_data or {})

    # ================================================================== config
    def load_config(self, cfg):
        w = dict(cfg.get('wallpaper') or {})
        legacy_ms = cfg.get('wallpaper_interval')
        if 'mode' not in w:            # migrate the pre-2.2 keys
            if (cfg.get('video_wallpaper') or {}).get('enabled'):
                w['mode'] = 'video'
            elif cfg.get('auto_change_wallpaper'):
                w['mode'] = 'slideshow'
            else:
                w['mode'] = 'image'
        self.mode = w.get('mode') if w.get('mode') in MODES else 'image'
        self.image = str(w.get('image', cfg.get('background', '')) or '')
        folders = w.get('folders')
        self.folders = [str(f) for f in folders] if isinstance(folders, list) and folders else [str(self.wallpaper_folder)]
        self.order = w.get('order') if w.get('order') in ('shuffle', 'sequential') else 'shuffle'
        default_interval = int(legacy_ms) // 1000 if isinstance(legacy_ms, (int, float)) and legacy_ms > 0 else 300
        self.interval_s = max(5, int(w.get('interval_s', default_interval) or default_interval))
        self.transition = w.get('transition') if w.get('transition') in TRANSITIONS else 'crossfade'
        self.kenburns = bool(w.get('kenburns', False))
        self.show_caption = bool(w.get('show_caption', True))
        self.renderer = w.get('renderer', 'gl')
        self.ambient_origin = w.get('ambient_origin') if w.get('ambient_origin') in PHOTO_ORIGINS else 'online'
        self.slideshow_origin = w.get('slideshow_origin') if w.get('slideshow_origin') in PHOTO_ORIGINS else 'folders'
        srcs = w.get('online_sources')
        self.online_sources = [x for x in srcs if x in ONLINE_SOURCES] if isinstance(srcs, list) else list(DEFAULT_SOURCES)
        s = dict(cfg.get('screensaver') or {})
        self.ss_source = s.get('source') if s.get('source') in SCREENSAVER_SOURCES else 'same'
        self.ss_interval_s = max(5, int(s.get('interval_s', 30) or 30))

    def get_config(self):
        return {
            'wallpaper': {
                'mode': self.mode, 'image': self.image, 'folders': list(self.folders),
                'order': self.order, 'interval_s': self.interval_s, 'transition': self.transition,
                'kenburns': self.kenburns, 'show_caption': self.show_caption, 'renderer': self.renderer,
                'ambient_origin': self.ambient_origin, 'slideshow_origin': self.slideshow_origin,
                'online_sources': list(self.online_sources),
            },
            'screensaver': {'source': self.ss_source, 'interval_s': self.ss_interval_s},
            # legacy keys, for older versions reading the same file
            'background': self.image,
            'auto_change_wallpaper': self.mode in ('slideshow', 'ambient'),
            'wallpaper_interval': self.interval_s * 1000,
        }

    # ================================================================== setup
    def attach_video(self, video_manager):
        self.video = video_manager
        video_manager.enabled = (self.mode == 'video')

    def initialize(self, overlay=None):
        """Creates the slideshow layer (below every other child of the
        window) and shows the photo modes. The video mode starts in
        start_deferred(), once the window is visible."""
        self._create_widget(self.renderer)
        self.resize_to_parent()
        self.widget.lower()
        self.widget.hide()
        g = QApplication.primaryScreen().geometry()
        self.feed = OnlinePhotoFeed(screen_size=(g.width(), g.height()))
        set_captions(self.feed.captions())
        self.feed.updated.connect(self._on_feed_updated)
        self._refresh_timer = QTimer(self.widget.parent())
        self._refresh_timer.timeout.connect(self._refresh_online)
        self._refresh_timer.start(ONLINE_REFRESH_MS)
        QTimer.singleShot(4000, self._refresh_online)
        if self.mode != 'video':
            self._apply(self.mode)

    def _create_widget(self, renderer):
        self.widget = create_slideshow(self.parent, renderer)
        self.widget.on_change = self._notify
        self.widget.fallback = self._bundled_image()

    def start_deferred(self):
        """Called by main() after show(): starts the video wallpaper."""
        if self._effective_mode() == 'video':
            self._apply('video')

    def resize_to_parent(self):
        if self.widget is not None:
            r = self.parent.rect()
            if r.width() < 50:
                r = QApplication.primaryScreen().geometry()
            self.widget.setGeometry(0, 0, r.width(), r.height())
        if self.video:
            self.video.resize_to_parent()

    # ================================================================== applying a mode
    def _effective_mode(self):
        if self.in_screensaver and self.ss_source != 'same':
            return self.ss_source
        return self.mode

    def _interval_ms(self):
        return (self.ss_interval_s if self.in_screensaver else self.interval_s) * 1000

    def _photo_params(self, mode):
        if mode == 'ambient':
            return {'interval_ms': self._interval_ms(), 'transition': 'crossfade', 'trans_ms': 2500,
                    'kenburns': True, 'pair': True}
        return {'interval_ms': self._interval_ms(), 'transition': self.transition,
                'trans_ms': 900 if self.transition == 'slide' else 1200,
                'kenburns': self.kenburns, 'pair': False}

    def default_image(self):
        # not looked for here, its disk may not answer: the widget has a fallback
        return self.image or self._bundled_image()

    def _bundled_image(self):
        d = self.wallpaper_folder / 'default.jpg'
        if d.is_file():
            return str(d)
        photos = scan_folders([self.wallpaper_folder], limit=1)
        return photos[0] if photos else None

    def _stop_video(self):
        if self.video and self.video.enabled:
            self._switching = True
            try:
                self.video.toggle_enabled(False)
            finally:
                self._switching = False

    def _apply(self, mode):
        """Puts `mode` on screen. Returns False if it could not be shown
        (video without mpv); a photo is shown instead in that case."""
        self.active_mode = mode
        self._scan += 1
        w = self.widget
        if mode == 'video':
            if self.video is None:
                return self._fallback_photo()
            if not (self.video.enabled and self.video.player):      # attach_video() only marks it
                if not self.video.toggle_enabled(True):
                    return self._fallback_photo()
            elif self.video.playing:
                self.suspend_for_video()
            else:
                self.cover_video()
            self._notify()
            return True

        self._stop_video()
        if w is None:
            return True
        if mode == 'solid':
            w.stop()
            w.hide()
            self._notify()
            return True
        w.show()
        w.lower()
        self._schedule_gl_check()
        if self._paused:
            w.pause()
        if mode == 'image':
            self._playlist_key = None
            w.show_static(self.default_image())
            return True
        folders = self._photo_folders(mode)
        self._waiting_online = False
        self._playlist_key = (tuple(folders), self.order)
        online = self._uses_online(mode)
        if online:
            self._refresh_online()
        scan, local, order = self._scan, list(self.folders), self.order

        def find():
            playlist = Playlist(folders, order)
            if len(playlist) or not online:
                return playlist, False
            # no photo downloaded yet (first run / offline): local photos meanwhile
            return Playlist(local, order), True

        def found(answer):
            if scan != self._scan:
                return
            self._scan += 1
            playlist, self._waiting_online = answer
            if len(playlist) == 0:
                print(f"[wallpaper] no photos in {folders}, showing the default image")
                self._playlist_key = None
                self.widget.show_static(self.default_image())
                return
            self.widget.start_playlist(playlist, **self._photo_params(mode))

        def slow():
            if scan == self._scan and self.widget.cur is None:
                self.widget.show_static(self._bundled_image())
        sysset._bg(find, found)         # a network folder may take long
        QTimer.singleShot(SLOW_SCAN_MS, slow)
        return True

    # ------------------------------------------------------------------ photo origin (Internet / folders)
    def origin(self, mode=None):
        mode = mode or self.mode
        return self.ambient_origin if mode == 'ambient' else self.slideshow_origin

    def _uses_online(self, mode):
        return mode in ('slideshow', 'ambient') and self.origin(mode) in ('online', 'both') and bool(self.online_sources)

    def _photo_folders(self, mode):
        origin = self.origin(mode)
        folders = []
        if origin in ('online', 'both') and self.feed is not None:
            folders += self.feed.source_dirs(self.online_sources)
        if origin in ('folders', 'both'):
            folders += list(self.folders)
        return folders

    def _refresh_online(self, force=False):
        if self.feed is None or not self.online_sources:
            return
        modes = {self.mode, self.ss_source if self.ss_source != 'same' else self.mode}
        if force or any(self._uses_online(m) for m in modes):
            self.feed.refresh(self.online_sources, force=force)

    def _on_feed_updated(self, n):
        set_captions(self.feed.captions())
        if (self._waiting_online and self._uses_online(self.active_mode)
                and self.feed.count(self.online_sources) > 0):
            self._apply(self.active_mode)
        elif self._waiting_online and self.feed.offline and not n:
            QTimer.singleShot(OFFLINE_RETRY_MS, self._refresh_online)
        self._notify()

    def _schedule_gl_check(self):
        if not self._gl_checked and SlideshowGL is not None and isinstance(self.widget, SlideshowGL):
            QTimer.singleShot(1500, self._check_gl)

    def _check_gl(self):
        """A QOpenGLWidget without a working GL context stays black: switch
        to the raster widget (checked once, the first time it is shown)."""
        w = self.widget
        if self._gl_checked or w is None or not isinstance(w, SlideshowGL) or not w.isVisible():
            return
        self._gl_checked = True
        # isValid() can be True on platforms where the widget still has no
        # framebuffer to render into ("No fbo"): check the FBO as well.
        if w.isValid() and w.defaultFramebufferObject() != 0:
            return
        print("[wallpaper] OpenGL not available for the photo wallpaper, using the raster renderer")
        w.stop()
        w.hide()
        w.on_change = None
        w.deleteLater()
        self._create_widget('raster')
        self.resize_to_parent()
        self.widget.lower()
        self.widget.hide()
        if self.active_mode in PHOTO_MODES or (self.active_mode == 'video' and not (self.video and self.video.playing)):
            self._apply(self.active_mode)

    def _fallback_photo(self):
        if self.widget is not None:
            self.widget.show()
            self.widget.lower()
            self._schedule_gl_check()
            self.widget.show_static(self.default_image())
        self._notify()
        return False

    def _notify(self):
        if self.on_change:
            try:
                self.on_change()
            except Exception:
                pass

    def _reconfigure(self):
        """Settings changed: update what is on screen."""
        if self.active_mode in ('slideshow', 'ambient') and self.widget is not None:
            if self._waiting_online or self._playlist_key != (tuple(self._photo_folders(self.active_mode)), self.order):
                self._apply(self.active_mode)
            else:
                self.widget.configure(**self._photo_params(self.active_mode))

    # ================================================================== public API (settings)
    def set_mode(self, mode):
        if mode not in MODES:
            return False
        self.mode = mode
        return self._apply(self._effective_mode())

    def set_image(self, path):
        self.image = str(path or '')
        if self.active_mode == 'image' and self.widget is not None:
            self.widget.show_static(self.default_image())

    def set_folders(self, folders):
        self.folders = [str(f) for f in folders if str(f).strip()] or [str(self.wallpaper_folder)]
        self._reconfigure()

    def set_order(self, order):
        if order in ('shuffle', 'sequential'):
            self.order = order
            self._reconfigure()

    def set_interval(self, seconds):
        self.interval_s = max(5, int(seconds))
        self._reconfigure()

    def set_transition(self, transition):
        if transition in TRANSITIONS:
            self.transition = transition
            self._reconfigure()

    def set_kenburns(self, on):
        self.kenburns = bool(on)
        if self.active_mode == 'slideshow':
            self._apply('slideshow')    # the canvas size changes with the motion

    def set_show_caption(self, on):
        self.show_caption = bool(on)
        self._notify()

    def set_screensaver_source(self, source):
        if source in SCREENSAVER_SOURCES:
            self.ss_source = source

    def set_screensaver_interval(self, seconds):
        self.ss_interval_s = max(5, int(seconds))
        if self.in_screensaver:
            self._reconfigure()

    def next_photo(self):
        if self.widget is not None and self.active_mode in ('slideshow', 'ambient'):
            self.widget.next_now()

    def photo_count(self, mode=None):
        return len(scan_folders(self._photo_folders(mode or self.mode)))

    def set_origin(self, mode, origin):
        if origin not in PHOTO_ORIGINS:
            return
        if mode == 'ambient':
            self.ambient_origin = origin
        else:
            self.slideshow_origin = origin
        self._reconfigure()
        self._refresh_online()

    def set_online_sources(self, sources):
        self.online_sources = [x for x in sources if x in ONLINE_SOURCES]
        self._reconfigure()
        self._refresh_online()

    def refresh_online_now(self):
        if self.feed is not None:
            return self.feed.refresh(self.online_sources, force=True)
        return False

    def clear_online_cache(self):
        if self.feed is not None:
            self.feed.clear()
            self._playlist_key = None      # what it was showing is gone
            self._reconfigure()

    def candidate_folders(self):
        """Folders offered in the settings: the configured ones plus the
        usual picture folders that exist."""
        home = Path.home()
        cands = [self.wallpaper_folder, home / 'Imágenes', home / 'Pictures', home / 'Imágenes' / 'Fondos',
                 home / 'Pictures' / 'Wallpapers', home / 'FreeTVLauncher-Art',
                 Path(os.environ.get('XDG_CONFIG_HOME', home / '.config')) / 'FreeTVLauncher' / 'wallpapers']
        out = []
        for f in list(self.folders) + [str(c) for c in cands]:
            if f not in out and (f in self.folders or os.path.isdir(f)):
                out.append(f)
        return out

    def caption(self):
        """Caption of the photo on screen (None for video / solid)."""
        if self.active_mode == 'video' and self.video and self.video.enabled and not self.video.playing:
            return ''               # the photo that stands in for the video
        if self.active_mode not in ('slideshow', 'ambient') or self.widget is None:
            return None
        if not self.show_caption:
            return ''
        return self.widget.current_caption()

    def summary(self):
        return MODE_LABELS.get(self.mode, self.mode)

    # ================================================================== screensaver / app focus
    def on_ambient(self, on):
        """The launcher screensaver started/stopped."""
        if on == self.in_screensaver:
            return
        self.in_screensaver = on
        target = self._effective_mode()
        if target != self.active_mode:
            self._apply(target)
        else:
            self._reconfigure()

    def pause_for_app_focus(self):
        self._paused = True
        if self.widget is not None:
            self.widget.pause()
        if self.video:
            self.video.pause_for_app_focus()

    def resume_from_app_focus(self):
        self._paused = False
        if self.widget is not None:
            self.widget.resume()
        if self.video:
            self.video.resume_from_app_focus()

    # ================================================================== called by VideoWallpaperManager
    def suspend_for_video(self):
        """The video wallpaper started playing: hide the photo layer."""
        if self.widget is not None:
            self.widget.stop()
            self.widget.hide()
        self._notify()

    def cover_video(self):
        """There is no video to show (loading, no network...): a photo over it."""
        self._fallback_photo()
        if self.video.surface is not None:
            self.video.surface.lower()

    def resume_after_video(self):
        """The video wallpaper was switched off. When we did it ourselves
        (_stop_video) the next mode is applied by _apply()."""
        if self._switching:
            return
        if self.mode == 'video':
            self.mode = 'image'
        self._apply(self._effective_mode())

    # ================================================================== legacy helpers
    def update_background(self, fade=False):
        if self.widget is not None and self.active_mode is not None:
            self._apply(self.active_mode)

    def cleanup(self):
        self._scan += 1
        if self.widget is not None:
            self.widget.stop()
