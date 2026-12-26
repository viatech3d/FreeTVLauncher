import json
import subprocess
import tempfile
import threading
import unittest
from pathlib import Path
from unittest import mock

from PyQt6.QtCore import QEvent, QObject, Qt, pyqtSignal
from PyQt6.QtGui import QKeyEvent
from PyQt6.QtWidgets import QApplication, QWidget

from modules.atv import home, services, settings, system_settings as sysset, theme
from modules.atv.panel import Item, Page, SidePanel
from modules.i18n import tr

app = QApplication.instance() or QApplication([])
MISSING = FileNotFoundError('no such program')
SLOW = subprocess.TimeoutExpired('program', 2)


def result(text='', code=0):
    return subprocess.CompletedProcess([], code, stdout=text, stderr='')


def programs(**answers):
    """subprocess.run with these programs only; an exception is raised, a function called."""
    def run(cmd, **_):
        answer = answers.get(cmd[0], MISSING)
        if callable(answer):
            answer = answer(cmd)
        if isinstance(answer, Exception):
            raise answer
        return answer
    return mock.patch('subprocess.run', side_effect=run)


def now(work, done=None):
    """_bg without a thread."""
    try:
        answer = work()
    except Exception:
        answer = None
    if done:
        done(answer)


class Watch(QObject):
    changed = pyqtSignal(int, bool)


class SettingsCase(unittest.TestCase):
    def setUp(self):
        self.L = L = mock.MagicMock()
        L.config_data = {}
        L.volume_watch = Watch()
        self.parent = QWidget()
        L.panel = self.panel = SidePanel(self.parent, theme.Scale(1920, 1080))
        patch = mock.patch.object(sysset, '_bg', now)
        patch.start()
        self.addCleanup(patch.stop)
        for reading in ('NETWORK', 'VOLUME', 'SOUND', 'DISPLAY'):
            if hasattr(settings, reading):
                getattr(settings, reading).__init__(getattr(settings, reading).read)
        Item.invalidate_all()

    def open(self, page):
        self.panel.open(page)
        page.refresh()      # `now` answers before the page is on screen
        return page

    def press(self, key):
        self.panel.keyPressEvent(QKeyEvent(QEvent.Type.KeyPress, key, Qt.KeyboardModifier.NoModifier))

    def toasts(self):
        return [c.args[0] for c in self.L.toast.call_args_list]


class VolumeWithoutProgramsTest(unittest.TestCase):
    def test_the_level_is_unknown(self):
        for fault in (MISSING, SLOW, result('Failure: No such entity\n', 1)):
            with self.subTest(fault), programs(wpctl=fault, pactl=fault):
                self.assertIsNone(services.Volume.get())

    def test_muting_does_not_raise(self):
        for fault in (MISSING, SLOW):
            with self.subTest(fault), programs(wpctl=fault, pactl=fault):
                self.assertIsNone(services.Volume.toggle_mute())

    def test_a_refused_level_is_not_taken_as_set(self):
        with programs(wpctl=result('', 1), pactl=result('', 1)), self.assertRaises(RuntimeError):
            services.Volume.set(30)

    def test_a_step_from_an_unknown_level_changes_nothing(self):
        with programs() as run, self.assertRaises(RuntimeError):
            services.Volume.step(5)
        self.assertFalse([c for c in run.call_args_list if 'set-volume' in c.args[0] or 'set-sink-volume' in c.args[0]])

    def test_pactl_takes_over_and_unmutes(self):
        with programs(pactl=result()) as run:
            self.assertEqual(services.Volume.set(30), 30)
        self.assertIn(['pactl', 'set-sink-mute', '@DEFAULT_SINK@', '0'], [c.args[0] for c in run.call_args_list])


