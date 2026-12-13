import importlib.util
import unittest
from pathlib import Path
from unittest import mock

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

    def test_keysyms(self):
        self.assertEqual(keysym('a'), 0x61)
        self.assertEqual(keysym('ñ'), 0xf1)
        self.assertEqual(keysym('€'), 0x010020ac)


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
