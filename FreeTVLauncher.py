"""
FreeTVLauncher — Android TV / Google TV style launcher for a living-room PC.

The UI lives in modules/atv/ (home screen, settings side panel, search,
overlays, gamepad, YouTube rows, services). This file wires it to the
launcher services that make the kiosk work: config, app launching +
process tracking, coming back to the panel, video/static wallpaper, power
actions, sleep timer, parental control and key remapping.
"""
import sys
import json
import re
import shlex
import shutil
import subprocess
import platform
import os
import threading
import time
import traceback
from pathlib import Path

from PyQt6.QtWidgets import QApplication, QMainWindow, QWidget
from PyQt6.QtCore import Qt, QTimer, QEvent, QObject, QThread, pyqtSignal, QProcess
from PyQt6.QtGui import QIcon, QImage, QKeyEvent, QPalette, QCursor
import psutil

if getattr(sys, 'frozen', False):
    BASE_DIR = Path(sys.executable).parent
else:
    BASE_DIR = Path(__file__).resolve().parent
os.chdir(BASE_DIR)
ASSETS_DIR = os.path.join(BASE_DIR, 'assets')

from modules.i18n import tr
from modules import updater
from modules import builtin_key
from modules import store
from modules import app_window
from modules import running
from modules import keysend
from modules.notices import Notices
from modules import kiosk
from modules.atv import glyphs
from modules.games import controllers
from modules.games import launch as game_launch, match as game_match
from modules.games import health as game_health
from modules.games import identify, playtime, states as game_states
from modules.games.covers import Covers as GameCovers
from modules.games.library import Library as GameLibrary
from modules.games.store import Store as GamesStore
from modules.games import detect, paths as game_paths
from modules.atv import games_look
from modules.games.emulators import EMULATORS as GAME_EMULATORS
from modules import window
from modules.sounds import Sounds
from modules.keys import KeyMap
from modules.background_manager import BackgroundManager
from modules.video import VideoWallpaper
from modules.weather import Weather
from modules.covers import CoverSource
from modules.parental import ParentalControl
from modules.system_osd import ShellOsdSwitch, VolumeOsdSwitch
from modules.auto_sleep import AutoSleep, DEFAULT as AUTO_SLEEP_DEFAULT
from modules.cursor import CursorHider
from modules.cast import dial, dlna, receiver as cast
from modules.cast.player import Player

from modules.atv import theme
from modules.atv.art import ArtCache, ART_DIR
from modules.atv.home import HomeScreen
from modules.atv.panel import SidePanel, TextInput
from modules.atv.search import SearchScreen
from modules.atv.toast import Toast
from modules.atv.overlays import LaunchSplash, VolumeOSD
from modules.atv.osd_overlay import VolumeOverlay
from modules.atv.splash_overlay import SplashOverlay
from modules.atv.gamepad import Gamepad
from modules.atv.services import Volume, VolumeWatcher, MediaWatcher, ControlServer, Watchdog, runtime_dir, tell_systemd
from modules.atv.sources import SourceFeed
from modules.atv.youtube import YouTubeFeed
from modules.atv import installed_apps, single_instance
from modules.atv.system_settings import Updates, SelfUpdate, Bluetooth, _bg
from modules.atv import settings as atv_settings
from modules.atv.store_screen import StoreScreen
from modules.atv.games import BACK_KEYS, GamesScreen, GameMenu
from modules.atv import games_settings
from modules.atv import notifications, system_settings, weather_settings
from modules import remote_wake
from modules.atv.games_workers import MainCall, CoverWorker as GameCoverWorker, BiosWorker

# what the launcher ignores while a password is asked for
INPUT_EVENTS = (QEvent.Type.KeyPress, QEvent.Type.KeyRelease, QEvent.Type.MouseButtonPress,
                QEvent.Type.MouseButtonRelease, QEvent.Type.MouseButtonDblClick, QEvent.Type.MouseMove,
                QEvent.Type.Wheel, QEvent.Type.TouchBegin)
VOLUME_KEYS = {Qt.Key.Key_VolumeUp: 5, Qt.Key.Key_VolumeDown: -5, Qt.Key.Key_VolumeMute: 0}

_xdg_config_home = Path(os.environ.get('XDG_CONFIG_HOME', Path.home() / '.config'))
_xdg_cache_home = Path(os.environ.get('XDG_CACHE_HOME', Path.home() / '.cache'))
USER_DATA_DIR = _xdg_config_home / 'FreeTVLauncher'
USER_DATA_DIR.mkdir(parents=True, exist_ok=True)
CACHE_DIR = _xdg_cache_home / 'FreeTVLauncher'
CACHE_DIR.mkdir(parents=True, exist_ok=True)
CONFIG_FILE = USER_DATA_DIR / 'launcher_apps.json'
TILES_DIR = USER_DATA_DIR / 'tiles'
TILES_DIR.mkdir(parents=True, exist_ok=True)
KEY_MAPPINGS_FILE = USER_DATA_DIR / 'key_mappings.json'
BACKUP_DIR = USER_DATA_DIR / 'backups'

IS_LINUX = platform.system() == "Linux"
VERSION = updater.current()
SPLASH_TIMEOUT_MS = 40000
SETTLE_MS = 1500            # for the app to draw once its window is up
FOCUS_GRACE_TICKS = 8       # x 500 ms: a loading window may close before the next one
BACK_GUARD_S = 15            # after desktop mode: the focus is taken back at once
DESKTOP_GRACE_S = 2          # before the focus can end desktop mode
FOCUS_S = 0.6               # for a game to have the focus back, before pressing its keys
SAVE_END_S = 6              # what a game may take to finish writing a state before it is closed
SUSPEND_MS = 700            # for a player to pause before it is frozen
CLOSE_APPS_MS = 3000        # for open apps to save before the computer goes off
CAST_STARTING_S = 8         # YouTube just opened: not ready yet for another video from the phone
CAST_VOLUME_MS = 100
CAST_RETRY_MS = 15000       # its port is taken by another program
CLOSE_GRACE_MS = 5000       # for a closed app to save before it is killed
CLOSING_TICK_MS = 100
WAIT_TOAST_MS = 20000       # "Loading…" while a game waits to open; it goes away with the wait

CATEGORY_LABELS = {
    'Media': tr('Media'), 'Games': tr('Games'), 'Programs': tr('Programs'), 'Other': tr('Other'),
    'Sistema': tr('System'), 'Internet': 'Internet', 'All': tr('All'),
}
DEFAULT_CATEGORY_ORDER = ['Media', 'Games', 'Internet', 'Programs', 'Sistema', 'Other']


class CoverWorker(QThread):
    """Downloads SteamGridDB covers in the background."""
    cover_ready = pyqtSignal(str, str)     # app name, image path
    cover_missing = pyqtSignal(str)
    done = pyqtSignal(int)

    def __init__(self, covers, names):
        super().__init__()
        self.covers = covers
        self.names = list(names)

    def run(self):
        n = 0
        for name in self.names:
            path = None
            try:
                path = self.covers.download(name)
            except Exception as e:
                print(f"[covers] {name}: {e}")
            if path:
                n += 1
                self.cover_ready.emit(name, str(path))
            else:
                self.cover_missing.emit(name)
        self.done.emit(n)


class KeyRemapFilter(QObject):
    """Applies user key remapping to press AND release events (the home
    screen acts on OK release to support long-press)."""

    def __init__(self, mapper):
        super().__init__()
        self.mapper = mapper
        self.paused = False      # while capturing a key in settings

    def eventFilter(self, obj, event):
        if self.paused:
            return False
        if event.type() in (QEvent.Type.KeyPress, QEvent.Type.KeyRelease) and not getattr(event, '_remapped', False):
            try:
                k = event.key()
                t = self.mapper.translate(k)
                if t != k and isinstance(t, Qt.Key):
                    ne = QKeyEvent(event.type(), t, event.modifiers(), event.text(), event.isAutoRepeat(), event.count())
                    ne._remapped = True
                    QApplication.sendEvent(obj, ne)
                    return True
            except Exception:
                pass
        return False


