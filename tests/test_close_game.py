"""Closing a game: what was saved in it reaches the disk, its window is not seen and nothing waits."""
import os
import queue
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

from PyQt6.QtCore import QEvent, Qt  # noqa: E402
from PyQt6.QtGui import QKeyEvent  # noqa: E402
from PyQt6.QtWidgets import QApplication, QWidget  # noqa: E402

import FreeTVLauncher as launcher  # noqa: E402
from modules import running  # noqa: E402
from modules.atv.toast import Toast  # noqa: E402

app = QApplication.instance() or QApplication([])
Launcher = launcher.FreeTVLauncher

# an emulator that writes its memory card only when it is asked to close, and takes a while
EMULATOR = '''import signal, sys, time
def save(*_):
    time.sleep(0.5)
    open(sys.argv[1], 'w').write('new')
    sys.exit(0)
signal.signal(signal.SIGTERM, signal.SIG_IGN if sys.argv[2:] else save)
open(sys.argv[1] + '.up', 'w')
time.sleep(60)
'''


def wait(condition, seconds=8):
    end = time.monotonic() + seconds
    while not condition() and time.monotonic() < end:
        app.processEvents()
        time.sleep(0.01)
    return condition()


def state(pid):
    return Path(f'/proc/{pid}/stat').read_text().rsplit(')', 1)[1].split()[0]