class QuickSettingsTest(SettingsCase):
    def tile(self, title):
        return next(i for i in settings.quick_settings(self.L).items if i.title == title)

    def test_without_sound_the_volume_is_not_zero(self):
        with programs():
            tile = self.tile(tr('Volume'))
            tile.subtitle
            Item.invalidate_all()
            self.assertEqual(tile.subtitle, tr('Unavailable'))

    def test_the_german_month_keeps_its_capital(self):
        with mock.patch.object(home, 'MONTHS', ['Dezember'] * 12), programs():
            self.assertIn('Dezember', settings.quick_settings(self.L).desc())

    def test_a_slow_program_does_not_stop_the_interface(self):
        ui, asked = threading.get_ident(), []
        with mock.patch.object(sysset, '_bg'), \
                programs(wpctl=lambda c: asked.append(threading.get_ident()) or result('Volume: 0.40\n')):
            self.tile(tr('Volume')).subtitle
        self.assertNotIn(ui, asked)


class VolumePageTest(SettingsCase):
    def test_without_sound_there_is_no_slider(self):
        with programs():
            page = self.open(settings.volume_page(self.L))
        self.assertEqual([i.kind for i in page.items], ['info', 'page'])
        self.assertEqual(page.items[0].subtitle, tr('Unavailable'))

    def test_a_change_that_fails_is_told(self):
        with programs(wpctl=lambda c: result('Volume: 0.40\n') if 'get-volume' in c else result('', 1)):
            self.open(settings.volume_page(self.L))
            self.press(Qt.Key.Key_Right)
        self.assertEqual(self.toasts(), [tr('Could not change the volume')])
        self.L.osd.show_level.assert_not_called()

    def test_quick_presses_go_one_at_a_time_and_all_count(self):
        level, waiting = [40], []

        def wpctl(c):
            if 'set-volume' in c:
                level[0] = round(float(c[3]) * 100)
            return result(f'Volume: {level[0] / 100}\n')
        with programs(wpctl=wpctl):
            self.open(settings.volume_page(self.L))
            with mock.patch.object(sysset, '_bg', side_effect=lambda work, done: waiting.append((work, done))):
                for _ in range(4):
                    self.press(Qt.Key.Key_Right)
                self.assertEqual((level[0], len([w for w in waiting if w[1]])), (40, 1))
                while waiting:
                    now(*waiting.pop(0))
        self.assertEqual(level[0], 60)

    def late_reading(self, press):
        """The page opens with 40 known; `press` comes before the end of its first reading, also 40."""
        waiting = []
        settings.VOLUME.set((40, False))
        with programs(wpctl=result('Volume: 0.40\n')):
            with mock.patch.object(sysset, '_bg', side_effect=lambda work, done: waiting.append((work, done))):
                page = settings.volume_page(self.L)
            first = [w for w in waiting if w[0] == settings.Volume.get]
            self.assertEqual(len(first), 1)
            self.open(page)
            press()
            now(*first[0])
        return page.items[0].value()

    def test_the_first_reading_does_not_undo_a_press(self):
        with mock.patch.object(settings.Volume, 'step', return_value=45):
            self.assertEqual(self.late_reading(lambda: self.press(Qt.Key.Key_Right)), 45)

    def test_the_first_reading_does_not_undo_the_volume_keys(self):
        self.assertEqual(self.late_reading(lambda: self.L.volume_watch.changed.emit(70, False)), 70)

    def test_the_first_reading_counts_if_the_press_failed(self):
        def press():
            settings.VOLUME.set((10, False))        # what was known was old
            self.press(Qt.Key.Key_Right)
        with mock.patch.object(settings.Volume, 'step', side_effect=OSError):
            self.assertEqual(self.late_reading(press), 40)

    def test_it_follows_the_volume_keys(self):
        with programs(wpctl=result('Volume: 0.40\n')):
            page = self.open(settings.volume_page(self.L))
        self.L.volume_watch.changed.emit(70, False)
        self.assertEqual(page.items[0].value(), 70)
        self.panel.close(silent=True)
        self.assertEqual(self.L.volume_watch.receivers(self.L.volume_watch.changed), 0)