class FreeTVLauncher(QMainWindow):
    state_failed = pyqtSignal(int)          # the game, by its pid, whose state was not saved
    save_failed = pyqtSignal()              # the settings, after having been saved well

    def __init__(self):
        super().__init__()
        self._save_failing = self._leaving = False
        # queued: from any thread, and told once the interface is ready
        self.save_failed.connect(self._tell_save_failed, Qt.ConnectionType.QueuedConnection)
        theme.load_fonts()
        screen = QApplication.primaryScreen().geometry()
        self.s = theme.Scale(screen.width(), screen.height())
        self.config_file = CONFIG_FILE
        self.config_data = self.load_config()
        self.apps = self.config_data.get('apps', [])
        self._move_desktop_tile()
        self._name_youtube()
        self.desktop_open = False
        self.screen_corners = kiosk.ScreenCorners(USER_DATA_DIR)
        self._panels_hidden = None      # not known: the launcher before this one may have left them hidden
        self._unfocused = 0                # ticks without the focus while locked
        self._back_since = None            # when desktop mode ended
        self.session_ending = False
        self.recents = list(self.config_data.get('recents', []))
        self.steamgriddb_api_key = builtin_key.steamgriddb()
        self.version = VERSION
        self.user_data_dir = USER_DATA_DIR
        self.backup_dir = BACKUP_DIR
        self.tiles_dir = TILES_DIR
        self.art_dir = ART_DIR

        self.inputs_enabled = True
        self._source_apps = {}
        self.running = {}                  # pid (session id) -> app, every open one
        self.front = None                  # pid of the app on screen or last used
        self._key_thread, self._save_stop = None, threading.Event()     # saving or loading a state
        self.frozen = {}                   # pid -> processes stopped in the background
        self.closing = {}                  # pid -> game closed that may still be writing
        self._after_closing = None         # what opens the game that waits for them, or for its states
        self._copying = False              # save states from before, in a thread
        self._freeze_later = False         # apps to stop once the launcher is in front
        self._thaw_leftovers()
        self.adopted = set()               # opened before a restart of the launcher
        self.process_check_timer = None
        self.focus_check_timer = None
        self.cover_worker = None
        self._covers_waiting = []          # (names, silent) asked for while others download
        self._volume_orders = []           # steps, None = mute
        self._volume_busy = False
        self.sleep_deadline = None
        self.locked = False
        self._saver_app = None             # the app the screensaver covered

        self.sound_manager = Sounds(enabled=self.config_data.get('sound_effects', False))
        self.key_mapper = KeyMap(KEY_MAPPINGS_FILE)
        self._remap_filter = KeyRemapFilter(self.key_mapper)
        QApplication.instance().installEventFilter(self._remap_filter)
        self.covers = CoverSource(self.steamgriddb_api_key, TILES_DIR)
        self.art = ArtCache(TILES_DIR)
        self.parental_control = ParentalControl(USER_DATA_DIR)
        self.notices = Notices(USER_DATA_DIR / 'notifications.json')

        self.background_manager = BackgroundManager(parent=self, config_data=self.config_data, assets_dir=ASSETS_DIR)
        self.video_wallpaper_manager = VideoWallpaper(self, self.config_data, self.background_manager)
        self.background_manager.attach_video(self.video_wallpaper_manager)

        self.yt = YouTubeFeed(self, USER_DATA_DIR, CACHE_DIR, self.youtube_settings)
        self.yt.updated.connect(lambda: self.home.rebuild())
        self.yt.thumb_ready.connect(lambda _id: self.home.update())
        self.sources = SourceFeed(self, USER_DATA_DIR / 'sources', CACHE_DIR)
        self.sources.updated.connect(lambda: self.home.rebuild())
        self.sources.image_ready.connect(lambda: self.home.update())

        self.cast = cast.Receiver(self)     # what phones send
        self.cast.youtube.connect(self.cast_youtube)
        self.cast.youtube_stop.connect(self.stop_cast_youtube)
        self.cast.media.connect(self.on_cast_order)
        self.cast_pid, self._cast_since = None, 0.0     # YouTube, opened from a phone
        self._cast_next = None              # what it opens once it is ready
        self._cast_wait = QTimer(self)
        self._cast_wait.setSingleShot(True)
        self._cast_wait.timeout.connect(self._cast_again)
        self._cast_retry = QTimer(self)
        self._cast_retry.setSingleShot(True)
        self._cast_retry.timeout.connect(self.start_cast)
        self._cast_level = 0
        self._cast_volume_wait = QTimer(self)   # a slider sends dozens: only where it goes
        self._cast_volume_wait.setSingleShot(True)
        self._cast_volume_wait.setInterval(CAST_VOLUME_MS)
        self._cast_volume_wait.timeout.connect(
            lambda: _bg(lambda: Volume.set(self._cast_level), lambda _: self._cast_volume()))

        self.weather = Weather(self, lambda: self.config_data, CACHE_DIR)

        self._adopt_apps()
        self.init_ui()
        self.weather.changed.connect(lambda: weather_settings.changed(self))
        self.background_manager.initialize()
        self.background_manager.on_change = lambda: self.home.update()

        # Ambient mode (screensaver) and idle cursor
        self._idle_timer = QTimer(self)
        self._idle_timer.setSingleShot(True)
        self._idle_timer.timeout.connect(self._enter_ambient)
        self._cursor_hidden = False
        self._cursor_timer = QTimer(self)
        self._cursor_timer.setSingleShot(True)
        self._cursor_timer.timeout.connect(self._hide_cursor)
        self._cursor_timer.start(3000)
        QApplication.instance().installEventFilter(self)
        self.note_activity()

        # Sleep timer
        self._sleep_timer = QTimer(self)
        self._sleep_timer.setSingleShot(True)
        self._sleep_timer.timeout.connect(self._sleep_timer_fired)
        self._sleep_warn = QTimer(self)
        self._sleep_warn.setSingleShot(True)
        self._sleep_warn.timeout.connect(self._sleep_timer_warning)

        self.auto_sleep = AutoSleep(self, USER_DATA_DIR, lambda: self.power_action('sleep'),
                                    self._working, self._silent_processes,
                                    self._screensaver_minutes, self._screensaver_over_app)
        self.auto_sleep.resumed.connect(self._on_resume)
        self.remote_wake = remote_wake.RemoteWake(
            self,
            lambda s: self.toast(tr('Connecting the remote…') + '\n' + tr('Do not press any button · {0} s').format(s),
                                 'bluetooth_searching', 2000),
            lambda: self.toast(tr('Remote ready: press a button'), 'bluetooth', 30000),
            lambda: self.toast(tr('Remote connected'), 'bluetooth_connected', 3000))
        self.auto_sleep.set_minutes(self.config_data.get('auto_sleep_minutes', AUTO_SLEEP_DEFAULT))

        self.gamepad = Gamepad(self, on_connect=self._on_gamepad, on_volume=lambda d: self.change_volume(d))

        # Our volume indicator instead of the desktop's
        self.system_osd = VolumeOsdSwitch(USER_DATA_DIR)
        self.system_osd.restore()          # left hidden by a crash
        self.shell_osd = ShellOsdSwitch(USER_DATA_DIR)      # off under the kiosk lock
        self.shell_osd.restore()
        self.cursor = CursorHider(USER_DATA_DIR)     # over other apps too
        self.cursor.start(self.config_data.get('cursor_hide_seconds', 3))
        self.volume_overlay = VolumeOverlay(self, Path(__file__).resolve().parent)   # above other apps
        self.volume_overlay.stopped.connect(self._sync_system_osd)
        self.splash_overlay = SplashOverlay(self, Path(__file__).resolve().parent, TILES_DIR)
        app_window.stop()                  # animations left off by a crash
        self.volume_watch = VolumeWatcher(self)
        self.volume_watch.changed.connect(self._on_volume_changed)
        self._sync_system_osd()
        for delay in (10000, 60000):    # the session may still be starting
            QTimer.singleShot(delay, self._refresh_system_osd)

        self.media = MediaWatcher(self)
        self.media.changed.connect(self._on_media)
        self._media_art = {}

        self.ctl = ControlServer(self, self.control_state, self.control_info)
        self.ctl.command.connect(self.on_control_command)
        self._write_state()
        self.start_cast()

        if self.steamgriddb_api_key and self.config_data.get('auto_download', True):
            QTimer.singleShot(3000, lambda: self.download_missing_covers(silent=True))

        # Settings > System > Updates: background check every 12 h (toast when new)
        Updates.start_auto(self)
        SelfUpdate.start(self)
        Bluetooth.reload()
        self._ensure_games_tile()
        if self.gstore.frontend:
            QTimer.singleShot(6000, lambda: self.glib.refresh(self.games_changed))

        if self.running:
            self._watch_processes()
            QTimer.singleShot(1000, self._suspend_apps)

    # ================================================================== UI
    def init_ui(self):
        self.setWindowTitle("FreeTVLauncher")
        screen = QApplication.primaryScreen().geometry()
        self.setFixedSize(screen.width(), screen.height())
        pal = self.palette()
        pal.setColor(QPalette.ColorRole.Window, theme.BG)
        self.setPalette(pal)
        self.update_background()

        central = QWidget(self)
        central.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        central.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.setCentralWidget(central)

        self.home = HomeScreen(self, self.s, self.art)
        self.home.setGeometry(0, 0, screen.width(), screen.height())
        self.home.request_search.connect(self.open_search)
        self.home.request_quick_settings.connect(self.open_quick_settings)

        self.search = SearchScreen(self, self.s, self.art)
        self.search.closed.connect(self._refocus_home)

        self.store = StoreScreen(self, self.s, self.art, CACHE_DIR)
        self.store.closed.connect(self._refocus_home)

        self.main_call = MainCall()
        self.gstore = GamesStore(USER_DATA_DIR, home=game_paths.launcher_home(USER_DATA_DIR))
        self.glib = GameLibrary(self.gstore)
        self.gcovers = GameCovers(USER_DATA_DIR)
        glyphs.apply(self.gstore.layout, controllers.pads())
        game_paths.prepare(self.gstore.home, GAME_EMULATORS.values())
        games_look.apply(self.gstore.style)
        self.game_clock = {}                 # pid -> time played
        self.game_watch = {}                 # pid -> whether it is starting well
        self.games = GamesScreen(self, self.s, self.art, self.gstore, self.glib, self.gcovers)
        self.games.closed.connect(self._refocus_home)
        self.games.closed.connect(self._forget_next)
        self.games.play.connect(self.play_game)
        self.games.prompt.chosen.connect(self.play_game)
        self.games.prompt.go_back.connect(self._back_to_game)
        # the answer travels with the game, through the next question if there is one
        self.games.prompt.replace.connect(lambda game: self.play_game(dict(game, replace=True)))
        self.games.options.connect(lambda g: self.panel.open(games_settings.game_page(self, g)))
        self.games.settings.connect(lambda: self.panel.open(games_settings.games_page(self)))
        self.games.find.connect(self.scan_games)
        self.games.picker.edit.connect(self._edit_cover_search)
        self.games.picker.chosen.connect(self.set_chosen_cover)
        self.game_menu = GameMenu(self.s)
        self.game_menu.picked.connect(self._game_action)
        self.game_menu.slot_changed.connect(self._game_slot)
        self.state_failed.connect(self._state_not_saved)

        self.player = Player(self, self.s)      # what phones send by address
        self.player.closed.connect(self._player_closed)
        self.player.changed.connect(self._player_changed)
        self.player.failed.connect(lambda: self.toast(tr('It cannot be played'), 'info', 4000))

        self.panel = SidePanel(self, self.s, self.sound_manager)
        self.panel.closed.connect(self._on_panel_closed)

        self.splash = LaunchSplash(self, self.s, self.art)
        self._splash_timeout = QTimer(self)
        self._splash_timeout.setSingleShot(True)
        self._splash_timeout.timeout.connect(self._finish_launch)

        self.osd = VolumeOSD(self, self.s)
        self.toast_widget = Toast(self, self.s)
        self.showFullScreen()
        self.home.setFocus()

    def resizeEvent(self, ev):
        super().resizeEvent(ev)
        for w in ('home', 'search', 'store', 'games', 'player', 'panel', 'splash'):
            wid = getattr(self, w, None)
            if wid is not None:
                wid.setGeometry(self.rect())
        bm = getattr(self, 'background_manager', None)
        if bm:
            bm.resize_to_parent()

    def _refocus_home(self):
        if self.desktop_open or not self.inputs_enabled:     # an app has the screen
            return
        self.home.update()
        if self.panel.is_open:
            self.panel.setFocus()
        elif self.player.isVisible():
            self.player.setFocus()
        elif self.search.isVisible():
            self.search.setFocus()
        elif self.store.isVisible():
            self.store.setFocus()
        elif self.games.isVisible():
            self.games.setFocus()
        else:
            self.home.setFocus()
        self.activateWindow()

    def _on_panel_closed(self):
        self.home.rebuild()
        self._refocus_home()

    # ================================================================== notifications
    def toast(self, text, icon=None, ms=2600):
        """An ordinary notification: shown a moment and gone."""
        self.toast_widget.show_message(text, icon, ms)

    def notify(self, key, title, text='', icon='info', action='', arg='', tag=None, ms=6000):
        """An important one: a toast, and kept behind the bell (see modules/notices.py)."""
        if self.notices.add(key, title, text, icon, action, arg, tag):
            self.toast(f'{title}\n{text}' if text else title, icon, ms)
        self._notices_changed()

    def forget_notice(self, key):
        """It no longer applies."""
        self.notices.remove(key)
        self._notices_changed()

    def dismiss_notice(self, key):
        self.notices.dismiss(key)
        self._notices_changed()

    def clear_notices(self):
        self.notices.clear()
        self._notices_changed()

    def open_notifications(self):
        if not self.inputs_enabled:
            return
        self.panel.open(notifications.page(self))
        self.notices.mark_read()
        self.home.update()

    def _notices_changed(self):
        home = getattr(self, 'home', None)
        if home is None:
            return
        panel = self.panel
        if panel.is_open and panel.stack and getattr(panel.stack[-1], 'shows_notices', False):
            self.notices.mark_read()            # being looked at
            panel.refresh()
        home.update()

    def run_notice(self, notice):
        """What pressing OK on a notification does."""
        action, arg = notice.get('action'), notice.get('arg')
        if action == 'updates':
            self.panel.push(system_settings.updates_page(self))
        elif action == 'install_system':
            self.panel.confirm(tr('Install system services?'), tr('Asks for the password'), tr('Install'),
                               lambda: SelfUpdate.install_system(self), icon='lock')
        elif action == 'restart_computer':
            self.panel.confirm(tr('Restart the computer?'), None, tr('Restart'),
                               lambda: self.power_action('restart'), icon='restart')
        elif action == 'bios' and arg in GAME_EMULATORS:
            self.panel.push(games_settings.bios_page(self, GAME_EMULATORS[arg]))
        elif action == 'game':
            self.panel.close(silent=True)
            self.open_games()
            self.games.open('all', select=arg)

    def set_games_style(self, name):
        self.gstore.style = name
        games_look.apply(name)
        self.art.clear()                    # the home tile follows the style
        self.games.restyle()
        self.home.rebuild()

    def set_button_layout(self, pref):
        self.gstore.layout = pref
        glyphs.apply(pref, controllers.pads())
        self.games.update()

    def _on_gamepad(self, name, connected):
        glyphs.apply(self.gstore.layout, controllers.pads())
        self.games.update()
        text = tr('{0} connected') if connected else tr('{0} disconnected')
        self.toast(text.format(name), 'gamepad')

    # ================================================================== categories
    def category_label(self, cat):
        return CATEGORY_LABELS.get(cat, cat)

    def category_order(self):
        cats = [c.get('name') for c in self.config_data.get('categories', []) if isinstance(c, dict)]
        cats = [c for c in cats if c and c != 'All']
        if not cats:
            cats = list(DEFAULT_CATEGORY_ORDER)
        for a in self.apps:
            c = a.get('category', 'Other')
            if c not in cats:
                cats.append(c)
        return cats

    def set_category_order(self, names):
        self.config_data['categories'] = [{'name': n} for n in names]
        self.save_config()

    def home_order(self):
        """Home rows from top to bottom: '@apps', rows of other apps ('@src:...'), '@youtube' and category names."""
        cats = self.category_order()
        sources = getattr(self, 'sources', None)
        valid = ['@apps'] + (sources.keys() if sources else []) + ['@youtube'] + cats
        order = [k for k in dict.fromkeys(self.config_data.get('home_rows', [])) if k in valid]
        if not order:
            return valid
        return order + [k for k in valid if k not in order]

    def category_visible(self, cat):
        return cat not in self.config_data.get('hidden_categories', [])

    def set_category_visible(self, cat, visible):
        hidden = [c for c in self.config_data.get('hidden_categories', []) if c != cat]
        self.set_option('hidden_categories', hidden if visible else hidden + [cat])

    # Favorites and category rows are separate lists of the same apps: an app
    # may be in both, in one or in none (it stays on the Apps tab).
    @staticmethod
    def is_favorite(app):
        return app.get('favorite', True)

    @staticmethod
    def in_category(app, cat):
        return app.get('categorized', True) and app.get('category', 'Other') == cat

    # ================================================================== config
    def load_config(self):
        """The saved settings; an unreadable file is kept aside and ignored."""
        data = {}
        if self.config_file.exists():
            try:
                data = json.loads(self.config_file.read_text(encoding='utf-8'))
                if not isinstance(data, dict):
                    raise ValueError('not an object')
            except (OSError, ValueError) as e:
                print(f"Config load error: {e}")
                try:
                    shutil.copy(self.config_file, f'{self.config_file}.corrupt')
                except OSError as e:            # a full disk is no reason not to start
                    print(f"Config copy error: {e}")
                data = {}
        for key, kind in (('apps', dict), ('recents', str)):
            saved = data.get(key)
            data[key] = [v for v in saved if isinstance(v, kind)] if isinstance(saved, list) else []
        return data

    def _move_desktop_tile(self):
        """The desktop is opened from Settings: take an old app tile out of the list."""
        self.apps[:] = [a for a in self.apps if 'plasmashell' not in a.get('path', '')]

    def _name_youtube(self):
        """Lists made before VacuumTube was shown as YouTube."""
        for app in self.apps:
            name = installed_apps.shown_name(app.get('name', ''), app.get('path', ''))
            if name != app.get('name', ''):
                app['name'] = name
                recents = [name if n == 'VacuumTube' else n for n in self.config_data.get('recents', [])]
                self.config_data['recents'] = list(dict.fromkeys(recents))

    def save_config(self):
        """Writes the config preserving every key (atomic write)."""
        data = dict(self.config_data)
        clean = []
        for app in self.apps:
            entry = {k: v for k, v in app.items() if isinstance(v, (str, int, float, bool))}
            entry['name'] = str(app.get('name', ''))
            entry['path'] = str(app.get('path', ''))
            entry['icon'] = str(app.get('icon', '') or '')
            entry['category'] = str(app.get('category', 'Other') or 'Other')
            clean.append(entry)
        data['apps'] = clean
        data['recents'] = self.recents[:10]
        data.pop('steamgriddb_api_key', None)         # an old key of the user is dropped
        try:
            data.update(self.background_manager.get_config())
        except Exception:
            pass
        try:
            data['video_wallpaper'] = self.video_wallpaper_manager.get_config()
            # the home wallpaper mode decides; the screensaver may run the video temporarily
            data['video_wallpaper']['enabled'] = self.background_manager.mode == 'video'
        except Exception:
            pass
        self.config_data = data
        tmp = Path(str(self.config_file) + '.tmp')
        try:
            with open(tmp, 'w', encoding='utf-8') as f:
                json.dump(data, f, indent=2, ensure_ascii=False)
                f.flush()
                os.fsync(f.fileno())    # before the rename: a power cut could leave it empty
            os.replace(tmp, self.config_file)
            self._save_failing = False
        # a full disk, or something that cannot be written: what was being done goes on
        except (OSError, ValueError, TypeError, RuntimeError) as e:
            print(f"Config save error: {e}")
            if not self._save_failing:      # told once, until it is saved well again
                self._save_failing = True
                self.save_failed.emit()

    def _tell_save_failed(self):
        if self._leaving or self.session_ending or not self._save_failing:
            return
        if getattr(self, 'toast_widget', None) is None:     # still starting
            QTimer.singleShot(500, self._tell_save_failed)
            return
        self.toast(tr('Could not save the settings. Check the disk space'), 'info', 5000)

    def set_option(self, key, value):
        self.config_data[key] = value
        if key == 'sound_effects':
            self.sound_manager.enabled = value
        self.save_config()
        if key in ('ambient_enabled', 'ambient_minutes'):
            self.note_activity()
        if key == 'auto_sleep_minutes':
            self.auto_sleep.set_minutes(value)
        if key.startswith('youtube'):
            self.refresh_youtube()
        if key.startswith('cast_'):
            self.start_cast()
        self.home.rebuild()

    # ================================================================== backgrounds
    def update_background(self, fade=False):
        self.background_manager.update_background(fade)

    # ================================================================== ambient / cursor
    def eventFilter(self, obj, ev):
        t = ev.type()
        # a password dialog is open: nothing else answers, not even to a click outside it
        if t in INPUT_EVENTS and not self.desktop_open and kiosk.asking():
            self.note_activity()
            return True
        if t in (QEvent.Type.KeyPress, QEvent.Type.MouseButtonPress, QEvent.Type.Wheel):
            if self.home.ambient and self.isActiveWindow():
                self.wake_from_ambient()
                return True
            self.note_activity()
            if t == QEvent.Type.KeyPress and ev.key() in BACK_KEYS and not ev.isAutoRepeat():
                self._forget_next()             # on any screen
            # volume keys work on every screen of the launcher
            if t == QEvent.Type.KeyPress and ev.key() in VOLUME_KEYS and self.isActiveWindow():
                self.change_volume(VOLUME_KEYS[ev.key()], mute=ev.key() == Qt.Key.Key_VolumeMute)
                return True
        elif t == QEvent.Type.MouseMove and not self.home.ambient:
            self.note_activity()
        if t in (QEvent.Type.MouseMove, QEvent.Type.MouseButtonPress):
            if self._cursor_hidden:
                QApplication.restoreOverrideCursor()
                self._cursor_hidden = False
            self._cursor_timer.start(3000)
        return False

    def _hide_cursor(self):
        if not self._cursor_hidden:
            QApplication.setOverrideCursor(QCursor(Qt.CursorShape.BlankCursor))
            self._cursor_hidden = True

    def note_activity(self):
        if not hasattr(self, '_idle_timer'):
            return
        self.last_input = time.monotonic()
        if self.config_data.get('ambient_enabled', True):
            mins = max(1, int(self.config_data.get('ambient_minutes', 5)))
            self._idle_timer.start(mins * 60 * 1000)
        else:
            self._idle_timer.stop()

    def _enter_ambient(self, force=False):
        busy = (not self.inputs_enabled or self.panel.is_open or self.search.isVisible() or self.store.isVisible()
                or self.games.isVisible() or self.player.isVisible()
                or self.locked
                or self.home.menu or self.home.moving is not None or self.home.moving_row or self.splash.active
                or QApplication.activeModalWidget() is not None)
        if (busy or not self.isActiveWindow()) and not force:
            self.note_activity()
            return
        if self.panel.is_open:
            self.panel.close(silent=True)
        self.home.set_ambient(True)
        self.home.setFocus()

    def _screens_up(self):
        return {s for s in (self.panel, self.search, self.store, self.games, self.player) if s.isVisible()}

    def start_ambient_now(self):
        before = self._screens_up()         # the games may stay behind the game it covers

        def enter():
            if (not self.inputs_enabled or self.desktop_open or self.locked or self.home.menu
                    or self._screens_up() - before):
                self._saver_app = None      # the user went on to something else meanwhile
                self.note_activity()
                return
            self._enter_ambient(force=True)
        QTimer.singleShot(400, enter)

    def wake_from_ambient(self):
        self.home.set_ambient(False)
        self.note_activity()
        pid, self._saver_app = self._saver_app, None
        if pid in self.running:
            self.resume_app(pid)

    def _screensaver_minutes(self):
        if not self.config_data.get('ambient_enabled', True):
            return 0
        return max(1, int(self.config_data.get('ambient_minutes', 5)))

    def _screensaver_over_app(self):
        """An app left alone on screen: pause it and show the screensaver. With
        the launcher in front its own timer does it."""
        if self.inputs_enabled or self.desktop_open or self.splash.active or self.front not in self.running:
            return
        self._saver_app = self.front
        if self.focus_check_timer:
            self.focus_check_timer.stop()
        self._restore_launcher()
        self.home.go_home()
        self._suspend_apps()
        self.start_ambient_now()

    # ================================================================== overlays
    def open_search(self):
        if not self.inputs_enabled or self.locked:
            return
        self.sound_manager.navigate()
        self.search.open()

    def open_store(self):
        if not self.inputs_enabled or self.locked:
            return
        self.sound_manager.navigate()
        self.store.open()

    def open_quick_settings(self):
        if not self.inputs_enabled or self.locked:
            return
        self.panel.open(atv_settings.quick_settings(self))

    def open_settings(self, page=None):
        if not self.inputs_enabled:
            return
        self.panel.open(page or atv_settings.root(self))

    def open_add_app(self, category=None):
        self.panel.open(atv_settings.choose_apps_page(self, category))

    def open_app_info(self, idx):
        if 0 <= idx < len(self.apps):
            self.panel.open(atv_settings.app_info_page(self, self.apps[idx]))

    def open_youtube_settings(self):
        self.panel.open(atv_settings.youtube_page(self))

    def confirm_remove_app(self, idx):
        if not (0 <= idx < len(self.apps)):
            return
        app = self.apps[idx]
        self.panel.open(atv_settings.app_info_page(self, app))
        self.panel.confirm(tr('Remove {0}?').format(app.get('name')),
                           tr('The app is not uninstalled.'),
                           tr('Remove'), lambda: (self.remove_app(app), self.panel.close(silent=True)),
                           danger=True, icon='delete')

    # ================================================================== app management
    def add_app(self, app, download_cover=True):
        entry = {'name': app['name'], 'path': app['path'], 'icon': app.get('icon', '') or '',
                 'category': app.get('category') or 'Other'}
        for k in ('desktop_id', 'sys_icon'):
            if app.get(k):
                entry[k] = app[k]
        for k in ('favorite', 'categorized'):
            if k in app:
                entry[k] = app[k]
        self.apps.append(entry)
        self.save_config()
        self.home.rebuild()
        if not self.art.art_path(entry):
            if download_cover and self.steamgriddb_api_key:
                self._start_cover_worker([entry['name']])
            else:
                self.make_banner(entry, silent=True)
        return entry

    def make_banner(self, app, silent=False):
        """Android TV style banner (icon + name) saved as the app cover."""
        if app.get('builtin'):
            return                      # drawn by the launcher itself
        try:
            path = self.art.save_generated_banner(app, self.art_dir)
            app['icon'] = path
            self.art.forget(path)
            self.art.clear()
            self.save_config()
            self.home.update()
            if not silent:
                self.toast(tr('Cover created for {0}').format(app.get('name')), 'image')
            return path
        except Exception as e:
            print(f"[banner] {e}")
            return None

    def remove_app(self, app):
        if app in self.apps:
            self.close_app(app, silent=True)
            self.apps.remove(app)
            self.save_config()
            self.home.rebuild()
            self.toast(tr('{0} removed from Home').format(app.get('name')), 'delete')

    def update_app(self, app, **changes):
        app.update(changes)
        self.art.clear()
        self.save_config()
        self.home.rebuild()

    def download_missing_covers(self, silent=False, names=None):
        if not self.steamgriddb_api_key:
            return
        if names is None:
            names = [a['name'] for a in self.apps if not a.get('builtin') and not self.art.art_path(a)]
        if not names:
            if not silent:
                self.toast(tr('All apps have a cover'), 'check_circle')
            return
        if not silent:
            self.toast(tr('Downloading {0} cover(s)…').format(len(names)), 'download')
        self._start_cover_worker(names, silent)

    def _start_cover_worker(self, names, silent=True):
        if self.cover_worker and self.cover_worker.isRunning():
            self._covers_waiting.append((names, silent))
            return
        self.cover_worker = CoverWorker(self.covers, names)

        def ready(name, path):
            for a in self.apps:
                if a.get('name') == name:
                    a['icon'] = path
            self.art.clear()
            self.home.update()

        def missing(name):
            # no cover online: create an Android TV style banner instead
            for a in self.apps:
                if a.get('name') == name and not self.art.art_path(a):
                    self.make_banner(a, silent=True)

        def done(n):
            self.save_config()
            self.home.rebuild()
            if not silent or n:
                self.toast(tr('{0} cover(s) downloaded').format(n) if n else tr('No new covers found'), 'image')
        self.cover_worker.cover_ready.connect(ready)
        self.cover_worker.cover_missing.connect(missing)
        self.cover_worker.done.connect(done)
        self.cover_worker.finished.connect(
            lambda: self._covers_waiting and self._start_cover_worker(*self._covers_waiting.pop(0)))
        self.cover_worker.start()

    # ================================================================== launching
    def disable_inputs(self):
        self.inputs_enabled = False

    def enable_inputs(self):
        self.inputs_enabled = True

    # Like Android: an app left with Home is paused and stands still until it is
    # opened again. What was frozen is written down in case the launcher dies.
    @staticmethod
    def _frozen_file():
        return runtime_dir() / 'freetvlauncher-frozen'

    def _thaw_leftovers(self):
        try:
            running.thaw([int(p) for p in self._frozen_file().read_text().split()])
            self._frozen_file().unlink()
        except (OSError, ValueError):
            pass

    def _write_frozen(self):
        try:
            self._frozen_file().write_text(' '.join(str(p) for pids in self.frozen.values() for p in pids))
        except OSError as e:
            print(f"frozen apps: {e}")

    def _suspend_apps(self):
        MediaWatcher.pause_all()
        QTimer.singleShot(SUSPEND_MS, self._freeze_apps)

    def _freeze_apps(self):
        if self.desktop_open:
            return
        if self._saving():
            self._save_stop.set()
            QTimer.singleShot(100, self._freeze_apps)
            return
        # the app may still have the screen: stopped there it would look hung, with no way out
        self._freeze_later = self.inputs_enabled and not self.isActiveWindow()
        if self._freeze_later:              # once the launcher has the focus
            return
        for pid, app in self.running.items():
            on_screen = pid == self.front and not self.inputs_enabled
            if pid not in self.frozen and not on_screen:
                self.frozen[pid] = running.freeze(pid, app)
        self._write_frozen()
        self._sync_cast()
        self.media.poke()

    def _thaw(self, *pids):
        for pid in pids:
            running.thaw(self.frozen.pop(pid, []))
        self._write_frozen()

    @staticmethod
    def _open_file():
        return runtime_dir() / 'freetvlauncher-open.json'

    def _write_open(self):
        try:
            self._open_file().write_text(json.dumps(
                [[pid, a.get('name'), a.get('path'), {k: a[k] for k in ('game', 'cover', 'platform') if k in a}]
                 for pid, a in self.running.items()]))
        except OSError as e:
            print(f"open apps: {e}")

    def _adopt_apps(self):
        """Follow again the apps that outlived the last launcher."""
        try:
            saved = json.loads(self._open_file().read_text())
        except (OSError, ValueError):
            return
        for pid, name, path, *more in saved:
            name = installed_apps.shown_name(name, path)
            app = next((a for a in self.apps if a.get('name') == name and a.get('path') == path),
                       {'name': name, 'path': path, **(more[0] if more else {})})
            if running.process_ids(pid, app):
                self.running[pid] = app
                self.adopted.add(pid)

    def pid_of(self, app):
        return next((pid for pid, a in self.running.items() if a is app), None)

    def is_running(self, app):
        return self.pid_of(app) is not None

    @property
    def app_in_background(self):
        """The launcher is in front and some app is still open."""
        return bool(self.running) and self.inputs_enabled

    def launch_app(self, idx):
        if not (0 <= idx < len(self.apps)) or not self.inputs_enabled:
            return
        app = self.apps[idx]
        if self.is_running(app):
            self.resume_app(self.pid_of(app))
            return
        emu = game_match.emulator_of(app)
        if app.get('builtin') == 'games' or (emu and not app.get('game') and self.gstore.frontend):
            self.open_games(emu.id if emu and app.get('builtin') != 'games' else None)
            return
        if emu or app.get('game'):
            self.launch_entry(app)
        else:
            self._when_online(app.get('name'), lambda: self.launch_entry(app))

    def _when_online(self, name, launch):
        """Open something that may need internet; without it, say so first."""
        if atv_settings.offline():
            self.panel.open(atv_settings.offline_page(self, name, launch))
        else:
            launch()

    # ================================================================== the games screen
    def run_in_thread(self, fn):
        threading.Thread(target=fn, daemon=True).start()

    def open_games(self, tab=None):
        if not self.inputs_enabled:
            return
        self.games.open(tab)
        if not self.glib.busy:
            self.glib.refresh(self.games_changed)

    def scan_games(self):
        self.toast(tr('Looking for games…'), 'search', 3000)
        self.glib.refresh(self.games_changed)
        self.games.update()

    def games_changed(self, added=None):
        def go():
            self.games.set_games(self.glib.snapshot())
            if added is not None:
                self.toast(tr('{0} folders added').format(added) if added else tr('No games found'), 'search', 3500)
            self.fetch_game_covers(silent=True)
            self._ensure_games_tile()
        self.main_call(go)

    def fetch_game_covers(self, games=None, force=False, silent=False):
        """Download the covers that are missing; with `force`, another one for each game."""
        games = games if games is not None else self.glib.snapshot()
        if not games:
            return
        if getattr(self, '_cover_job', None) and self._cover_job.isRunning():
            if not silent:
                self.toast(tr('A download is already in progress…'), 'download', 4000)
            return
        if force:
            games = [dict(g, again=True) for g in games]
        self._cover_job = GameCoverWorker(self.gcovers, games)
        self._cover_job.got.connect(self.games.cover_ready)
        self._cover_job.start()

    def search_game_cover(self, game, text):
        """Show the covers that match a name, to pick one."""
        self.panel.close(silent=True)
        if text.strip():
            self.games.picker.open(game, text)
            self.games.setFocus()

    def _edit_cover_search(self, text):
        game = self.games.picker.game

        def done(value):
            self.panel.close(silent=True)
            if value.strip():
                self.games.picker.open(game, value)
        self.panel.open(TextInput(tr('Cover name'), text, on_done=done))

    def set_chosen_cover(self, game, data):
        self._cover_set(game, data)

    def set_game_cover(self, game, path):
        try:
            data = Path(path).read_bytes()
        except OSError as e:
            print(f'[games] cover: {e}')
            self.toast(tr('Could not open {0}').format(Path(path).name), 'image')
            return
        self._cover_set(game, data)

    def _cover_set(self, game, data):
        try:                            # decoded first: a cut file would replace the cover there was
            file = None if QImage.fromData(data).isNull() else self.gcovers.choose(game, data)
        except OSError as e:
            print(f'[games] cover: {e}')
            self.toast(tr('Could not save the cover'), 'image')
            return
        self.toast(tr('Cover set') if file else tr('Not an image'), 'image')
        if file:
            self.games.cover_ready(game['path'], file)

    def toggle_game_favorite(self, game):
        self.gstore.toggle_favorite(game['path'])
        self.games.set_games(self.games.games)

    def set_games_frontend(self, on):
        self.gstore.frontend = on
        self._ensure_games_tile()

    def emulators_changed(self):
        """Something was installed or removed: the games tile and list may change."""
        self._ensure_games_tile()
        if self.gstore.frontend:
            self.glib.refresh(self.games_changed)

    def _ensure_games_tile(self):
        """A Retroteca tile on the home screen while the games screen is on."""
        tile = next((a for a in self.apps if a.get('builtin') == 'games'), None)
        if tile and tile.get('name') in ('Games', tr('Games'), 'Arcade'):      # earlier names
            made = Path(tile.get('icon') or '')                         # and the banner saved for it
            if made.parent.name == 'art' and made.stem == tile['name'].lower():
                tile['icon'] = ''
            tile['name'] = tr('Retroteca')
            self.save_config()
            self.home.rebuild()
        want = self.gstore.frontend and any(detect.find(e, self.gstore.emulator(e.id).get('command'))
                                            for e in GAME_EMULATORS.values())
        if want and not tile:
            first = next((i for i, a in enumerate(self.apps) if a.get('category') == 'Games'), len(self.apps))
            self.apps.insert(first, {'name': tr('Retroteca'), 'path': 'ftvl:games', 'icon': '', 'category': 'Games',
                                     'sys_icon': 'applications-games', 'builtin': 'games'})
            self.save_config()
        elif tile and not want:
            self.apps.remove(tile)
            self.save_config()
        else:
            return
        self.home.rebuild()

    def fetch_bios(self, emu, url, then=None):
        """Download the BIOS of `emu` from the address the user gave."""
        if getattr(self, '_bios_job', None):
            self.toast(tr('A download is already in progress…'), 'download', 4000)
            return
        self.toast(tr('Downloading BIOS…'), 'download', 4000)
        job = self._bios_job = BiosWorker(self.gstore, emu, url)

        def done(names):
            if names:
                self.forget_notice(f'bios-{emu.id}')
                self.toast(tr('BIOS ready'), 'key', 4000)
            else:
                self.notify(f'bios-{emu.id}', tr('Could not download the BIOS'), emu.name, 'key', 'bios', emu.id)
            if names and then:
                then()
        job.done.connect(done)
        # not in `done`: the thread is still ending there, and dropping it then aborts the launcher
        job.finished.connect(lambda: setattr(self, '_bios_job', None))
        job.start()

    def play_game(self, game, state='ask'):
        """Start a game from the games screen, on a saved state (slot, file, time) or fresh
        with None. A game that has states asks first, and so does another one still open."""
        self._forget_next()
        place = {'tab': self.games.tab, 'path': game['path']}
        pid = next((p for p, a in self.running.items() if (a.get('game') or {}).get('path') == game['path']), None)
        if pid:                                              # open already: back to it
            self._games_return = place
            self.resume_app(pid)
            return
        other = next((a for a in self.running.values() if a.get('game')), None)
        if other and not game.get('replace'):
            self.games.prompt.open_running(game, other['name'], other['game']['path'])
            return
        cover = self.gcovers.local(game)
        game = self._state_game(game)
        if state == 'ask':
            state = game_states.latest(self.gstore.home, game)
            if state:
                self.games.prompt.open(game, state, game_states.picture(self.gstore.home, game, *state[:2]))
                return
        try:
            if GAME_EMULATORS[game['emu']].states_to_copy(self.gstore.home, game['path']):
                self._copy_states(game, lambda: self.play_game(game, state))
                return
            if state:
                self.gstore.set_slot(game['path'], state[0])
            entry = game_launch.entry(game, self.gstore, cover, state and state[:2])
        except game_launch.LaunchError as e:
            emu = GAME_EMULATORS[game['emu']]
            if e.text == '{0} BIOS missing':             # kept behind the bell, which leads to adding it
                self.notify(f'bios-{emu.id}', tr(e.text).format(*e.args_), '', 'key', 'bios', emu.id, ms=5000)
                return
            self.toast(tr(e.text).format(*e.args_), 'info', 5000)
            return
        except Exception as e:
            print(f'[games] launch: {e}')
            self.toast(tr('Could not open {0}').format(game['title']), 'info', 4000)
            return
        # the games screen stays open behind the game, so closing it lands right there
        self._games_return = place
        keysend.prepare()
        for app in list(self.running.values()):              # one game at a time
            if app.get('game') and app.get('path') != entry['path']:
                self.close_app(app, silent=True)
        if self.closing:            # it may write its settings on its way out: ours are written again then
            self._wait_to_open(lambda: self.play_game(game, state))
            return
        self.gstore.started(game['path'])
        self.launch_entry(entry)

    # A game may wait for the one before to end, or for its save states. Whatever else the
    # user does meanwhile (another game, Home, Back) means it is not wanted any more.
    def _wait_to_open(self, then):
        self._after_closing = then
        self.toast(tr('Loading…'), 'play', WAIT_TOAST_MS)

    def _forget_next(self):
        if self._after_closing is None:
            return
        self._after_closing = None
        if self.toast_widget.text == tr('Loading…'):
            self.toast_widget.hide()

    def _open_next(self):
        then = self._after_closing
        self._forget_next()
        if then and self.inputs_enabled and not self.desktop_open:
            then()

    def _copy_states(self, game, then):
        """Give a game its save states from before: several MB each, too slow for the interface's thread."""
        self._wait_to_open(then)
        if self._copying:               # those of another, or of this one before: it looks again after them
            return
        self._copying = True
        emu = GAME_EMULATORS[game['emu']]

        def copy():
            failed = False
            try:
                emu.own_states(self.gstore.home, game['path'])
            except Exception as e:
                print(f'[games] save states from before: {e}')
                failed = True
            self.main_call(lambda: done(failed))

        def done(failed):
            self._copying = False
            if failed and self._after_closing is then:
                self._forget_next()
                self.toast(tr('Could not set up {0}').format(emu.name), 'info', 5000)
            else:
                self._open_next()
        self.run_in_thread(copy)

    def _back_to_game(self, path):
        pid = next((p for p, a in self.running.items() if (a.get('game') or {}).get('path') == path), None)
        if pid:
            self._games_return = {'tab': self.games.tab, 'path': path}
            self.resume_app(pid)

    def open_game_menu(self):
        """Pause the game on screen and show our menu over it."""
        app = self.running.get(self.front)
        if self.inputs_enabled or self.splash.active or not app or not app.get('game'):
            return False
        if self._saving():              # frozen now it would leave the state half written
            self._save_stop.set()
            QTimer.singleShot(100, self.open_game_menu)
            return True
        if not self.game_menu.isVisible():
            emu = game_match.emulator_of(app)
            path = app['game']['path']
            self.frozen[self.front] = running.freeze(self.front, app)
            self._write_frozen()
            self.game_menu.open(app['name'], self.gstore.slot(path), emu.slots, keysend.available(),
                                lambda slot, app=app: self._slot_state(app, slot))
        return True

    def _game_slot(self, slot):
        app = self.running.get(self.front)
        if app and app.get('game'):
            self.gstore.set_slot(app['game']['path'], slot)

    def _game_action(self, action):
        pid, app = self.front, self.running.get(self.front)
        if action in ('save', 'load') and not self.game_menu.states:
            self.game_menu.say(tr('Needs access to the keyboard device'))
            return
        if action == 'load' and app and not self._can_load(app):
            self.game_menu.say(tr('Empty slot'))
            return
        self.game_menu.hide()
        if not app:
            return
        if action == 'quit':            # still stopped
            self.close_app()
            return
        self._thaw(pid)
        app_window.raise_app(running.process_ids(pid, app), running.window_names(app))
        if action in ('save', 'load'):         # once the game has the focus again
            emu = game_match.emulator_of(app)
            slot = self.gstore.slot(app['game']['path'])
            current = app['game'].get('slot') or slot
            app['game']['slot'] = slot
            self._write_open()
            def script(again=False):
                return emu.state_script(action, slot, slot if again else current)
            self._save_stop = threading.Event()
            self._key_thread = threading.Thread(target=self._save_state if action == 'save' else self._load_state,
                                                args=(pid, self._state_game(app['game']), slot, script, self._save_stop),
                                                daemon=True)
            self._key_thread.start()

    @staticmethod
    def _load_state(pid, game, slot, script, stop):
        time.sleep(FOCUS_S)
        for keys in script():
            keysend.send(*keys)
            time.sleep(game_states.KEY_GAP_S)

    def _save_state(self, pid, game, slot, script, stop):
        time.sleep(FOCUS_S)
        try:
            done = game_states.save(self.gstore.home, game, slot, script, keysend.send, stop)
        except Exception as e:
            print(f'[games] save state: {e}')
            done = False
        if done is False:
            print(f'[games] state not saved: slot {slot} of {game["path"]}')
            self.state_failed.emit(pid)

    def _saving(self):
        """A state is being saved, or loaded: the game must keep running and in front."""
        return self._key_thread is not None and self._key_thread.is_alive()

    def _finish_saving(self):
        """Before a game is closed: let it end what it is writing."""
        if self._saving():
            self._save_stop.set()
            self._key_thread.join(SAVE_END_S)

    def _state_not_saved(self, pid):
        """Tell it over the game, where the user is."""
        if pid == self.front and pid in self.running and not self.inputs_enabled:
            self._key_thread = None             # it has ended: it was its last word
            if self.open_game_menu():
                self.game_menu.say(tr('The state could not be saved'))

    def _can_load(self, app):
        game = self._state_game(app['game'])
        blind = GAME_EMULATORS[game['emu']].needs_code and not game['id']
        return blind or self.gstore.slot(game['path']) in game_states.saved(self.gstore.home, game)

    def _state_game(self, game):
        """The game with the code its save states are named after: the one its emulator told,
        else the one read from the disc, which not every kind of file gives."""
        code = self.gstore.code(game['path']) or game.get('id')
        if code is None:                    # started by an earlier version
            code = identify.sniff(game['path']).get('id', '')
        return dict(game, id=code)

    def _slot_state(self, app, slot):
        """(time, picture) of the state of a running game in a slot, or None when it is empty."""
        game = self._state_game(app['game'])
        found = game_states.saved(self.gstore.home, game).get(slot)
        if not found:
            return None
        return found[1], game_states.picture(self.gstore.home, game, slot, found[0])

    def _show_games_again(self):
        """The games screen, where it was, in case Home closed it while the game was open."""
        ret = getattr(self, '_games_return', None)
        if ret and not self.games.isVisible():
            self.games.open(ret['tab'], select=ret['path'])

    @staticmethod
    def _app_env():
        """The environment for an app: without what is only for the launcher."""
        env = os.environ.copy()
        for var in ['PYTHONHOME', 'PYTHONPATH', 'PYTHONEXECUTABLE', 'PYTHONUSERBASE',
                    '_PYTHON_SYSCONFIGDATA_NAME', '_PYTHON_PROJECT_BASE', 'VIRTUAL_ENV',
                    'NOTIFY_SOCKET', 'WATCHDOG_USEC', 'WATCHDOG_PID']:
            env.pop(var, None)
        venv_bin = str(BASE_DIR / 'venv' / 'bin')
        env['PATH'] = os.pathsep.join(p for p in env.get('PATH', '').split(os.pathsep) if p != venv_bin)
        return env

    def launch_entry(self, app, extra_command=None, note=''):
        """Launch any {'name', 'path'} entry and track it until it exits. `note` is
        shown under its name while it opens."""
        if not self.inputs_enabled:
            return
        self._forget_next()
        if self.closing and game_match.emulator_of(app):        # the emulator of a game still closing
            self._wait_to_open(lambda: self.launch_entry(app, extra_command, note))
            return
        if not extra_command:
            # already open, maybe from outside the list
            pid = next((p for p, a in self.running.items()
                        if (a.get('name'), a.get('path')) == (app.get('name'), app.get('path'))), None)
            if pid:
                self.resume_app(pid)
                return
        try:
            cmd = extra_command or self._get_launch_command(app['path'])
            print(f"Launching: {app['name']}\n   Command: {cmd}")
            single_instance.close_leftovers(cmd)
            env = self._app_env()
            names = set(running.window_names(app))
            self._thaw(*[p for p, a in self.running.items() if names & set(running.window_names(a))])
            app_window.start()      # before the app opens its window
            emu = GAME_EMULATORS.get(app['game']['emu']) if app.get('game') else None
            slug = re.sub(r'[^a-z0-9]+', '-', app['name'].lower()).strip('-')
            log = CACHE_DIR / (f'game-{emu.id}.log' if emu else f'app-{slug}.log')
            if not emu and log.exists():
                log.replace(log.with_suffix('.previous.log'))    # the one that hung, after reopening it
            # a game's tells whether it started; an app's, why it got stuck
            with open(log, 'wb') as output:
                process = subprocess.Popen(cmd, shell=True, stdout=output, stderr=output,
                                           start_new_session=True, env=env)
            self.running[process.pid] = app
            if emu:
                self.gstore.count_play(app['game']['path'])
                self.game_clock[process.pid] = playtime.Clock(self.gstore, app['game']['path'])
                self.game_watch[process.pid] = game_health.Watch(emu, log)
            self.front = process.pid
            self._write_open()
            if app in self.apps:
                name = app.get('name')
                self.recents = [name] + [n for n in self.recents if n != name]
                self.save_config()
            self.disable_inputs()
            if self.home.ambient:
                self.home.set_ambient(False)
            if self.panel.is_open:
                self.panel.close(silent=True)
            self.player.close()
            self.background_manager.pause_for_app_focus()
            self.media.active = False
            # Splash until the app's window takes the focus (or a timeout)
            shown = dict(app, note=note) if note else app
            self.splash.start(shown)
            self.splash_overlay.show_app(shown)
            self._splash_timeout.start(SPLASH_TIMEOUT_MS)
            self._watch_processes()
            self._write_state()
        except Exception as e:
            print(f"Launch error: {e}")
            if not self.running:
                app_window.stop()
            self.splash.stop()
            self.splash_overlay.fade_out()
            self.toast(tr('Could not open {0}').format(app.get('name')), 'info', 4000)
            self.enable_inputs()

    def _finish_launch(self):
        """The app window is up (or the splash timed out): get out of the way."""
        if not self.splash.active:
            return
        self._splash_timeout.stop()
        self.splash.stop()
        if not self.running:
            return
        # the launcher stays behind the app: nothing to see when it closes
        QTimer.singleShot(SETTLE_MS, self.splash_overlay.fade_out)
        if IS_LINUX:
            self._watch_focus()
        self._write_state()

    def _watch_focus(self):
        if self.focus_check_timer:
            self.focus_check_timer.stop()
        self._focus_ticks = 0
        self.focus_check_timer = QTimer(self)
        self.focus_check_timer.timeout.connect(self.check_window_focus)
        QTimer.singleShot(1500, lambda: self.focus_check_timer and self.focus_check_timer.start(500))

    def _get_launch_command(self, path):
        """The shell command for an app entry: a command, a script or a .desktop file."""
        path = str(path).strip()
        if path.endswith('.sh') and os.path.isfile(path):
            return f'bash {shlex.quote(path)}'
        if not path.endswith('.desktop'):
            return path
        lines = Path(path).read_text(encoding='utf-8', errors='replace').splitlines()
        command = next((ln[5:] for ln in lines if ln.startswith('Exec=')), '')
        command = ' '.join(re.sub(r'%[a-zA-Z]', '', command).split())      # field codes: no files to pass
        if not command:
            raise ValueError(f'no Exec line in {path}')
        return command

    def _watch_processes(self):
        if not self.process_check_timer:
            self.process_check_timer = QTimer(self)
            self.process_check_timer.timeout.connect(self.check_launched_process)
            self.process_check_timer.start(1000)

    def check_launched_process(self):
        for pid, app in list(self.running.items()):
            # the command that opened an adopted app is gone: look for the app
            alive = running.process_ids(pid, app) if pid in self.adopted else running.alive(pid)
            if not alive:
                self.on_app_closed(pid)
                continue
            if app.get('game'):
                self._tick_clock(pid, app)
            watch = self.game_watch.get(pid)
            failed = watch and watch.failed()
            if watch and watch.code:
                self.gstore.set_code(app['game']['path'], watch.code)
            if failed:
                self.game_clock.pop(pid, None)          # that was not playing
                self.close_app(app, silent=True)
                self._game_did_not_start(app)
            elif watch and watch.over():
                del self.game_watch[pid]

    def check_window_focus(self):
        # the launcher got the focus back while an app runs: treat as "back home"
        if self.inputs_enabled or not self.isActiveWindow() or self.splash.active or self.game_menu.isVisible():
            self._focus_ticks = 0
            return
        if self.desktop_open:
            # right after leaving, the launcher may still have the focus
            if time.monotonic() - self._desktop_since > DESKTOP_GRACE_S:
                self.close_desktop()
            return
        self._focus_ticks += 1
        if self._focus_ticks >= FOCUS_GRACE_TICKS:
            self._bring_front()

    def on_app_closed(self, pid):
        on_screen = pid == self.front and not self.inputs_enabled and not self.desktop_open
        app = self.running.get(pid, {})
        game = app.get('game')
        watch = self.game_watch.get(pid)
        failed = watch is not None and watch.early()       # nobody asked it to leave
        if failed:
            self.game_clock.pop(pid, None)
        self._forget_app(pid)
        if on_screen:
            if game:
                self._show_games_again()
            # an app may leave to let its installer ask for the password
            self._restore_launcher(in_front=not kiosk.password_prompt())
        if failed:
            self._game_did_not_start(app)

    def _tick_clock(self, pid, app):
        """Time played counts only with the game on screen and running."""
        clock = self.game_clock.get(pid)
        if not clock:           # also a game left open by an earlier launcher
            clock = self.game_clock[pid] = playtime.Clock(self.gstore, app['game']['path'])
        clock.tick(pid == self.front and not self.inputs_enabled and not self.desktop_open
                   and pid not in self.frozen)

    def _game_did_not_start(self, app):
        print(f"[games] did not start: {app['name']}")
        self.gstore.count_play(app['game']['path'], -1)
        self.games.update()
        path = app['game']['path']
        self.notify(f'game:{path}', tr('{0} could not start').format(app['name']), icon='info',
                    action='game', arg=path)

    def _forget_app(self, pid):
        app = self.running.get(pid)
        clock = self.game_clock.pop(pid, None)
        if clock:
            clock.stop()
        if app and app.get('game'):
            self.games.set_games(self.games.games)
        if pid == self.front:
            self.game_menu.hide()
        self._thaw(pid)
        self.running.pop(pid, None)
        self.game_watch.pop(pid, None)
        self.adopted.discard(pid)
        self._write_open()
        if pid == self.cast_pid:
            self.cast_pid, self._cast_next = None, None
        if pid == self.front:
            self.front = None
            if self.focus_check_timer and not self.desktop_open:
                self.focus_check_timer.stop()
        if not self.running:
            # a moment later, so the closing window is not animated either
            QTimer.singleShot(800, self._stop_app_window)
            if self.process_check_timer:
                self.process_check_timer.stop()
                self.process_check_timer = None
        self.home.rebuild()
        self._write_state()

    def _restore_launcher(self, in_front=True):
        self._splash_timeout.stop()
        self.splash.stop()
        self.splash_overlay.fade_out()
        if in_front:
            window.bring_back(self)
        self.home.rebuild()
        self.background_manager.resume_from_app_focus()
        self.media.active = True
        self.media.poke()
        self.enable_inputs()
        self.note_activity()
        self._write_state()
        if in_front:
            QTimer.singleShot(100, self._refocus_home)

    def _app_still_in_front(self):
        """Home was pressed, but the launcher could not take the screen from the app."""
        return self.front in self.running and self.front not in self.frozen and not self.isActiveWindow()

    def _bring_front(self):
        """Show the launcher while the apps keep running (Home)."""
        self.game_menu.hide()
        if self.focus_check_timer:
            self.focus_check_timer.stop()
        self._restore_launcher()
        self.home.go_home()
        app = self.running.get(self.front)
        if app:
            # a key of its own for games: their gender differs from that of apps
            text = (tr('{0} is still running · press OK on it to return') if app.get('game')
                    else tr('{0} is still open · press OK on it to return'))
            self.toast(text.format(app['name']), 'apps', 3500)

    def resume_app(self, pid=None):
        """Back to an open app: the given one or the last used."""
        pid = pid or self.front or next(reversed(self.running), None)
        if not self.inputs_enabled or pid not in self.running:
            return
        self._forget_next()
        app = self.running[pid]
        self.front = pid
        self._saver_app = None
        self._thaw(pid)
        if self.home.ambient:
            self.home.set_ambient(False)
        if self.panel.is_open:
            self.panel.close(silent=True)
        self.disable_inputs()
        self.background_manager.pause_for_app_focus()
        self.media.active = False
        app_window.start()
        if not app_window.raise_app(running.process_ids(pid, app), running.window_names(app)):
            self.showMinimized()
        self._watch_focus()
        self._write_state()

    # ================================================================== kiosk lock
    @property
    def lock_keys(self):
        return self.config_data.get('lock_keys', kiosk.installed_as_kiosk())

    @property
    def kiosk_locked(self):
        """The user is to stay in the launcher: always, but in desktop mode."""
        return self.lock_keys and not self.desktop_open

    def set_lock_keys(self, on):
        self.set_option('lock_keys', on)
        self.sync_kiosk()
        self.check_key_lock()

    def start_kiosk(self):
        app_window.guard_prompts(True)
        self._kiosk_timer = QTimer(self)
        self._kiosk_timer.timeout.connect(self.sync_kiosk)
        self._kiosk_timer.start(kiosk.ASK_MS)
        self.sync_kiosk()
        QTimer.singleShot(20000, self.check_key_lock)

    def sync_kiosk(self):
        locked = self.kiosk_locked
        kiosk.ask(locked)
        self.screen_corners.set(locked)
        self._sync_system_osd()
        self.sync_panels()
        self._unfocused = self._unfocused + 1 if self._lost_focus() else 0
        if self._unfocused >= 2:
            self._take_focus_back()

    def _lost_focus(self):
        """Something else took the screen with no app open."""
        return (self.kiosk_locked and not self.running and self.inputs_enabled and not self.isActiveWindow()
                and not (SelfUpdate.installing or self.splash.active or QApplication.activeModalWidget())
                and not kiosk.password_prompt())

    def _take_focus_back(self):
        self._unfocused = 0
        window.bring_back(self)

    def _guard_focus(self):
        """The keyboard cannot be locked while a key is held: right after desktop mode, an
        Alt+Tab with Alt still down gets through. What it brought does not stay."""
        if self._back_since is None or time.monotonic() - self._back_since > BACK_GUARD_S:
            return
        if self._lost_focus():
            self._take_focus_back()

    def sync_panels(self):
        """The desktop's panels are only for desktop mode. Without the lock the user may
        switch to other windows, so there they are hidden just while an app is in front."""
        hidden = not self.desktop_open and (self.lock_keys or not self.inputs_enabled)
        if hidden != self._panels_hidden:
            self._panels_hidden = hidden
            app_window.hide_panels(hidden)

    def check_key_lock(self):
        """The input service may need installing, or updating."""
        if self.lock_keys and not kiosk.available():
            self.notify('keylock', tr('Keyboard lock unavailable'), tr('Asks for the password'), 'lock',
                        'install_system', tag=self.version)
        else:
            self.forget_notice('keylock')

    def emergency_desktop(self):
        """Ctrl+Alt+Esc held: to the desktop from anywhere, past the PIN only
        if parental control is off."""
        if self.locked or self.desktop_open:
            return
        if not self.parental_control.is_enabled:
            self.open_desktop()
            return
        if not self.inputs_enabled:
            self._bring_front()
        self.panel.open(atv_settings.pin_page(self, tr('Required to go to the desktop.'), self.open_desktop))

    # ================================================================== desktop mode
    # The only way out of the launcher: what it opened is closed, the keyboard is
    # free and the desktop, already running behind, is shown. Bringing the
    # launcher back (taskbar, its icon, Home) ends it.
    def request_desktop(self):
        """Settings > Desktop: the PIN if parental control is on, and a warning
        if something is open."""
        if self.parental_control.is_enabled:
            self.panel.push(atv_settings.pin_page(self, tr('Required to go to the desktop.'), self._confirm_desktop))
        else:
            self._confirm_desktop()

    def _confirm_desktop(self):
        if not self.running:
            self.open_desktop()
            return
        self.panel.confirm(tr('Go to the desktop?'), tr('Everything open will be closed'), tr('Continue'),
                           self.open_desktop, icon='desktop')

    def open_desktop(self):
        """Without questions: they are asked by request_desktop."""
        if self.desktop_open or self.locked:
            return
        # first: closing apps and screens must not ask for the focus again, a
        # request that would arrive later and bring the window back
        self.desktop_open = True
        self._forget_next()
        self._desktop_since = time.monotonic()
        self.disable_inputs()
        self.close_all_apps()
        running.close_keyboard()
        self._close_screens()
        if self.home.ambient:
            self.home.set_ambient(False)
        self._desktop_flag().write_text('')
        self.sync_kiosk()               # the keyboard is free from now on
        self.splash.stop()
        self.splash_overlay.fade_out()
        self.background_manager.pause_for_app_focus()
        self.media.active = False
        app_window.stop()               # desktop windows keep their size
        self.showMinimized()
        app_window.show_desktop()
        self._watch_focus()
        self._write_state()

    def close_desktop(self):
        self.desktop_open = False
        self._desktop_flag().unlink(missing_ok=True)
        self.sync_kiosk()
        if self.focus_check_timer:
            self.focus_check_timer.stop()
        self._restore_launcher()
        self.home.go_home()
        self._back_since = time.monotonic()
        QTimer.singleShot(150, self._guard_focus)       # it may have been lost already

    @staticmethod
    def _desktop_flag():
        """There while in desktop mode, so a restart of the launcher stays in it.
        Not kept over a reboot."""
        return runtime_dir() / 'freetvlauncher-desktop'

    def close_app(self, app=None, silent=False):
        """Close an open app: the given one or the one on screen."""
        pid = self.pid_of(app) if app else self.front
        if pid not in self.running:
            return
        app = self.running[pid]
        on_screen = pid == self.front and not self.inputs_enabled and not self.desktop_open
        stopped = []
        if app.get('game'):
            self._finish_saving()
            # stopped until the launcher covers it: its window would flash white
            stopped = self.frozen.pop(pid, None) or running.freeze(pid, app)
        else:
            self._thaw(pid)             # a frozen app cannot close itself
            try:
                QTimer.singleShot(CLOSE_GRACE_MS, running.terminate(pid, app))
            except Exception as e:
                print(f"close app: {e}")
        self._forget_app(pid)
        if stopped:
            self._end_game(pid, app, stopped, wait=on_screen or self.desktop_open)
        if on_screen:
            if app.get('game'):
                self._show_games_again()
            self._restore_launcher()
            self.home.go_home()
        if not silent:
            text = tr('{0} was closed') if app.get('game') else tr('{0} closed')
            self.toast(text.format(app.get('name')), 'close')

    # A game is asked to end, for it may write its memory cards only then, and the
    # next one waits for it: they share their settings.
    def _end_game(self, pid, app, stopped, wait):
        if not self.closing:
            QTimer.singleShot(CLOSING_TICK_MS, self._check_closing)
        self.closing[pid] = running.Closing(pid, app, stopped, CLOSE_GRACE_MS / 1000)
        self.frozen[pid] = stopped
        if wait:
            self._write_frozen()
        else:
            self._ask_to_end(pid)

    def _ask_to_end(self, pid):
        self.closing[pid].ask()
        self.frozen.pop(pid, None)
        self._write_frozen()

    def _check_closing(self):
        covered = self.isActiveWindow() and not self.isMinimized()
        for pid, closing in list(self.closing.items()):
            if closing.asked is None and (covered and closing.covered or closing.covered_by_now()):
                self._ask_to_end(pid)
            closing.covered = covered       # since the last time: it has been drawn by now
            if closing.over():
                del self.closing[pid]
        if self.closing:
            QTimer.singleShot(CLOSING_TICK_MS, self._check_closing)
            return
        if not self.running:
            QTimer.singleShot(800, self._stop_app_window)
        self._open_next()

    def _stop_app_window(self):
        if not self.running and not self.closing:
            app_window.stop()

    def close_all_apps(self):
        for app in list(self.running.values()):
            self.close_app(app, silent=True)

    # ================================================================== control socket (remote scripts)
    def control_state(self):
        if self.inputs_enabled and self.isActiveWindow() and not self.isMinimized():
            return 'foreground'
        return 'app' if self.running and not self.desktop_open else 'background'

    def control_info(self):
        """Diagnostics for `freetvlauncher-ctl info` (one JSON line)."""
        def g(w):
            r = w.geometry()
            return [r.x(), r.y(), r.width(), r.height()]
        vl = self.video_wallpaper_manager.surface
        return json.dumps({
            'version': VERSION, 'state': self.control_state(), 'window': g(self),
            'fullscreen': self.isFullScreen(), 'home': g(self.home), 'central': g(self.centralWidget()),
            'video': g(vl) if vl else None, 'video_enabled': self.video_wallpaper_manager.enabled,
            'wallpaper': self.background_manager.active_mode,
            'app': (self.running.get(self.front) or {}).get('name'),
            'running': [a.get('name') for a in self.running.values()], 'app_in_background': self.app_in_background, 'desktop': self.desktop_open,
            'youtube': self.yt.source, 'youtube_rows': [r['title'] for r in self.yt.rows], 'source_rows': self.sources.keys(),
            'media': (self.media.current or {}).get('title'), 'sleep_timer_min': self.sleep_timer_left(),
            'locked': self.locked, 'apps': len(self.apps),
            'cast': {'services': self.cast.services, 'name': self.cast.state.name, 'error': self.cast.error,
                     'accepting': self.cast.state.accepting, 'playing': self.cast.state.playing},
            'auto_sleep': {'minutes': self.auto_sleep.minutes, 'service': self.auto_sleep.available(),
                           'idle_s': int(self.auto_sleep.idle_seconds() or 0), 'busy': self.auto_sleep.reason}})

    def _write_state(self):
        self._sync_cast()
        try:
            (runtime_dir() / 'freetvlauncher-state').write_text(self.control_state() + '\n')
        except Exception:
            pass

    def on_control_command(self, cmd):
        print(f"[ctl] {cmd}")
        # Home and the like wait for the password dialog; the ways to the desktop do not
        if cmd not in ('desktop', 'desktop-ask', 'desktop-toggle') and not self.desktop_open and kiosk.password_prompt():
            return
        if cmd in ('home', 'quick') and time.monotonic() < getattr(self, 'ignore_home_until', 0):
            return                              # the button just chosen in Settings, not a Home
        if self.locked and cmd.split(' ')[0] in ('resume', 'launch', 'video'):
            return                              # the PIN comes first
        if cmd in ('show', 'home', 'close'):    # the Home button, in any of its ways
            self._forget_next()
        if cmd == 'show':                      # Home over an app: launcher on top, apps keep running
            if self.desktop_open:
                self.close_desktop()
            elif self._cast_on_screen():        # stopped behind, it would leave the phone waiting
                self.stop_cast_youtube()
            elif not self.inputs_enabled:
                self.games.hide()               # Home goes home, not to the games behind
                self._bring_front()
                self._suspend_apps()
            else:
                window.bring_back(self)
                self.home.go_home()
        elif cmd == 'close':                    # Home held over an app: close it
            if self.desktop_open:
                self.close_desktop()
            elif not self.inputs_enabled or self._app_still_in_front():
                self.close_app()
            else:
                window.bring_back(self)
        elif cmd == 'desktop-ask':              # Ctrl+Alt+Esc held
            self.emergency_desktop()
        elif cmd == 'desktop-toggle':           # a remote's input button
            if self.desktop_open:
                self.close_desktop()
            else:
                self.emergency_desktop()
        elif cmd == 'home':                     # Home short press while in the launcher
            self._saver_app = None
            self._close_screens()
            self.home.set_ambient(False)
            self.home.go_home()
        elif cmd == 'quick':
            if self.inputs_enabled:
                self.open_quick_settings()
        elif cmd == 'keyboard':                  # Menu long-press over an X11 app
            if not self.open_game_menu() and not self.isActiveWindow():
                QProcess.startDetached(sys.executable, ['-m', 'modules.keyboard.x11'],
                                       str(Path(__file__).resolve().parent))
        elif cmd == 'desktop':
            self.open_desktop()
        elif cmd == 'resume':
            self.resume_app()
        elif cmd.startswith('launch '):          # freetvlauncher-ctl launch <app name>
            name = cmd[7:].strip().lower()
            idx = next((i for i, a in enumerate(self.apps) if a.get('name', '').lower() == name), None)
            if idx is not None and self.inputs_enabled:
                self.launch_app(idx)
        elif cmd.startswith('video '):           # freetvlauncher-ctl video <youtube id>
            vid = cmd[6:].strip()
            if vid and self.inputs_enabled:
                self.open_youtube_video({'id': vid, 'title': ''})

    def changeEvent(self, ev):
        super().changeEvent(ev)
        if ev.type() == QEvent.Type.ActivationChange:
            if self.isActiveWindow():
                if self._freeze_later:
                    self._freeze_later = False
                    QTimer.singleShot(0, self._freeze_apps)
                if self.panel.is_open:
                    self.panel.setFocus()
                elif self.player.isVisible():
                    self.player.setFocus()
                elif self.search.isVisible():
                    self.search.setFocus()
                elif self.store.isVisible():
                    self.store.setFocus()
                elif self.games.isVisible():
                    self.games.setFocus()
                else:
                    self.home.setFocus()
                if self.desktop_open:           # back from the desktop: lock without delay
                    QTimer.singleShot(0, self.check_window_focus)
            elif self.splash.active:
                # the launched app's window took the focus
                QTimer.singleShot(200, self._finish_launch)
            elif self._back_since is not None:
                QTimer.singleShot(150, self._guard_focus)
            self._sync_system_osd()
            self._write_state()
        elif ev.type() == QEvent.Type.WindowStateChange:
            self._write_state()

    # ================================================================== YouTube
    def youtube_settings(self):
        c = self.config_data
        return {'enabled': c.get('youtube_rows', True), 'use_account': c.get('youtube_use_account', True),
                'show_subscriptions': c.get('youtube_subscriptions', True),
                'show_topics': c.get('youtube_topics', False),
                'channels': c.get('youtube_channels') or []}

    def refresh_youtube(self, manual=False):
        self.yt.refresh()
        if manual:
            self.toast(tr('Refreshing YouTube suggestions…'), 'refresh')

    def youtube_app(self):
        """The YouTube app of the list, else the one installed on this computer."""
        for a in self.apps:
            if 'rocks.shy.vacuumtube' in a.get('path', '').lower():
                return a
        found = next((a for a in installed_apps.scan_installed()
                      if a['desktop_id'].lower() == 'rocks.shy.vacuumtube.desktop'), None)
        return found and {'name': 'YouTube', 'path': found['path'], 'category': 'Media'}

    @staticmethod
    def youtube_command(app, link):
        """The shell command that opens a link in the YouTube app. The link may come from the network."""
        path, link = app['path'], shlex.quote(link)
        if re.search(r'@@u\s+@@', path):
            return re.sub(r'@@u\s+@@', lambda _: f'@@u {link} @@', path)
        return f'{path} {link}'

    def open_youtube_video(self, video):
        app = self.youtube_app()
        if app is None:
            self.toast(tr('Install YouTube to watch videos'), 'info', 4000)
            return
        cmd = self.youtube_command(app, f"https://www.youtube.com/watch?v={video['id']}")

        def play():
            if self.is_running(app):
                self.close_app(app, silent=True)
                QTimer.singleShot(1800, lambda: self.launch_entry(app, extra_command=cmd))
            else:
                self.launch_entry(app, extra_command=cmd)
        self._when_online(app.get('name'), play)

    def open_source_item(self, item):
        """A card of a row that another app provides: run the command it came with."""
        cmd = self.sources.command(item)
        if not cmd:
            return
        app = self.source_app(cmd[0], self.sources.sources[item['src']]['name'])

        def go():
            pid = self.pid_of(app)
            if pid:
                # already open: the app takes the order itself, a second window would be wrong
                try:
                    subprocess.Popen(cmd, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                                     stderr=subprocess.DEVNULL, start_new_session=True, env=self._app_env())
                except OSError as e:
                    print(f"Launch error: {e}")
                    self.toast(tr('Could not open {0}').format(app.get('name')), 'info', 4000)
                    return
                self.resume_app(pid)
            else:
                self.launch_entry(app, extra_command=shlex.join(cmd))
        self._when_online(app.get('name'), go)

    def source_app(self, exe, name):
        """The entry of the list that runs `exe`, else one made for it (kept, so it is found open)."""
        for a in self.apps:
            try:
                if shlex.split(a.get('path', '') or ' ')[:1] == [exe]:
                    return a
            except ValueError:          # a file with an apostrophe in its name
                pass
        made = self._source_apps.setdefault(exe, {'name': name, 'path': shlex.quote(exe), 'category': 'Media'})
        return made

    # ================================================================== from the phone
    def start_cast(self):
        """Announce what Settings says, or nothing."""
        c = self.config_data
        services = [s for s in ('youtube', 'media') if c.get(f'cast_{s}')]
        self._cast_retry.stop()
        if not services:
            self.cast.stop()
            self.cast.error = ''
            return
        device = cast.identity(c)
        if c.get('cast_uuid') != device:
            c['cast_uuid'] = device
            self.save_config()
        self._sync_cast()
        _bg(Volume.get, lambda now: now and self.cast.transport.sound(*now))
        if not self.cast.start(device, self.cast_name(), services):
            self._cast_retry.start(CAST_RETRY_MS)

    def cast_name(self):
        return self.config_data.get('cast_name') or cast.default_name()

    @property
    def can_cast(self):
        return not (self.locked or self.desktop_open or self.session_ending)

    def _cast_on_screen(self):
        return (self.cast_pid is not None and self.cast_pid == self.front and not self.inputs_enabled
                and not self.desktop_open and self.cast_pid not in self.frozen)

    def _sync_cast(self):
        """What the network threads may know."""
        self.cast.state.accepting = self.can_cast
        self.cast.state.playing = self._cast_on_screen()

    def _close_screens(self):
        if self.panel.is_open:
            self.panel.close(silent=True)
        for screen in (self.player, self.search, self.store, self.games):
            if screen.isVisible():
                screen.close()

    def cast_youtube(self, params):
        """A phone asks for YouTube. With its pairing code both meet there, and the
        phone gives the orders."""
        if not self.can_cast or kiosk.password_prompt():
            return
        app = self.youtube_app()
        if app is None:
            self.notify('cast', tr('Install YouTube to watch videos'), icon='info')
            return
        self.forget_notice('cast')
        link = dial.link(params)
        # the same app, maybe opened from outside the list
        pid = next((p for p, a in self.running.items() if a.get('path') == app['path']), None)
        wait = CAST_STARTING_S - (time.monotonic() - self._cast_since)
        if pid is not None and pid == self.cast_pid and wait > 0:
            self._cast_next = params            # only the last one counts
            self._cast_wait.start(int(wait * 1000))
            return
        print(f'[cast] YouTube, {"already open" if pid else "opening"}')
        self._saver_app = None              # what was behind the screensaver stays there
        if not self.inputs_enabled and pid != self.front:
            self._bring_front()
            # an open YouTube would get the pause that is for the others
            (self._suspend_apps if pid is None else self._freeze_apps)()
        command = self.youtube_command(app, link) if link else None
        if pid is None:
            self._close_screens()
            self.launch_entry(app, extra_command=command, note=tr('From your phone'))
            pid = self.front if self.running.get(self.front) is app else None
            self._cast_since = time.monotonic()
        else:
            if self.inputs_enabled:
                self._close_screens()
                self.resume_app(pid)
            if command:             # it hands the link to the open one, and ends
                subprocess.Popen(command, shell=True, env=self._app_env(), start_new_session=True,
                                 stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        self.cast_pid = pid
        self._sync_cast()

    def on_cast_order(self, name, value):
        """An order of a phone for the player."""
        if name == 'load':
            self.cast.transport.taken()
            self.cast_media(value)
        elif name == 'pause':
            self.player.set_paused(value)
        elif name == 'stop':
            self.player.close()
            self._player_changed()          # it may have been closed already
        elif name == 'seek':
            self.player.seek(value)
        elif name == 'volume':
            self._cast_level = value
            if not self._cast_volume_wait.isActive():
                self._cast_volume_wait.start()
        elif name == 'mute':
            _bg(lambda: Volume.get()[1] == value or Volume.toggle_mute(), lambda _: self._cast_volume())

    def _cast_volume(self):
        _bg(Volume.get, lambda now: now and (self.cast.transport.sound(*now), self.osd.show_level(*now)))

    def cast_media(self, item):
        if not self.can_cast or kiosk.password_prompt():
            self.cast.transport.update(dlna.STOPPED)
            return
        print(f"[cast] {item['kind'] or 'file'}")
        self._saver_app = None
        if not self.inputs_enabled:
            if self._cast_on_screen():
                self.stop_cast_youtube()
            else:
                self._bring_front()
                self._suspend_apps()
        if not self.player.isVisible():
            self._close_screens()
            self.home.set_ambient(False)
            self.background_manager.pause_for_app_focus()
        if self.player.open(item['url'], item['title'], item['artist'], item['kind']):
            window.bring_back(self)
        else:
            self.toast(tr('It cannot be played'), 'info', 4000)
            self.cast.transport.update(dlna.STOPPED, failed=True)
            self._player_closed()

    def _player_changed(self):
        p = self.player
        self.cast.transport.update({'playing': dlna.PLAYING, 'paused': dlna.PAUSED,
                                    'loading': dlna.LOADING}.get(p.state, dlna.STOPPED), p.position, p.duration)

    def _player_closed(self):
        if self.inputs_enabled and not self.desktop_open:
            self.background_manager.resume_from_app_focus()
        self.note_activity()
        self._refocus_home()

    def _cast_again(self):
        params, self._cast_next = self._cast_next, None
        if params is not None:
            self.cast_youtube(params)

    def stop_cast_youtube(self):
        """The phone stops it."""
        if self._cast_on_screen():
            self.close_app(self.running[self.cast_pid], silent=True)

    # ================================================================== media / volume
    def _on_media(self, info):
        self.home.set_media(info)
        if info and info.get('art'):
            QTimer.singleShot(0, lambda: self._fetch_media_art(info['art']))

    def media_art_path(self, m):
        url = (m or {}).get('art') or ''
        if url.startswith('file://'):
            p = url[7:]
            return p if os.path.exists(p) else None
        return self._media_art.get(url)

    def _fetch_media_art(self, url):
        if not url.startswith('http') or url in self._media_art:
            return
        import hashlib
        import urllib.request
        dst = CACHE_DIR / 'media_art' / (hashlib.md5(url.encode()).hexdigest() + '.img')
        dst.parent.mkdir(parents=True, exist_ok=True)

        def work():
            try:
                if not dst.exists():
                    dst.write_bytes(urllib.request.urlopen(url, timeout=8).read())
                self._media_art[url] = str(dst)
            except Exception as e:
                print(f"[media] art: {e}")
        _bg(work, lambda _: self.home.update())

    def media_command(self, action):
        m = self.media.current
        if not m:
            self.toast(tr('Nothing is playing'), 'music')
            return
        MediaWatcher.command(m['service'], action)
        QTimer.singleShot(400, self.media.poke)

    def change_volume(self, delta, mute=False):
        """In the background: with the sound server busy each order takes seconds."""
        self._volume_orders.append(None if mute else delta)
        if not self._volume_busy:
            self._next_volume_order()

    def _next_volume_order(self):
        """One at a time; the steps of a held key that piled up go together."""
        orders = self._volume_orders
        self._volume_busy = bool(orders)
        if not orders:
            return
        delta = orders.pop(0)
        while delta is not None and orders and orders[0] is not None:
            delta += orders.pop(0)

        def done(result):
            if result:
                self.osd.show_level(*result)
            self._next_volume_order()
        _bg(Volume.toggle_mute if delta is None else lambda: (Volume.step(delta), False), done)

    def _on_volume_changed(self, level, muted):
        self.cast.transport.sound(level, muted)
        # otherwise the desktop shows its own indicator
        if not self.system_osd.hidden:
            return
        if self.isActiveWindow():
            self.osd.show_level(level, muted)
        else:
            self.volume_overlay.show_level(level, muted)

    def _sync_system_osd(self):
        if not hasattr(self, 'system_osd') or self.system_osd.closed:
            return
        locked = self.kiosk_locked
        if locked:
            self.shell_osd.hide()
        else:
            self.shell_osd.restore()
        # stays hidden behind apps only if the keys keep working without us;
        # under the lock it does, with or without our indicator
        keeps_keys = self.system_osd.keeps_keys
        if self.isActiveWindow() or keeps_keys and (locked or self.volume_overlay.available):
            self.system_osd.hide()
        else:
            self.system_osd.restore()

    def _refresh_system_osd(self):
        if not self.system_osd.closed:
            self.system_osd.refresh()
            self.shell_osd.refresh()

    # ================================================================== sleep timer
    def set_sleep_timer(self, minutes):
        self._sleep_timer.stop()
        self._sleep_warn.stop()
        if not minutes:
            self.sleep_deadline = None
            self.toast(tr('Timer off'), 'timer_off')
        else:
            self.sleep_deadline = time.time() + minutes * 60
            self._sleep_timer.start(minutes * 60 * 1000)
            if minutes > 1:
                self._sleep_warn.start((minutes - 1) * 60 * 1000)
            action = tr('will sleep') if self.config_data.get('sleep_timer_action', 'shutdown') == 'sleep' else tr('will shut down')
            self.toast(tr('The computer {0} in {1} min').format(action, minutes), 'timer')
        self.home.update()

    def sleep_timer_left(self):
        if not self.sleep_deadline:
            return None
        return max(0, int((self.sleep_deadline - time.time()) // 60) + 1)

    def _sleep_timer_warning(self):
        action = tr('will sleep') if self.config_data.get('sleep_timer_action', 'shutdown') == 'sleep' else tr('will shut down')
        msg = tr('The computer {0} in 1 minute. Cancel it in Quick settings > Timer.').format(action)
        self.toast(msg, 'timer', 8000)
        try:   # visible over any app (Plasma notification)
            subprocess.Popen(['notify-send', '-u', 'critical', '-a', 'FreeTVLauncher', '-i', 'chronometer',
                              tr('Timer'), msg])
        except Exception:
            pass

    def _sleep_timer_fired(self):
        self.sleep_deadline = None
        self.power_action('sleep' if self.config_data.get('sleep_timer_action', 'shutdown') == 'sleep' else 'shutdown')

    # ================================================================== auto sleep
    def _downloading(self):
        return bool(self.store.busy or Updates.running or SelfUpdate.installing)

    def _working(self):
        return self._downloading() or self.player.playing

    def _silent_processes(self):
        """The launcher itself and the apps paused in the background."""
        return [os.getpid()] + [p for pids in self.frozen.values() for p in pids]

    def _on_resume(self):
        # a timer set before sleeping would fire late, at the wrong moment
        if self.sleep_deadline:
            self.set_sleep_timer(0)
        self.note_activity()
        self.cast.refresh()
        self.weather.resume()
        _bg(system_settings.waking_remote, lambda mac: mac and self.remote_wake.watch(mac))

    # ================================================================== power
    def power_action(self, action):
        self._forget_next()
        if action != 'sleep' and (self.running or self.closing):
            self.close_all_apps()
            QTimer.singleShot(CLOSE_APPS_MS, lambda: self.power_action(action))
            return
        cmds = {
            'restart': [["systemctl", "reboot"]],
            'shutdown': [["systemctl", "poweroff"]],
            'sleep': [["systemctl", "suspend"],
                      ["dbus-send", "--system", "--print-reply", "--dest=org.freedesktop.login1",
                       "/org/freedesktop/login1", "org.freedesktop.login1.Manager.Suspend", "boolean:true"]],
        }[action]
        for cmd in cmds:
            try:
                if subprocess.call(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL) == 0:
                    return
            except FileNotFoundError:
                continue
        self.toast(tr('The power action could not be completed'), 'power', 4000)

    def idle_for_update(self, seconds=300):
        """Nobody is using the TV: a restart would go unnoticed."""
        return (self.isActiveWindow() and self.inputs_enabled and not self.running
                and not (self.desktop_open or self.locked or self.panel.is_open or self.search.isVisible()
                         or self.splash.active or self.sleep_deadline or self.home.menu
                         or self.store.isVisible() or self.store.busy or self.games.isVisible()
                         or self.player.isVisible()
                         or self.home.moving is not None or self.home.moving_row or QApplication.activeModalWidget())
                and (self.home.ambient or time.monotonic() - self.last_input >= seconds))

    def restart_launcher(self):
        self.save_config()
        atv_settings.restart(self)

    # ================================================================== parental control (boot lock)
    def boot_lock(self):
        pc = self.parental_control
        if not (pc.is_enabled and pc.is_configured):
            return
        self.locked = True
        self._sync_cast()
        self.home.hide()
        self.panel.locked = True
        self.panel.open(atv_settings.boot_lock_page(self))

    def unlock(self):
        self.locked = False
        self.panel.locked = False
        self.panel.close(silent=True, force=True)
        self.home.show()
        self.home.setFocus()
        self._sync_cast()

    # ================================================================== keys / lifecycle
    def keyPressEvent(self, ev):
        if self.panel.is_open:
            self.panel.setFocus()
            self.panel.keyPressEvent(ev)
        elif self.player.isVisible():
            self.player.setFocus()
            self.player.keyPressEvent(ev)
        elif self.search.isVisible():
            self.search.setFocus()
            self.search.keyPressEvent(ev)
        elif self.store.isVisible():
            self.store.setFocus()
            self.store.keyPressEvent(ev)
        elif self.games.isVisible():
            self.games.setFocus()
            self.games.keyPressEvent(ev)
        else:
            self.home.setFocus()
            self.home.keyPressEvent(ev)

    def keyReleaseEvent(self, ev):
        if not (self.panel.is_open or self.player.isVisible() or self.search.isVisible() or self.store.isVisible() or self.games.isVisible()):
            self.home.keyReleaseEvent(ev)

    def _wait_closing(self):
        """Leaving: the games just closed end first, or are killed when their time is up."""
        for closing in list(self.closing.values()):
            while not closing.over():
                time.sleep(0.05)

    def cleanup(self, restarting=False):
        self._leaving = True
        for closing in list(self.closing.values()):
            closing.ask()
        self._thaw(*list(self.frozen))      # first: nothing that fails below may leave them stopped
        self._covers_waiting.clear()
        if getattr(self, '_cast_retry', None):
            self._cast_retry.stop()
        if getattr(self, 'player', None):
            self.player.close()             # before the wallpaper it gives way to
        if getattr(self, '_kiosk_timer', None):
            self._kiosk_timer.stop()
            kiosk.ask(False)
            self.screen_corners.set(False)
            app_window.guard_prompts(False)
            if not restarting:
                app_window.hide_panels(False)
        for clock in getattr(self, 'game_clock', {}).values():
            try:
                clock.save()
            except OSError as e:
                print(f"cleanup game clock: {e}")
        app_window.stop()
        for name in ('sound_manager', 'background_manager', 'video_wallpaper_manager', 'gamepad'):
            obj = getattr(self, name, None)
            try:
                if obj:
                    obj.cleanup()
            except Exception as e:
                print(f"cleanup {name}: {e}")
        try:
            self.parental_control.note_waits()
        except Exception as e:
            print(f"cleanup parental_control: {e}")
        try:
            self.auto_sleep.close()
        except Exception as e:
            print(f"cleanup auto_sleep: {e}")
        try:
            self.cursor.close()
        except Exception as e:
            print(f"cleanup cursor: {e}")
        try:
            self.system_osd.close()
            self.shell_osd.close()
        except Exception as e:
            print(f"cleanup system_osd: {e}")
        for name in ('cast', 'media', 'volume_watch', 'volume_overlay', 'splash_overlay', 'weather'):
            try:
                getattr(self, name).stop()
            except Exception:
                pass
        try:
            self.ctl.close()
            (runtime_dir() / 'freetvlauncher-state').unlink(missing_ok=True)
        except Exception:
            pass
        self._wait_closing()
        if self.cover_worker and self.cover_worker.isRunning():
            self.cover_worker.wait(1000)

    def closeEvent(self, event):
        # closed by the window manager (a shortcut, a click): not while locked.
        # Quitting from the launcher, a signal or the end of the session are.
        if event.spontaneous() and self.kiosk_locked and not self.session_ending:
            event.ignore()
            return
        self.cleanup()
        event.accept()


def keep_going(kind, error, trace):
    """An error in a timer or a key: PyQt would end the whole launcher for it."""
    print('Error: ' + ''.join(traceback.format_exception(kind, error, trace)), file=sys.stderr, flush=True)


def leave(launcher, app):
    """Quit, whatever goes wrong while cleaning up: else the shutdown waits for a launcher that stays."""
    try:
        launcher.cleanup()
    finally:
        app.quit()


def main():
    sys.excepthook = keep_going
    # Shared GL contexts: the mpv video wallpaper is a QOpenGLWidget child of
    # this window; sharing avoids a context switch on every repaint.
    QApplication.setAttribute(Qt.ApplicationAttribute.AA_ShareOpenGLContexts, True)
    # opened again while running (its icon): bring that one back
    if single_instance.show_running():
        tell_systemd('READY=1')             # leaving is no failure to start
        return
    app = QApplication(sys.argv)
    app.setApplicationName('FreeTVLauncher')
    icon_path = Path(ASSETS_DIR) / 'icons' / 'logo48.png'
    if icon_path.exists():
        app.setWindowIcon(QIcon(str(icon_path)))
    launcher = FreeTVLauncher()
    launcher.show()
    launcher.home.setFocus()
    launcher.activateWindow()
    launcher.boot_lock()
    # mpv must be embedded only once the window is visible
    QTimer.singleShot(150, launcher.background_manager.start_deferred)
    app.commitDataRequest.connect(lambda _: setattr(launcher, 'session_ending', True))
    watchdog = Watchdog(launcher)
    launcher.start_kiosk()
    if launcher._desktop_flag().exists():       # restarted while in desktop mode
        QTimer.singleShot(1000, launcher.open_desktop)

    # Clean shutdown on SIGTERM/SIGINT (systemctl stop/restart). A periodic
    # no-op timer lets the Python interpreter run signal handlers while Qt's
    # event loop is in control.
    import signal

    def _quit(*_):
        print("Signal received, shutting down")
        watchdog.stopping()
        QTimer.singleShot(0, lambda: leave(launcher, app))
    signal.signal(signal.SIGTERM, _quit)
    signal.signal(signal.SIGINT, _quit)
    tick = QTimer()
    tick.timeout.connect(lambda: None)
    tick.start(300)
    code = app.exec()
    os._exit(code)   # skip slow interpreter/mpv teardown; state is already saved


if __name__ == '__main__':
    main()
