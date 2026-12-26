"""Faults in the core that left the launcher frozen, deaf or half way through something."""
import json
import os
import queue
import subprocess
import tempfile
import threading
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

from PyQt6.QtCore import QObject, Qt, QThread, pyqtSignal  # noqa: E402
from PyQt6.QtWidgets import QApplication  # noqa: E402

import FreeTVLauncher as app  # noqa: E402
from modules import app_window, auto_sleep, desktop_settings, notices, parental  # noqa: E402
from modules.atv import gamepad  # noqa: E402
from modules.games.controllers import PAUSE_BUTTONS  # noqa: E402

qt = QApplication.instance() or QApplication([])
Launcher = app.FreeTVLauncher
ROOT = Path(app.__file__).resolve().parent


def wait(condition, seconds=3):
    end = time.monotonic() + seconds
    while not condition() and time.monotonic() < end:
        qt.processEvents()
        time.sleep(0.01)
    return condition()


class ConfigTest(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.file = Path(folder.name) / 'launcher_apps.json'

    def load(self, text):
        self.file.write_text(text)
        return Launcher.load_config(SimpleNamespace(config_file=self.file))

    def test_lists_that_are_not_lists(self):
        data = self.load('{"apps": null, "recents": null}')
        self.assertEqual((data['apps'], data['recents']), ([], []))
        data = self.load('{"apps": [null, {"name": "A"}], "recents": ["A", 3]}')
        self.assertEqual((data['apps'], data['recents']), ([{'name': 'A'}], ['A']))

    def test_a_broken_file_that_cannot_be_copied(self):
        with mock.patch.object(app.shutil, 'copy', side_effect=OSError('disk full')):
            self.assertEqual(self.load('{"apps": [')['apps'], [])

    def test_a_full_disk_does_not_stop_what_was_being_done(self):
        L = SimpleNamespace(config_file=self.file, config_data={}, apps=[], recents=[],
                            _save_failing=False, save_failed=mock.Mock())
        with mock.patch.object(app.os, 'replace', side_effect=OSError('disk full')):
            Launcher.save_config(L)
        L.save_failed.emit.assert_called_once_with()

    def test_parental_settings_that_are_not_a_dict(self):
        with mock.patch.object(Path, 'read_text', return_value='[]'):
            control = parental.ParentalControl(str(self.file.parent))
        self.assertEqual(control._data, {})


class ScreensTest(unittest.TestCase):
    def test_focus_goes_back_to_the_search(self):
        L = mock.MagicMock(desktop_open=False, inputs_enabled=True)
        L.panel.is_open = False
        for screen in (L.player, L.store, L.games):
            screen.isVisible.return_value = False
        L.search.isVisible.return_value = True
        Launcher._refocus_home(L)
        L.search.setFocus.assert_called_once()
        L.home.setFocus.assert_not_called()

    def test_an_apostrophe_in_a_path(self):
        other = {'name': 'B', 'path': '/usr/bin/b --tv'}
        L = mock.MagicMock(apps=[{'name': 'A', 'path': "/home/tv/It's on.sh"}, other])
        self.assertIs(Launcher.source_app(L, '/usr/bin/b', 'B'), other)

    def test_the_pin_comes_before_the_control_commands(self):
        L = mock.MagicMock(locked=True, desktop_open=False, inputs_enabled=True, apps=[{'name': 'A'}])
        with mock.patch.object(app.kiosk, 'password_prompt', return_value=False):
            for cmd in ('resume', 'launch A', 'video abc'):
                Launcher.on_control_command(L, cmd)
            L.resume_app.assert_not_called()
            L.launch_app.assert_not_called()
            L.open_youtube_video.assert_not_called()
            L.locked = False
            Launcher.on_control_command(L, 'launch A')
            L.launch_app.assert_called_once_with(0)

    def test_no_update_while_choosing_a_game(self):
        L = mock.MagicMock(running={}, desktop_open=False, locked=False, sleep_deadline=None, last_input=0)
        L.panel.is_open = L.splash.active = L.store.busy = False
        L.home.menu = L.home.moving = None
        L.home.moving_row = False
        for screen in (L.search, L.store, L.player):
            screen.isVisible.return_value = False
        for playing in (True, False):
            L.games.isVisible.return_value = playing
            self.assertEqual(bool(Launcher.idle_for_update(L, 0)), not playing)


class VolumeTest(unittest.TestCase):
    def launcher(self):
        L = mock.MagicMock(_volume_orders=[], _volume_busy=False)
        L._next_volume_order = lambda: Launcher._next_volume_order(L)
        return L

    def test_a_slow_sound_server_does_not_stop_the_screen(self):
        L, go, steps = self.launcher(), threading.Event(), []
        self.addCleanup(go.set)

        def step(delta):
            go.wait(1)
            steps.append(delta)
            return 50
        with mock.patch.object(app.Volume, 'step', side_effect=step), \
                mock.patch.object(app.Volume, 'toggle_mute', side_effect=lambda: steps.append('mute') or (50, True)):
            start = time.monotonic()
            for _ in range(3):
                Launcher.change_volume(L, 5)
            Launcher.change_volume(L, 0, mute=True)
            Launcher.change_volume(L, -5)
            self.assertLess(time.monotonic() - start, 0.5)
            go.set()
            self.assertTrue(wait(lambda: L.osd.show_level.call_count == 4))
        self.assertEqual(steps, [5, 10, 'mute', -5])        # in order and none lost

    def test_without_a_sound_command(self):
        L = self.launcher()
        with mock.patch.object(app.Volume, 'step', side_effect=FileNotFoundError('pactl')):
            Launcher.change_volume(L, 5)
            self.assertTrue(wait(lambda: not L._volume_busy))
        L.osd.show_level.assert_not_called()


class SlowWorker(QThread):
    """Stands in for the cover and BIOS downloads."""
    cover_ready = pyqtSignal(str, str)
    cover_missing = pyqtSignal(str)
    done = pyqtSignal(object)
    made = []

    def __init__(self, *args):
        super().__init__()
        self.args = args
        self.made.append(self)

    def run(self):
        self.done.emit([])
        time.sleep(0.2)


class WorkersTest(unittest.TestCase):
    def setUp(self):
        SlowWorker.made = []
        self.addCleanup(lambda: [w.wait() for w in SlowWorker.made])

    def test_covers_asked_for_during_a_download(self):
        L = mock.MagicMock(cover_worker=None, _covers_waiting=[], apps=[])
        L._start_cover_worker = lambda *a: Launcher._start_cover_worker(L, *a)
        with mock.patch.object(app, 'CoverWorker', SlowWorker):
            for name in 'ABC':
                Launcher._start_cover_worker(L, [name])
            self.assertTrue(wait(lambda: len(SlowWorker.made) == 3 and SlowWorker.made[2].isFinished()))
        self.assertEqual([w.args[1] for w in SlowWorker.made], [['A'], ['B'], ['C']])

    def test_the_bios_thread_is_kept_until_it_ends(self):
        L = mock.MagicMock(_bios_job=None)
        with mock.patch.object(app, 'BiosWorker', SlowWorker):
            Launcher.fetch_bios(L, mock.Mock(id='x'), 'http://example.invalid')
            self.assertTrue(wait(lambda: L.notify.called))
            self.assertTrue(SlowWorker.made[0].isRunning())
            self.assertIs(L._bios_job, SlowWorker.made[0])
            self.assertTrue(wait(lambda: L._bios_job is None))


class QuitTest(unittest.TestCase):
    def test_stopped_apps_go_on_whatever_fails(self):
        L = mock.MagicMock(frozen={7: [7]})
        L.player.close.side_effect = RuntimeError('player')
        with self.assertRaises(RuntimeError):
            Launcher.cleanup(L)
        L._thaw.assert_called_once_with(7)

    def test_it_quits_whatever_fails(self):
        launcher, application = mock.Mock(), mock.Mock()
        launcher.cleanup.side_effect = RuntimeError('cleanup')
        with self.assertRaises(RuntimeError):
            app.leave(launcher, application)
        application.quit.assert_called_once()


class SleepTest(unittest.TestCase):
    def test_a_check_that_fails_counts_as_busy_and_the_next_one_runs(self):
        s = mock.MagicMock(_checking=False, _asleep=0, minutes=10)
        s._slept_so_far.return_value = 0
        s.ignored.return_value = ()
        s._check = lambda ignore: auto_sleep.AutoSleep._check(s, ignore)
        with mock.patch.object(auto_sleep, 'last_input', return_value=time.monotonic() - 3600), \
                mock.patch.object(auto_sleep, 'busy_reason', side_effect=RuntimeError('odd output')):
            auto_sleep.AutoSleep.tick(s)
            self.assertTrue(wait(lambda: s._checked.emit.called), 'no answer: it never looks again')
        self.assertTrue(s._checked.emit.call_args[0][0])        # not known: the TV stays on

    def test_output_that_is_not_utf8(self):
        try:
            self.assertIn('ok', desktop_settings.run('printf', 'ok\\377') or '')
        except UnicodeDecodeError as e:
            self.fail(e)


class GamepadTest(unittest.TestCase):
    def pad(self):
        owner = QObject()
        self.addCleanup(owner.deleteLater)
        owner.inputs_enabled = True
        owner.game_menu = mock.Mock()
        owner.gstore = mock.Mock(pause_button=next(iter(PAUSE_BUTTONS)))
        pygame = mock.patch.object(gamepad, 'pygame', create=True).start()
        mock.patch.object(gamepad, 'AVAILABLE', True).start()
        mock.patch.object(gamepad.Gamepad, '_detect_pad').start()
        self.addCleanup(mock.patch.stopall)
        pygame.JOYDEVICEREMOVED = 1
        pygame.error = RuntimeError
        for name in ('UP', 'DOWN', 'LEFT', 'RIGHT'):
            setattr(pygame, f'CONTROLLER_BUTTON_DPAD_{name}', name)
        pygame.event.get.return_value = []
        pad = gamepad.Gamepad(owner)
        self.addCleanup(pad.cleanup)
        pad.js = mock.Mock()
        pad.js.get_instance_id.return_value = 4
        pad.js.get_numhats.return_value = pad.js.get_numaxes.return_value = pad.js.get_numbuttons.return_value = 0
        pad.gc = mock.Mock()
        pad.gc.get_axis.return_value = 0
        pad.gc.get_button.return_value = False
        return pad, pygame

    def test_another_pad_going_away(self):
        pad, pygame = self.pad()
        pygame.event.get.return_value = [mock.Mock(type=1, instance_id=9)]
        pad._tick()
        self.assertIsNotNone(pad.js)
        pygame.event.get.return_value = [mock.Mock(type=1, instance_id=4)]
        pad._tick()
        self.assertIsNone(pad.js)

    def test_a_d_pad_made_of_buttons(self):
        pad, _ = self.pad()
        pad.gc.get_button.side_effect = lambda b: b == 'LEFT'
        with mock.patch.object(pad, '_held', return_value=set()), mock.patch.object(pad, '_post') as post, \
                mock.patch.object(gamepad.glyphs, 'layout', return_value='xbox'), \
                mock.patch.object(gamepad.QApplication, 'activeWindow', return_value=object()):
            pad._tick()
        self.assertEqual(post.call_args_list, [mock.call(Qt.Key.Key_Left, True), mock.call(Qt.Key.Key_Left, False)])


class PowerCutTest(unittest.TestCase):
    """The new content is on the disk before it takes the place of the old one."""

    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = Path(folder.name)

    def check(self, save):
        synced, renamed = [], []
        replace = os.replace

        def fsync(fd):
            synced.append((os.fstat(fd).st_ino, os.fstat(fd).st_size))

        def rename(src, dst):
            renamed.append((os.stat(src).st_ino, os.stat(src).st_size))
            self.assertEqual(synced, renamed)
            replace(src, dst)
        with mock.patch.object(os, 'fsync', fsync), mock.patch.object(os, 'replace', rename):
            save()
        self.assertEqual(len(renamed), 1)
        self.assertGreater(renamed[0][1], 0)

    def test_config(self):
        L = SimpleNamespace(config_file=self.folder / 'launcher_apps.json', config_data={}, apps=[], recents=[])
        self.check(lambda: Launcher.save_config(L))

    def test_notices(self):
        kept = notices.Notices(self.folder / 'notices.json')
        self.check(lambda: kept.add('a', 'Title'))
        self.assertEqual(len(notices.Notices(kept.path).items), 1)


class ScreensaverStartTest(unittest.TestCase):
    """It starts 400 ms after being asked for: time enough to go somewhere else."""

    def enter(self, already=(), then=lambda L: None):
        L = mock.MagicMock(inputs_enabled=True, desktop_open=False, locked=False, _saver_app=7)
        L.home.menu = None
        for name in ('panel', 'search', 'store', 'games', 'player'):
            getattr(L, name).isVisible.return_value = name in already
        L._screens_up = lambda: Launcher._screens_up(L)
        with mock.patch.object(app.QTimer, 'singleShot') as timer:
            Launcher.start_ambient_now(L)
        then(L)
        timer.call_args.args[1]()
        return L

    def test_it_starts(self):
        for already in ((), ('games',)):        # the games stay behind the game it covers
            L = self.enter(already)
            L._enter_ambient.assert_called_once_with(force=True)
            self.assertEqual(L._saver_app, 7)

    def test_not_over_what_was_opened_meanwhile(self):
        def opened(name):
            return lambda L: getattr(L, name).isVisible.configure_mock(return_value=True)
        for then in (opened('search'), opened('panel'), opened('store'),
                     lambda L: setattr(L, 'inputs_enabled', False),         # an app
                     lambda L: setattr(L, 'desktop_open', True)):
            L = self.enter(then=then)
            L._enter_ambient.assert_not_called()
            self.assertIsNone(L._saver_app)


class KwinTest(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.state = Path(folder.name) / 'freetvlauncher-effects'
        for patch in (mock.patch.dict(os.environ, {'XDG_RUNTIME_DIR': folder.name}),
                      mock.patch.object(app_window.shutil, 'which', return_value='/usr/bin/busctl')):
            patch.start()
            self.addCleanup(patch.stop)

    def test_a_full_disk_does_not_leave_the_launcher_half_way(self):
        with mock.patch.object(Path, 'write_text', side_effect=OSError('disk full')), \
                mock.patch.object(app_window, '_call', return_value='b true') as call, \
                mock.patch.object(app_window.subprocess, 'Popen'):
            app_window.start()
            self.assertNotIn('unloadEffect', [c.args[2] for c in call.call_args_list])
            self.assertFalse(app_window.raise_app([1], ['a']))
            self.assertFalse(app_window.raise_launcher())
            self.assertFalse(app_window.hide_panels(False))
            app_window.show_desktop()

    def test_it_waits_only_once_for_a_kwin_that_does_not_answer(self):
        self.state.write_text('scale')
        here, answers = threading.get_ident(), threading.Event()
        waited, sent = [], queue.Queue()

        def run(command, **_):
            if threading.get_ident() == here:
                waited.append(command)
            else:
                answers.wait(5)
            sent.put(command[6])
            if not answers.is_set():
                raise subprocess.TimeoutExpired(command, 3)
            return SimpleNamespace(returncode=0, stdout='b true')
        self.addCleanup(app_window._hung.clear)
        with mock.patch.object(app_window.subprocess, 'run', run):
            app_window.stop()
            app_window.raise_launcher()
            self.assertEqual(len(waited), 1)
            self.assertTrue(self.state.exists())        # the animations are not known to be back
            answers.set()
            app_window._late.join()
            self.assertEqual([sent.get() for _ in range(sent.qsize())],
                             ['unloadScript', 'unloadScript', 'loadEffect', 'unloadScript', 'loadScript', 'start'])
            app_window.stop()                           # it answers: asked and waited for again
            self.assertEqual(len(waited), 4)
            self.assertFalse(self.state.exists())


class KwinScriptTest(unittest.TestCase):
    def test_app_window_in_plasma_5(self):
        try:
            from PyQt6.QtQml import QJSEngine
        except ImportError:
            self.skipTest('no QtQml')
        script = (ROOT / 'modules' / 'app_window.js').read_text()
        for names in (('windowAdded', 'windowActivated'), ('clientAdded', 'clientActivated')):
            engine = QJSEngine()
            signals = ', '.join(f'{n}: {{connect: function () {{ count++; }}}}' for n in names)
            result = engine.evaluate(f'var count = 0; var workspace = {{{signals}}};\n{script}\ncount')
            self.assertFalse(result.isError(), result.toString())
            self.assertEqual(engine.evaluate('count').toInt(), 2)


if __name__ == '__main__':
    unittest.main()