class NetworkTest(SettingsCase):
    def test_the_state_is_asked_untranslated(self):
        with programs(nmcli=result()) as run:
            settings._devices()
        self.assertEqual(run.call_args.kwargs['env']['LC_ALL'], 'C.UTF-8')

    def test_a_name_with_a_colon(self):
        with programs(nmcli=result('wlan0:wifi:connected:Casa\\: 5G\n')):
            self.assertEqual(settings.network_summary(), 'Wi‑Fi: Casa: 5G')

    def wifi(self, code, times=1, saved='Casa'):
        """Choose the network `times` times; the connection ends with `code`."""
        waiting = []
        with programs(nmcli=lambda c: result(f'{saved}\n' if 'NAME' in c else ':Casa:80:WPA2\n')), \
                mock.patch.object(settings.QTimer, 'singleShot', side_effect=lambda ms, fn: waiting.append(fn)), \
                mock.patch.object(settings.subprocess, 'Popen') as popen:
            popen.return_value.poll.return_value = popen.return_value.returncode = code
            page = self.open(settings.wifi_page(self.L))
            for _ in range(times):
                page.items[1].on()
            yield popen
            waiting[0]()

    def test_choosing_it_twice_connects_once(self):
        for popen in self.wifi(0, times=2):
            self.assertEqual(popen.call_count, 1)

    def test_the_password_is_not_asked_over_another_page(self):
        for _ in self.wifi(4):
            other = Page('other', items=[Item('info', 'x')])
            self.panel.push(other)
        self.assertIs(self.panel.stack[-1], other)


    def test_after_switching_wifi_on_the_page_shows_the_network_when_it_joins(self):
        waiting, listing = [], ['wlan0:wifi:disconnected:\n']
        with programs(nmcli=lambda c: result('enabled\n' if 'radio' in c else listing[0])), \
                mock.patch.object(settings.QTimer, 'singleShot', side_effect=lambda ms, fn: waiting.append((ms, fn))), \
                mock.patch.object(settings.subprocess, 'Popen'):
            page = self.open(settings.network_page(self.L))
            page.items[0].on()
            before = [i.subtitle for i in page.items]
            for ms, fn in waiting:
                if ms > 1200:       # nmcli needs some seconds to join
                    listing[0] = 'wlan0:wifi:connected:Casa\n'
                fn()
            self.assertNotEqual([i.subtitle for i in page.items], before)

    def test_wifi_pressed_twice_goes_back(self):
        """nmcli takes a while: the state read in between is still the old one."""
        waiting = []
        with programs(nmcli=lambda c: result('enabled\n' if 'radio' in c else 'wlan0:wifi:disconnected:\n')), \
                mock.patch.object(settings.QTimer, 'singleShot', side_effect=lambda ms, fn: waiting.append((ms, fn))), \
                mock.patch.object(settings.subprocess, 'Popen') as popen:
            page = self.open(settings.network_page(self.L))
            shown = []
            for _ in range(2):
                self.press(Qt.Key.Key_Return)
                shown.append(page.items[0].value())
            self.assertEqual([c.args[0][-1] for c in popen.call_args_list], ['off', 'on'])
            self.assertEqual(shown, [False, True])
            self.press(Qt.Key.Key_Return)
            for _, fn in sorted(waiting, key=lambda w: w[0]):
                fn()
            self.assertTrue(page.items[0].value())      # it was not obeyed: what is read counts again


SCREEN = {'name': 'HDMI-1', 'modes': {(1920, 1080, 60.0): 'a', (1280, 720, 60.0): 'b'}, 'current': (1920, 1080, 60.0),
          'mode_id': 'a', 'hdr': False, 'hdr_capable': True, 'rgb': 0, 'overscan': 0, 'scale': 1, 'max_bpc': None}