class CloseGameTest(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        (self.root / 'emu.py').write_text(EMULATOR)
        self.L = L = mock.MagicMock(front=None, inputs_enabled=True, desktop_open=False, running={}, frozen={},
                                    closing={}, _after_closing=None, game_clock={}, game_watch={}, cast_pid=None)
        L.isActiveWindow.return_value = True
        L.isMinimized.return_value = False
        L.pid_of.side_effect = lambda a: next((p for p, b in L.running.items() if b is a), None)
        L._state_game.side_effect = lambda g: g
        for name in ('close_app', 'close_all_apps', '_forget_app', '_thaw', '_end_game', '_ask_to_end',
                     '_check_closing', '_wait_closing', 'play_game', '_stop_app_window', '_wait_to_open',
                     '_forget_next', '_open_next', '_copy_states'):
            setattr(L, name, getattr(Launcher, name).__get__(L))
        L._copying = False
        self.window = QWidget()
        L.toast_widget = Toast(self.window, lambda v: v)
        L.toast.side_effect = lambda text, icon=None, ms=2600: L.toast_widget.show_message(text, icon, ms)
        for patch in (mock.patch.object(launcher, 'app_window'), mock.patch.object(launcher.keysend, 'prepare')):
            patch.start()
            self.addCleanup(patch.stop)

    def start(self, name='card', command='{python} {emu} {card}; true', deaf=False):
        card = self.root / name
        card.write_text('old')
        command = command.format(python=sys.executable, emu=self.root / 'emu.py', card=card) if not deaf else \
            f'{sys.executable} {self.root / "emu.py"} {card} deaf; true'
        proc = subprocess.Popen(command, shell=True, start_new_session=True)
        self.addCleanup(proc.wait)
        self.addCleanup(running.kill, proc.pid, {})
        self.assertTrue(wait(Path(f'{card}.up').exists))
        self.L.running[proc.pid] = {'name': name, 'path': name, 'game': {'path': f'/roms/{name}', 'emu': 'pcsx2'}}
        return proc, card

    def on_screen(self, proc):
        self.L.front, self.L.inputs_enabled = proc.pid, False

    def test_what_was_saved_in_it_is_kept(self):
        proc, card = self.start()
        self.on_screen(proc)
        before = time.monotonic()
        self.L.close_app()
        self.assertLess(time.monotonic() - before, 0.4)         # the interface goes on
        self.assertEqual(self.L.running, {})
        self.assertTrue(wait(lambda: not self.L.closing))
        self.assertEqual(card.read_text(), 'new')
        self.assertEqual(self.L.frozen, {})

    def test_it_stands_still_until_the_launcher_covers_it(self):
        proc, card = self.start()
        self.on_screen(proc)
        self.L.isActiveWindow.return_value = False
        self.L.close_app()
        wait(lambda: False, 0.4)
        self.assertEqual(state(proc.pid), 'T')
        self.assertIn(proc.pid, self.L.frozen)                  # started again if the launcher dies
        self.L.isActiveWindow.return_value = True
        self.assertTrue(wait(lambda: not self.L.closing))
        self.assertEqual(card.read_text(), 'new')

    def test_a_launcher_that_never_gets_the_focus(self):
        proc, card = self.start()
        self.on_screen(proc)
        self.L.isActiveWindow.return_value = False
        self.L.close_app()
        self.assertTrue(wait(lambda: not self.L.closing))
        self.assertEqual(card.read_text(), 'new')

    def test_one_left_in_the_background(self):
        proc, card = self.start()
        self.L.frozen[proc.pid] = running.freeze(proc.pid, {})
        self.L.close_app(self.L.running[proc.pid])
        self.assertTrue(wait(lambda: not self.L.closing))
        self.assertEqual(card.read_text(), 'new')

    def test_leaving_from_the_pause_menu_does_not_start_it_again(self):
        proc, _ = self.start()
        self.on_screen(proc)
        self.L.frozen[proc.pid] = running.freeze(proc.pid, {})
        self.L.isActiveWindow.return_value = False
        with mock.patch.object(running, 'thaw') as thaw:
            Launcher._game_action(self.L, 'quit')
        self.assertEqual([pid for call in thaw.call_args_list for pid in call.args[0]], [])
        self.assertTrue(wait(lambda: not self.L.closing))

    def test_one_that_does_not_listen_is_killed(self):
        proc, _ = self.start(deaf=True)
        with mock.patch.object(launcher, 'CLOSE_GRACE_MS', 300):
            self.L.close_app(self.L.running[proc.pid])
            self.assertTrue(wait(lambda: not self.L.closing, 3))
        self.assertEqual(running.process_ids(proc.pid, {}), [])

    def test_an_emulator_opened_by_a_script(self):
        script = self.root / 'emulator-wrapper'
        script.write_text(f'#!/bin/sh\n{sys.executable} {self.root / "emu.py"} "$1"\necho $? > "$1.status"\n')
        script.chmod(0o755)
        proc, card = self.start(command=f'{script} {{card}}; true')
        self.L.close_app(self.L.running[proc.pid])
        self.assertTrue(wait(lambda: not self.L.closing))
        self.assertEqual(card.read_text(), 'new')
        self.assertEqual(Path(f'{card}.status').read_text().strip(), '0')   # the script saw it end

    def test_the_next_game_waits_for_it(self):
        _, card = self.start()

        def entry(*_):
            card.write_text('settings of the next')     # the same file, as two games of one emulator
            return {'name': 'B', 'path': 'emu b', 'game': {'path': '/roms/b', 'emu': 'pcsx2'}}
        with mock.patch.object(launcher.game_launch, 'entry', entry):
            self.L.play_game({'path': '/roms/b', 'title': 'B', 'emu': 'pcsx2', 'replace': True}, state=None)
            self.L.launch_entry.assert_not_called()
            self.assertTrue(wait(lambda: self.L.launch_entry.called))
        self.assertEqual(card.read_text(), 'settings of the next')
        self.L.launch_entry.assert_called_once()
        self.L.gstore.started.assert_called_once_with('/roms/b')

    def test_an_app_opened_meanwhile_keeps_the_screen(self):
        proc, _ = self.start()
        self.L.close_app(self.L.running[proc.pid])
        self.L._after_closing = then = mock.Mock()
        self.L.inputs_enabled = False
        self.assertTrue(wait(lambda: not self.L.closing))
        then.assert_not_called()

    def test_the_tile_of_an_emulator_waits_too(self):
        self.L.closing = {1: mock.Mock()}
        with mock.patch.object(launcher.subprocess, 'Popen') as popen:
            Launcher.launch_entry(self.L, {'name': 'PCSX2', 'path': 'pcsx2-qt'})
        popen.assert_not_called()
        self.assertIsNotNone(self.L._after_closing)

    def game(self, name, emu='pcsx2'):
        return {'path': f'/roms/{name}', 'emu': emu, 'title': name}

    def choose_while_closing(self):
        """A closes and B, chosen meanwhile, waits for it."""
        proc, _ = self.start()
        self.on_screen(proc)
        self.L.close_app()
        self.L.inputs_enabled = True
        self.entry = mock.patch.object(launcher.game_launch, 'entry', side_effect=lambda g, *_: {
            'name': g['title'], 'path': g['path'], 'game': g}).start()
        self.addCleanup(mock.patch.stopall)
        self.L.play_game(self.game('B'), None)
        self.assertIsNotNone(self.L._after_closing)
        self.assertFalse(self.L.toast_widget.isHidden())

    def assert_forgotten(self, what):
        toast = self.L.toast_widget
        self.assertTrue(toast.isHidden() or toast.text != launcher.tr('Loading…'), what)    # or a later notice
        self.assertTrue(wait(lambda: not self.L.closing), what)
        wait(lambda: False, 0.1)
        self.L.launch_entry.assert_not_called()

    def test_the_next_game_is_forgotten_when_the_user_goes_elsewhere(self):
        def key(k):
            with mock.patch.object(launcher.kiosk, 'asking', return_value=False):
                self.L.home.ambient = self.L.isActiveWindow.return_value = False
                Launcher.eventFilter(self.L, None, QKeyEvent(QEvent.Type.KeyPress, k, Qt.KeyboardModifier.NoModifier))
                self.L.isActiveWindow.return_value = True

        def command(cmd):
            self.L.ignore_home_until, self.L.locked = 0, False
            with mock.patch.object(launcher.kiosk, 'password_prompt', return_value=False), \
                    mock.patch.object(launcher, 'window'):
                Launcher.on_control_command(self.L, cmd)

        def another_app():
            self.L.running[-1] = {'name': 'Kodi', 'path': 'kodi'}
            Launcher.resume_app(self.L, -1)
            self.L.running.clear()
            self.L.front, self.L.inputs_enabled = None, True

        def desktop():
            Launcher.open_desktop(self.L)
            self.L.desktop_open, self.L.inputs_enabled = False, True        # and back at once

        ways = {'Home': lambda: command('home'), 'Home, from an app': lambda: command('show'),
                'Home held': lambda: command('close'), 'Back': lambda: key(Qt.Key.Key_Back),
                'Escape': lambda: key(Qt.Key.Key_Escape), 'another app': another_app, 'desktop': desktop,
                'sleep': lambda: Launcher.power_action(self.L, 'sleep')}
        for what, go in ways.items():
            with self.subTest(what):
                self.choose_while_closing()
                with mock.patch.object(launcher, '_bg'), mock.patch.object(launcher, 'QProcess'), \
                        mock.patch.object(launcher.subprocess, 'Popen'), mock.patch.object(launcher.subprocess, 'run'):
                    go()
                self.assert_forgotten(what)

    def test_other_keys_do_not_forget_it(self):
        self.choose_while_closing()
        with mock.patch.object(launcher.kiosk, 'asking', return_value=False):
            self.L.home.ambient = False
            Launcher.eventFilter(self.L, None,
                                 QKeyEvent(QEvent.Type.KeyPress, Qt.Key.Key_Down, Qt.KeyboardModifier.NoModifier))
        self.assertTrue(wait(lambda: self.L.launch_entry.called))
        self.assertTrue(self.L.toast_widget.isHidden())

    def test_another_game_that_asks_first_replaces_the_next_one(self):
        self.choose_while_closing()
        with mock.patch.object(launcher.game_states, 'latest', return_value=(1, Path('/s'), 1)), \
                mock.patch.object(launcher.game_states, 'picture', return_value=None):
            self.L.play_game(self.game('C'))
        self.L.games.prompt.open.assert_called_once()
        self.assert_forgotten('C')

    def test_an_app_chosen_later_replaces_the_next_game(self):
        self.choose_while_closing()
        with mock.patch.object(launcher.subprocess, 'Popen', side_effect=OSError('not here')):
            Launcher.launch_entry(self.L, {'name': 'Kodi', 'path': 'kodi'})
        self.assert_forgotten('Kodi')

    def test_closing_the_games_screen_forgets_it(self):
        code = Path(launcher.__file__).read_text()
        self.assertIn('self.games.closed.connect(self._forget_next)', code)

    def copying(self, own_states):
        """B needs its save states copied; own_states does it, in the thread given back."""
        emu, threads = launcher.GAME_EMULATORS['flycast'], []
        left = [('old', 'new')]
        for name, value in (('states_to_copy', lambda *_: list(left)), ('own_states', lambda *_: own_states(left))):
            patch = mock.patch.object(emu, name, side_effect=value)
            patch.start()
            self.addCleanup(patch.stop)
        entry = mock.patch.object(launcher.game_launch, 'entry', side_effect=lambda g, *_: {
            'name': g['title'], 'path': g['path'], 'game': g})
        self.entry = entry.start()
        self.addCleanup(entry.stop)
        done = queue.SimpleQueue()
        self.L.main_call.side_effect = done.put

        def run(fn):
            threads.append(threading.Thread(target=fn))
            threads[-1].start()
        self.L.run_in_thread.side_effect = run
        return lambda: (threads[-1].join(5), done.get(timeout=5)())

    def test_a_game_waits_for_its_save_states(self):
        go, where = threading.Event(), []

        def own_states(left):
            where.append(threading.current_thread())
            go.wait(5)
            left.clear()
        finish = self.copying(own_states)
        self.L.play_game(self.game('B', 'flycast'), None)
        self.L.play_game(self.game('B', 'flycast'), None)       # pressed again
        self.entry.assert_not_called()
        self.assertFalse(self.L.toast_widget.isHidden())
        go.set()
        finish()
        self.assertEqual(len(where), 1)
        self.assertIsNot(where[0], threading.main_thread())
        self.L.launch_entry.assert_called_once()
        self.assertTrue(self.L.toast_widget.isHidden())

    def test_a_game_no_longer_wanted_once_its_states_are_copied(self):
        finish = self.copying(lambda left: left.clear())
        self.L.play_game(self.game('B', 'flycast'), None)
        self.L._forget_next()
        finish()
        self.entry.assert_not_called()

    def test_states_that_cannot_be_copied(self):
        def full(left):
            raise OSError('No space left on device')
        finish = self.copying(full)
        self.L.play_game(self.game('B', 'flycast'), None)
        finish()
        self.entry.assert_not_called()
        self.assertEqual(self.L.run_in_thread.call_count, 1)    # and it is not tried for ever
        self.assertIn('Flycast', self.L.toast_widget.text)
        self.assertFalse(self.L._copying)

    def test_going_to_the_desktop(self):
        proc, card = self.start()
        self.L.desktop_open, self.L.inputs_enabled = True, False
        self.L.isActiveWindow.return_value = False
        self.L.close_all_apps()
        self.assertTrue(wait(lambda: not self.L.closing))
        self.assertEqual(card.read_text(), 'new')

    def test_quitting_waits_for_it(self):
        proc, card = self.start()
        self.on_screen(proc)
        self.L.close_app()
        Launcher.cleanup(self.L)
        self.assertEqual(card.read_text(), 'new')

    def test_switching_off_waits_for_it(self):
        self.L.closing = {1: mock.Mock()}
        with mock.patch.object(launcher, 'QTimer') as timer, mock.patch.object(launcher.subprocess, 'call') as call:
            Launcher.power_action(self.L, 'shutdown')
            call.assert_not_called()
            self.L.closing.clear()
            timer.singleShot.call_args.args[1]()
        self.L.power_action.assert_called_once_with('shutdown')


if __name__ == '__main__':
    unittest.main()
