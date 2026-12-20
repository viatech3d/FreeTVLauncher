import importlib.util
import os
import struct
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

SOURCE = Path(__file__).resolve().parents[1] / 'system' / 'bin' / 'freetvlauncher-home-listener.py'
spec = importlib.util.spec_from_file_location('listener', SOURCE)
listener = importlib.util.module_from_spec(spec)
spec.loader.exec_module(listener)

HOME, MENU, OK, INPUT = 172, 127, 28, 240


class RemoteButtonsTest(unittest.TestCase):
    def setUp(self):
        self.sent = []
        self.down = set()
        self.front = 'app'
        self.chosen = None
        self.hold_ok = False
        r, self.w = os.pipe()
        self.addCleanup(os.close, self.w)
        for name, value in {
                'LONG_PRESS': 0.15, 'ctl': self.sent.append, 'state': lambda: self.front,
                'open_device': lambda path: open(r, 'rb', buffering=0),
                'still_down': lambda path, code: code in self.down,
                'home': listener.HomeButton(), 'menu': listener.MenuButton(), 'held_ok': listener.HeldOk(),
                'desktop': listener.DesktopButton(),
                'activity': mock.Mock()}.items():
            self.patch(listener, name, value)
        self.patch(listener.subprocess, 'run', lambda command, **_: self.sent.append(command[-1]))
        self.patch(listener.keylock, 'keyboard', lambda path: False)
        self.patch(listener.keylock, 'home_code', lambda path=None: self.chosen)
        self.patch(listener.keylock, 'ok_is_menu', lambda path=None: self.hold_ok)
        threading.Thread(target=listener.work, daemon=True).start()
        threading.Thread(target=listener.watch, args=('/dev/input/x', {HOME, MENU, INPUT}, set()), daemon=True).start()

    def patch(self, *args):
        p = mock.patch.object(*args)
        p.start()
        self.addCleanup(p.stop)

    def key(self, code, value):
        (self.down.add if value else self.down.discard)(code)
        os.write(self.w, struct.pack(listener.EVENT_FORMAT, 0, 0, 1, code, value))
        time.sleep(0.03)

    def press(self, code, hold=0.0):
        self.key(code, 1)
        time.sleep(hold)
        self.key(code, 0)
        time.sleep(0.1)

    def test_the_input_button_toggles_the_desktop(self):
        self.press(INPUT)
        self.press(INPUT, 0.3)          # held or not, it asks once
        self.assertEqual(self.sent, ['desktop-toggle'])

    def test_unmapped_keys_of_a_laptop_are_not_the_input_button(self):
        self.assertIs(listener.button_of(INPUT, {INPUT}), None)
        self.assertIs(listener.button_of(INPUT, {HOME, MENU}), None)
        self.assertIs(listener.button_of(INPUT, {HOME, INPUT}), listener.desktop)

    def test_home_over_an_app(self):
        self.press(HOME)
        self.press(HOME, 0.3)
        self.assertEqual(self.sent, ['show', 'close'])

    def test_home_in_the_launcher(self):
        self.front = 'foreground'
        self.press(HOME)
        self.press(HOME, 0.3)
        self.assertEqual(self.sent, ['home', 'quick'])

    def test_a_short_press_read_late_does_not_close_the_app(self):
        os.write(self.w, struct.pack(listener.EVENT_FORMAT, 0, 0, 1, HOME, 1))      # released already
        time.sleep(0.4)
        self.assertEqual(self.sent, [])
        self.key(HOME, 0)
        time.sleep(0.1)
        self.assertEqual(self.sent, ['show'])

    def test_menu(self):
        self.press(MENU)
        self.press(MENU, 0.3)
        self.assertEqual(self.sent, ['PlayPause', 'keyboard'])

    def test_ok_held_only_when_asked_for(self):
        self.press(OK, 0.3)
        self.assertEqual(self.sent, [])
        self.hold_ok = True
        self.press(OK)
        self.press(OK, 0.3)
        self.assertEqual(self.sent, ['keyboard'])

    def test_a_button_chosen_as_home_while_it_is_down(self):
        self.key(MENU, 1)
        self.chosen = MENU
        self.key(MENU, 0)                   # ends what it began as
        time.sleep(0.1)
        self.press(MENU)
        self.assertEqual(self.sent, ['PlayPause', 'show'])

    def test_the_remote_is_read_while_the_launcher_is_slow(self):
        slow = threading.Event()
        self.patch(listener, 'state', lambda: slow.wait(2) and 'app')
        self.press(HOME)
        self.hold_ok = True
        self.key(OK, 1)
        self.assertIsNotNone(listener.held_ok.timer)
        self.key(OK, 0)
        slow.set()
        time.sleep(0.1)
        self.assertEqual(self.sent, ['show'])


class LostReleaseTest(unittest.TestCase):
    def test_the_button_works_after_a_release_that_never_came(self):
        button, done = listener.Button(), []
        button.short = lambda: done.append('short')
        with mock.patch.object(listener, 'jobs', mock.Mock(put=lambda job: job())), \
                mock.patch.object(listener, 'LONG_PRESS', 0.05):
            button.press(lambda: False)
            time.sleep(0.15)
            button.press(lambda: True)
            button.release()
        self.assertEqual(done, ['short'])

    def test_asking_for_a_key_leaves_the_events_to_the_reader(self):
        """The kernel empties the queue of the descriptor that asks."""
        with mock.patch('builtins.open', mock.mock_open()) as opened, mock.patch.object(listener.fcntl, 'ioctl'):
            self.assertFalse(listener.still_down('/dev/input/x', 172))
        opened.assert_called_once_with('/dev/input/x', 'rb', buffering=0)


if __name__ == '__main__':
    unittest.main()