class SlowProgramTest(SettingsCase):
    PAGES = (settings.network_page, settings.wifi_page, sysset.audio_output_page, sysset.display_page,
             sysset.resolution_page, sysset.refresh_page, sysset.rgb_page, sysset.overscan_page)

    def later(self):
        waiting = []
        patch = mock.patch.object(sysset, '_bg', side_effect=lambda work, done=None: waiting.append((work, done)))
        patch.start()
        self.addCleanup(patch.stop)
        return waiting

    def test_the_pages_open_before_their_programs_answer(self):
        for make in self.PAGES:
            with self.subTest(make.__name__), programs() as run:
                waiting = self.later()
                page = self.open(make(self.L))
                run.assert_not_called()
                self.assertIn(tr('Loading…'), [i.title for i in page.items])
                while waiting:
                    now(*waiting.pop(0))
                run.assert_called()
                self.assertNotIn(tr('Loading…'), [i.title for i in page.items])

    def test_an_answer_that_always_changes_is_not_asked_for_ever(self):
        waiting, signal = self.later(), iter(range(100))
        with programs(nmcli=lambda c: result(f':Casa:{next(signal)}:WPA2\n')):
            self.panel.open(settings.wifi_page(self.L))
            now(*waiting.pop(0))
        self.assertEqual(waiting, [])
        self.assertEqual(self.panel.stack[-1].items[1].title, 'Casa')

    def test_what_changed_while_it_was_asked_is_asked_again(self):
        waiting = self.later()
        with mock.patch.object(sysset, 'display_state', return_value=SCREEN):
            self.panel.open(sysset.overscan_page(self.L))
            self.panel.refresh()
            now(*waiting.pop(0))
        self.assertEqual(len(waiting), 1)

    def test_a_mode_is_tried_once_and_only_on_its_page(self):
        with mock.patch.object(sysset, 'display_state', return_value=SCREEN), \
                mock.patch.object(sysset, 'try_display_change') as change:
            page = self.open(sysset.resolution_page(self.L))
            waiting = self.later()
            page.items[1].on()
            page.items[1].on()
            self.assertEqual(len(waiting), 1)
            now(*waiting.pop())
            change.assert_called_once()
            page.items[1].on()
            self.panel.close(silent=True)
            now(*waiting.pop())
            change.assert_called_once()


class RestoreTest(SettingsCase):
    def setUp(self):
        super().setUp()
        self.L.parental_control.is_enabled = False

    def test_nothing_is_saved_over_the_restored_copy(self):
        with tempfile.TemporaryDirectory() as folder:
            L, folder = self.L, Path(folder)
            L.backup_dir, L.user_data_dir, L.config_file = folder, folder, folder / 'config.json'
            copy = folder / 'launcher_apps-20260101-000000.json'
            copy.write_text('{"apps": []}')
            L.save_config = lambda: L.config_file.write_text('{"apps": ["before"]}')
            L.panel = mock.MagicMock()
            with mock.patch.object(settings, 'QTimer'):
                settings.restore_page(L).items[0].on()
                L.panel.confirm.call_args.args[3]()
            L.save_config()
            self.assertEqual(L.config_file.read_text(), copy.read_text())

    def failed_restore(self, broken):
        """The copy of the file whose name starts with `broken` ends halfway."""
        real = settings.shutil.copy

        def copy(source, target):
            if Path(source).name.startswith(broken):
                Path(target).write_text('{')
                raise OSError('disk full')
            return real(source, target)
        with tempfile.TemporaryDirectory() as folder:
            L, folder = self.L, Path(folder)
            L.backup_dir, L.user_data_dir, L.config_file = folder / 'backups', folder, folder / 'config.json'
            L.backup_dir.mkdir()
            (L.backup_dir / 'launcher_apps-20260101-000000.json').write_text('{"apps": []}')
            (L.backup_dir / 'key_mappings-20260101-000000.json').write_text('{"back": 1}')
            before = {'config.json': '{"apps": ["before"]}', 'key_mappings.json': '{"back": 2}'}
            for name, text in before.items():
                (folder / name).write_text(text)
            save = L.save_config
            L.panel = mock.MagicMock()
            with mock.patch.object(settings, 'QTimer') as timer, \
                    mock.patch.object(settings.shutil, 'copy', side_effect=copy):
                settings.restore_page(L).items[0].on()
                try:
                    L.panel.confirm.call_args.args[3]()
                except OSError:
                    pass            # keep_going() leaves the launcher running
            self.assertEqual({p.name: p.read_text() for p in folder.iterdir() if p.is_file()}, before)
        self.assertEqual(self.toasts(), [tr('Could not read the backup: {0}').format('disk full')])
        timer.singleShot.assert_not_called()
        self.assertIs(L.save_config, save)

    def test_a_copy_restored_by_halves_changes_nothing(self):
        for broken in ('key_mappings-', 'launcher_apps-'):
            with self.subTest(broken):
                self.L.toast.reset_mock()
                self.failed_restore(broken)

    def test_restarting_the_launcher_does_not_leave_it_half_closed(self):
        from FreeTVLauncher import FreeTVLauncher
        for step, code in (('cleanup', None), ('execv', 1)):
            with self.subTest(step), mock.patch('os.execv') as execv, mock.patch('os._exit') as leave, \
                    mock.patch('sys.stderr'):
                L = mock.MagicMock()
                (L.cleanup if step == 'cleanup' else execv).side_effect = OSError('broken')
                FreeTVLauncher.restart_launcher(L)
                L.save_config.assert_called_once_with()
                execv.assert_called_once()
                self.assertEqual([c.args[0] for c in leave.call_args_list], [code] if code else [])

    def test_the_restart_is_told_as_one(self):
        with mock.patch.object(settings.os, 'execv') as execv, \
                mock.patch.object(settings, 'tell_systemd', create=True) as tell:
            settings.restart(self.L)
        execv.assert_called_once()
        self.L.cleanup.assert_called_once_with(restarting=True)
        self.assertIn('WATCHDOG_USEC', tell.call_args.args[0])

    def test_it_restarts_although_the_cleanup_fails(self):
        self.L.cleanup.side_effect = RuntimeError('broken')
        with mock.patch.object(settings.os, 'execv') as execv, mock.patch.object(settings.os, '_exit') as leave, \
                mock.patch.object(settings, 'tell_systemd') as tell, mock.patch('sys.stderr'):
            settings.restart(self.L)
        execv.assert_called_once()
        tell.assert_called_once()
        leave.assert_not_called()

    def test_if_it_cannot_restart_it_ends_as_a_failure(self):
        """It cannot go on: nothing would be saved. systemd starts it again."""
        with mock.patch.object(settings.os, 'execv', side_effect=OSError('no memory')), \
                mock.patch.object(settings.os, '_exit') as leave, \
                mock.patch.object(settings, 'tell_systemd'), mock.patch('sys.stderr'):
            settings.restart(self.L)
        leave.assert_called_once_with(1)


