import importlib.util
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from modules.keyboard import xlib
from modules.keyboard.board import Board
from modules.keyboard.x11 import BACK, MENU, Session
from modules.keyboard.xlib import keysym

LEFT, UP, RIGHT, DOWN, ENTER, ESC, BACKSPACE = 0xff51, 0xff52, 0xff53, 0xff54, 0xff0d, 0xff1b, 0xff08
LISTENER = Path(__file__).resolve().parent.parent / 'system' / 'bin' / 'freetvlauncher-home-listener.py'


class SessionTest(unittest.TestCase):
    def setUp(self):
        self.display, self.close = mock.Mock(), mock.Mock()
        self.s = Session(self.display, Board('es'), self.close)

    def tap(self, sym):
        self.s.key(True, sym)
        self.s.key(False, sym)

    def sent(self):
        return [c.args[0] for c in self.display.send.call_args_list]

    def test_types_into_the_application(self):
        for sym in (ENTER, RIGHT, ENTER, BACKSPACE):
            self.tap(sym)
        self.assertEqual(self.sent(), [ord('q'), ord('w'), BACKSPACE])
        self.assertEqual(self.s.board.preview, ('q', ''))
        self.close.assert_not_called()

    def test_back_closes_on_release(self):
        for sym in (ESC, *BACK):
            self.close.reset_mock()
            self.s.key(True, sym)
            self.close.assert_not_called()
            self.s.key(False, sym)
            self.close.assert_called_once()
        self.assertEqual(self.sent(), [])

    def test_the_button_that_opened_it_does_not_close_it(self):
        self.s.key(False, min(MENU))
        for sym in MENU:            # still held: the key repeats
            self.tap(sym)
            self.tap(sym)
        self.close.assert_not_called()

    def test_a_real_keyboard_closes_it(self):
        self.s.key(True, ord('a'))
        self.close.assert_called_once()

    def test_the_first_letters_of_a_real_keyboard_are_not_lost(self):
        shift, h = (50, 0), (43, 1)
        self.s.key(True, 0xffe1, shift)
        self.s.key(True, ord('h'), h)
        self.assertEqual([c.args[0] for c in self.display.pass_on.call_args_list], [shift, h])

    def test_ok_held_types_one_letter(self):
        for _ in range(5):
            self.s.key(True, ENTER)
        self.assertEqual(self.sent(), [ord('q')])

    def test_ok_held_on_delete_goes_on(self):
        self.s.key(True, LEFT)      # from the first key round to the last
        self.s.key(False, LEFT)
        self.assertEqual(self.s.board.focused().action, 'backspace')
        for _ in range(3):
            self.s.key(True, ENTER)
        self.assertEqual(self.sent(), [BACKSPACE] * 3)

    def test_enter_is_sent_once_and_closes_on_release(self):
        with mock.patch.object(self.s.board, 'press', return_value=mock.Mock(action='enter', value='')):
            for _ in range(5):
                self.s.key(True, ENTER)
            self.close.assert_not_called()
            self.s.key(False, ENTER)
        self.assertEqual(self.sent(), [ENTER])
        self.close.assert_called_once()

    def test_keysyms(self):
        self.assertEqual(keysym('a'), 0x61)
        self.assertEqual(keysym('ñ'), 0xf1)
        self.assertEqual(keysym('€'), 0x010020ac)


class KeyMap:
    """The part of Xlib that has to do with the key map: codes 200 to 205 are free."""

    def __init__(self):
        self.map = {code: (0, 0) for code in range(200, 206)}
        self.changes = []

    def __getattr__(self, name):
        return lambda *args: 0

    def XDisplayKeycodes(self, d, low, high):
        low._obj.value, high._obj.value = 200, 205

    def XGetKeyboardMapping(self, d, code, count, per):
        per._obj.value = 2
        return self.map[code]

    def XkbKeycodeToKeysym(self, d, code, group, level):
        return self.map[code][level]

    def XChangeKeyboardMapping(self, d, code, per, syms, count):
        self.map[code] = tuple(syms)
        self.changes.append(code)


class KeyMapTest(unittest.TestCase):
    def setUp(self):
        self.x = KeyMap()
        with mock.patch.object(xlib, '_load', return_value=mock.MagicMock()):
            self.display = xlib.Display()
        self.display.x, self.display.focus = self.x, lambda: 7
        self.display.d, self.display.root = None, 1

    def test_each_accent_has_its_own_key(self):
        """A slow application looks up the key when the next one is already typed."""
        for c in 'áéí':
            self.display.send(keysym(c))
        self.assertEqual(len(set(self.x.changes)), 3)

    def test_the_key_map_is_given_back(self):
        with mock.patch('time.sleep'):
            for c in 'áéíóúàèìò':
                self.display.send(keysym(c))
            self.display.close()
        self.assertEqual(set(self.x.map.values()), {(0, 0)})


# The whole program with a display that is not one; what happens to it comes with the first keys.
PROGRAM = '''
import os, signal, sys
from unittest import mock
from PyQt6.QtWidgets import QApplication
app = QApplication([])
def fail():
    raise ValueError('broken')
display = mock.Mock()
display.fileno.return_value = os.pipe()[0]
display.focus.return_value = 7
display.events.side_effect = lambda: {} or []
display.close.side_effect = lambda: print('given back', flush=True)
from modules.keyboard import x11
with mock.patch('modules.keyboard.xlib.Display', return_value=display), \\
        mock.patch('PyQt6.QtWidgets.QApplication', return_value=app):
    x11.main()
'''


class EndTest(unittest.TestCase):
    """However it ends, the keys it borrowed from the key map are given back."""

    def ends_with(self, event):
        with tempfile.TemporaryDirectory() as folder:
            env = dict(os.environ, QT_QPA_PLATFORM='offscreen', XDG_RUNTIME_DIR=folder)
            done = subprocess.run([sys.executable, '-c', PROGRAM.replace('{}', event)], env=env, text=True,
                                  capture_output=True, timeout=60, cwd=LISTENER.parent.parent.parent)
        self.assertEqual(done.stdout.count('given back'), 1, done.stderr)
        return done

    def test_a_signal(self):
        for name in ('SIGTERM', 'SIGHUP', 'SIGINT'):
            with self.subTest(name):
                self.assertEqual(self.ends_with(f'os.kill(os.getpid(), signal.{name})').returncode, 0)

    def test_an_error_reading_the_keys(self):
        self.assertIn('ValueError: broken', self.ends_with('fail()').stderr)


class MenuButtonTest(unittest.TestCase):
    def setUp(self):
        spec = importlib.util.spec_from_file_location('listener', LISTENER)
        self.m = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(self.m)
        self.m.state = lambda: 'app'
        self.m.ctl = mock.Mock()
        self.m.subprocess = mock.Mock()
        self.m.LONG_PRESS = 0.05

    def test_short_press_plays_or_pauses(self):
        button = self.m.MenuButton()
        button.press()
        button.release()
        self.m.jobs.get(timeout=1)()
        self.m.subprocess.run.assert_called_once()
        self.m.ctl.assert_not_called()

    def test_long_press_opens_the_keyboard(self):
        button = self.m.MenuButton()
        button.press()
        button.timer.join()
        button.release()
        self.m.jobs.get(timeout=1)()
        self.m.ctl.assert_called_once_with('keyboard')
        self.m.subprocess.run.assert_not_called()