class WallpaperTest(SettingsCase):
    def test_the_quality_has_the_name_of_its_page(self):
        self.L.background_manager.mode, self.L.video_wallpaper_manager.quality = 'video', 'auto'
        self.L.video_wallpaper_manager.interval_seconds = 600
        page = settings.wallpaper_page(self.L)
        self.assertEqual(next(i.subtitle for i in page.items if i.title == tr('Quality')), tr('Automatic'))


class SlowPhotoFolderTest(SettingsCase):
    """A network folder takes long to look through: never in the thread of the interface."""

    def setUp(self):
        super().setUp()
        self.waiting, self.reads = [], []
        patch = mock.patch.object(sysset, '_bg', side_effect=lambda work, done: self.waiting.append((work, done)))
        patch.start()
        self.addCleanup(patch.stop)
        patch = mock.patch('modules.slideshow.scan_folders', side_effect=self.scan)
        patch.start()
        self.addCleanup(patch.stop)
        bm = self.bm = self.L.background_manager
        bm.mode, bm.folders, bm.wallpaper_folder, bm.image = 'slideshow', ['/net/trips'], '/pictures', ''
        bm.interval_s, bm.online_sources = 60, []
        bm.origin.return_value = 'folders'
        bm.candidate_folders.side_effect = lambda: self.scan(None) and ['/net/trips', '/pictures']
        bm.photo_count.side_effect = lambda mode=None: len(self.scan(None))

    def scan(self, folders, limit=None):
        self.reads.append(folders)
        return ['/net/trips/sea.jpg', '/net/trips/sun.jpg']

    def answer(self):
        """The reading ends."""
        waiting, self.waiting = self.waiting, []
        for work, done in waiting:
            now(work, done)

    def shown(self, page):
        self.panel.open(page)
        self.assertEqual(self.reads, [])
        return [f'{i.title} {i.subtitle or ""}' for i in page.items]

    def test_the_wallpaper_page(self):
        page = settings.wallpaper_page(self.L)
        self.assertTrue(any(tr('Loading…') in x for x in self.shown(page)))
        self.answer()
        label = next(i.subtitle for i in page.items if i.title == tr('Photo folders'))
        self.assertIn(tr('{0} photos').format(2), label)

    def test_the_folders_page(self):
        page = settings.photo_folders_page(self.L)
        self.assertTrue(any('trips' in x and tr('Loading…') in x for x in self.shown(page)))
        self.answer()
        folders = [(i.title, i.subtitle) for i in page.items if i.kind == 'check']
        self.assertEqual([t for t, _ in folders], ['trips', 'pictures'])
        self.assertTrue(all(tr('{0} photos').format(2) in s for _, s in folders))

    def test_a_folder_added_by_hand(self):
        page = settings.photo_folders_page(self.L)
        self.panel.open(page)
        self.answer()
        for exists in (True, False):
            with self.subTest(exists), mock.patch.object(settings.Path, 'is_dir', return_value=exists) as look:
                self.bm.set_folders.reset_mock()
                self.L.toast.reset_mock()
                page.items[0].on()
                self.panel.stack[-1].on_done('/net/other')
                look.assert_not_called()
                self.answer()
                look.assert_called_once()
                if exists:
                    self.bm.set_folders.assert_called_once_with(['/net/trips', '/net/other'])
                    self.L.toast.assert_not_called()
                else:
                    self.bm.set_folders.assert_not_called()
                    self.assertEqual(self.L.toast.call_args.args[0], tr('That folder does not exist'))

    def test_the_image_page(self):
        page = settings.image_page(self.L)
        self.assertEqual(self.shown(page), [tr('Loading…') + ' '])
        self.answer()
        self.assertEqual([i.title for i in page.items], ['sea', 'sun'])

    def test_choosing_the_type(self):
        settings.set_wallpaper_mode(self.L, 'slideshow')
        self.assertEqual(self.reads, [])
        self.answer()
        self.assertEqual(self.toasts(), [])

    def test_no_photos_is_told_unless_another_type_was_chosen(self):
        self.bm.photo_count.side_effect = lambda mode=None: 0
        settings.set_wallpaper_mode(self.L, 'slideshow')
        self.answer()
        self.assertEqual(self.toasts(), [tr('No photos in the chosen folders')])
        self.L.toast.reset_mock()
        settings.set_wallpaper_mode(self.L, 'slideshow')
        self.bm.mode = 'image'
        self.answer()
        self.assertEqual(self.toasts(), [])


class ResetTest(SettingsCase):
    def test_background_and_video_go_back_too(self):
        from modules.video import VideoWallpaper
        L, bm = self.L, mock.MagicMock()
        L.background_manager = bm
        vm = L.video_wallpaper_manager = VideoWallpaper(None, {}, bm)
        first = vm.get_config()
        vm.quality, vm.interval_seconds = '4k', 3600
        settings.reset_settings(L, mock.Mock())
        self.assertEqual(vm.get_config(), first)
        bm.load_config.assert_called_with({})

    def test_what_is_running_hears_of_it(self):
        L = self.L
        L.config_data.update(auto_sleep_minutes=60, cast_youtube=True)
        settings.reset_settings(L, mock.Mock())
        L.auto_sleep.set_minutes.assert_called_once_with(settings.DEFAULT)
        for told in (L.start_cast, L.note_activity, L.refresh_youtube):
            told.assert_called_once_with()


class BackupTest(SettingsCase):
    """The rows of the System page, with the real backup and files."""
    NOT_SAVED = tr('Could not save the settings. Check the disk space')

    def setUp(self):
        super().setUp()
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        L, self.folder = self.L, Path(folder.name)
        L.parental_control.is_enabled = False
        L.backup_dir, L.user_data_dir = self.folder / 'backups', self.folder
        L.config_file = self.folder / 'config.json'
        L.config_file.write_text('{"apps": ["old"]}')
        (self.folder / 'key_mappings.json').write_text('{"back": 1}')
        L.config_data = {'apps': ['new'], 'auto_sleep_minutes': 60}
        L._save_failing = False
        L.save_config.side_effect = lambda: L.config_file.write_text(json.dumps(L.config_data))

    def fail_to_save(self):
        """As the launcher does: nothing is raised, and it was already told."""
        self.L._save_failing = True
        self.L.save_config.side_effect = None

    def choose(self, title):
        self.open(Page(tr('System'), items=[i for i in settings.system_page(self.L).build() if i.title == title]))
        self.panel.stack[-1].items[0].on()

    def reset(self):
        self.choose(tr('Reset settings'))
        self.panel.stack[-1].items[0].on()

    def copies(self):
        folder = self.L.backup_dir
        return {p.name.split('-')[0]: p.read_text() for p in folder.iterdir()} if folder.exists() else {}

    def assert_not_reset(self):
        self.assertEqual(self.L.config_data, {'apps': ['new'], 'auto_sleep_minutes': 60})
        self.L.background_manager.load_config.assert_not_called()
        self.L.auto_sleep.set_minutes.assert_not_called()
        self.assertEqual(self.copies(), {})
        self.assertEqual(self.toasts(), [self.NOT_SAVED])

    def test_a_backup_has_what_was_just_saved(self):
        self.choose(tr('Back up'))
        self.assertEqual(json.loads(self.copies()['launcher_apps']), self.L.config_data)
        self.assertEqual(self.copies()['key_mappings'], '{"back": 1}')
        self.assertEqual(self.toasts(), [tr('Backup created')])

    def test_without_saving_there_is_no_backup_and_it_is_told_again(self):
        self.fail_to_save()
        self.choose(tr('Back up'))
        self.assertEqual(self.copies(), {})
        self.assertEqual(self.toasts(), [self.NOT_SAVED])

    def test_a_reset_leaves_a_copy_of_before(self):
        self.reset()
        self.assertEqual(json.loads(self.copies()['launcher_apps']), {'apps': ['new'], 'auto_sleep_minutes': 60})
        self.assertEqual(self.L.config_data, {'apps': ['new']})
        self.assertEqual(self.toasts(), [tr('Backup created'), tr('Settings reset')])

    def test_without_saving_nothing_is_reset(self):
        self.fail_to_save()
        self.reset()
        self.assert_not_reset()

    def test_a_copy_by_halves_is_removed_and_nothing_is_reset(self):
        real = settings.shutil.copy
        for broken in ('config', 'key_mappings'):
            def copy(source, target):
                if Path(source).name.startswith(broken):
                    Path(target).write_text('{')
                    raise OSError('disk full')
                return real(source, target)
            with self.subTest(broken), mock.patch.object(settings.shutil, 'copy', side_effect=copy):
                self.L.toast.reset_mock()
                try:
                    self.reset()
                except OSError:
                    pass            # keep_going() leaves the launcher running
                self.assert_not_reset()

    def test_a_language_that_is_not_saved_does_not_restart(self):
        self.fail_to_save()
        self.L.config_data['language'] = 'es'
        with mock.patch.object(settings.i18n, 'configured', return_value='es'):
            for code in (0, 1):         # automatic, and the first one of the list
                self.L.toast.reset_mock()
                with mock.patch.object(settings.i18n, 'available', return_value={'fr': 'Français'}):
                    settings.language_page(self.L).build()[code].on()
                self.assertEqual(self.L.config_data['language'], 'es')
                self.assertEqual(self.toasts(), [self.NOT_SAVED])
        self.L.restart_launcher.assert_not_called()

    def test_a_saved_language_restarts(self):
        with mock.patch.object(settings.i18n, 'configured', return_value='es'), \
                mock.patch.object(settings.i18n, 'available', return_value={'fr': 'Français'}):
            settings.language_page(self.L).build()[1].on()
        self.assertEqual(json.loads(self.L.config_file.read_text())['language'], 'fr')
        self.L.restart_launcher.assert_called_once_with()


class ParentalTest(SettingsCase):
    def test_after_the_recovery_going_back_does_not_close_the_panel(self):
        self.L.parental_control.is_configured = self.L.parental_control.is_enabled = True
        root = self.open(Page('root', items=[Item('info', 'x')]))
        self.panel.push(settings.parental_entry(self.L))
        with mock.patch.object(settings, '_recovery', side_effect=lambda L, done: done()):
            self.panel.stack[-1].on_help()
        self.assertEqual([p.title for p in self.panel.stack], ['root', tr('Parental control')])
        self.assertIs(self.panel.stack[0], root)


class AudioOutputTest(SettingsCase):
    def test_a_refused_output_is_not_announced(self):
        sink = {'id': 5, 'name': 'usb', 'desc': 'USB', 'nick': '', 'device': 1, 'api': ''}
        with mock.patch.object(sysset, 'audio_state', return_value={'sinks': [sink], 'devices': {}, 'default': None}), \
                programs(wpctl=result('', 1)):
            self.open(sysset.audio_output_page(self.L)).items[1].on()
        self.assertEqual(self.toasts(), [tr('Could not change the audio output')])


class BluetoothTest(SettingsCase):
    def test_connecting_twice_sends_one_order(self):
        mac = '00:11:22:33:44:55'
        d = {'mac': mac, 'name': 'Mando', 'paired': True, 'connected': False, 'trusted': True, 'battery': None,
             'icon': 'gamepad', 'kind': ''}
        parent = self.open(Page('parent', items=[Item('info', 'x')]))
        with mock.patch.dict(sysset.Bluetooth.busy, {mac: 'x'}), mock.patch.object(sysset.Bluetooth, 'act') as act:
            page = sysset.bt_device_page(self.L, d, parent)
            self.panel.push(page)
            next(i for i in page.items if i.title == tr('Connect')).on()
        act.assert_not_called()


class DisplayChangeTest(SettingsCase):
    def change(self, answers):
        self.L.panel = self.panel
        self.open(Page('display', items=[Item('info', 'x')]))
        patches = (mock.patch.object(sysset, '_kscreen', side_effect=answers), mock.patch.object(sysset, 'QTimer'))
        for p in patches:
            p.start()
            self.addCleanup(p.stop)
        sysset.try_display_change(self.L, '4K', ['a'], ['b'])

    def test_a_second_ok_does_not_keep_it(self):
        self.change([True, True])
        self.press(Qt.Key.Key_Return)
        self.assertEqual(self.toasts(), [])
        with mock.patch.object(sysset.time, 'monotonic', return_value=sysset.time.monotonic() + 1):
            self.press(Qt.Key.Key_Return)
        self.assertEqual(self.toasts(), [tr('{0}: saved').format('4K')])

    def test_a_failed_way_back_is_told(self):
        self.change([True, False])
        self.panel.pop()
        self.assertEqual(self.toasts(), [tr('Could not restore the previous settings')])


class UpdatesTest(SettingsCase):
    def setUp(self):
        super().setUp()
        U = self.U = sysset.Updates
        for name, value in (('info', dict(U.info)), ('checking', False), ('running', None), ('on_checked', None)):
            patch = mock.patch.object(U, name, value)
            patch.start()
            self.addCleanup(patch.stop)

    def check(self, **found):
        with mock.patch.object(sysset, '_check_launcher', return_value={'status': 'ok'}), programs(**found):
            self.U.check()

    def test_a_failed_check_is_not_up_to_date(self):
        for fault in (SLOW, result('', 1)):
            with self.subTest(fault):
                self.check(flatpak=fault, apt=result())
                self.assertEqual(self.U.summary(), tr('Could not check for updates'))
                with programs():
                    titles = [i.title for i in self.open(sysset.updates_page(self.L)).items]
                self.assertIn(tr('Could not check for updates'), titles)

    def test_without_flatpak_it_is_up_to_date(self):
        self.check(apt=result('Listing...\n'))
        self.assertEqual(self.U.summary(), tr('Everything is up to date'))

    def test_a_page_opened_during_a_check_hears_its_end(self):
        ends = []
        with mock.patch.object(sysset, '_bg', side_effect=lambda work, done: ends.append(done)), programs():
            self.U.check()
            page = self.open(sysset.updates_page(self.L))
            self.assertEqual(page.items[0].title, tr('Checking…'))
            ends[0]({'flatpak': [], 'apt': [], 'launcher': None, 'checked': 1})
        self.assertEqual(page.items[0].title, tr('Check for updates'))

    def test_a_silent_systemctl_is_not_a_failed_update(self):
        waiting = []
        with mock.patch.object(sysset.QTimer, 'singleShot', side_effect=lambda ms, fn: waiting.append(fn)), \
                programs(systemctl=lambda c: SLOW if 'show' in c else result()):
            self.U.run_system(self.L, None)
            waiting.pop(0)()
        self.L.notify.assert_not_called()
        self.assertEqual(self.U.running, 'apt')


if __name__ == '__main__':
    unittest.main()
