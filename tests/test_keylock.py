import importlib.util
import os
import struct
import tempfile
import time
import unittest
from pathlib import Path

SOURCE = Path(__file__).resolve().parents[1] / 'system' / 'bin' / 'freetvlauncher-keylock.py'
spec = importlib.util.spec_from_file_location('keylock', SOURCE)
keylock = importlib.util.module_from_spec(spec)
spec.loader.exec_module(keylock)

CTRL, ALT, ALTGR, META, SHIFT = 29, 56, 100, 125, 42
ESC, TAB, SPACE, GRAVE, F1, F4, F5, DELETE, D, E, SYSRQ = 1, 15, 57, 41, 59, 62, 63, 111, 32, 18, 99
UP, VOLUMEUP, HOMEPAGE, SEARCH = 103, 115, 172, 217


def press(f, *codes, device='kb'):
    """Which of the keys, pressed together, reach the desktop."""
    through = [c for c in codes if f.key(device, c, 1)]
    for c in reversed(codes):
        f.key(device, c, 0)
    return through


class ShortcutsTest(unittest.TestCase):
    def setUp(self):
        self.f = keylock.Filter()

    def test_ways_out_are_stopped(self):
        for keys in ((ALT, TAB), (ALT, SHIFT, TAB), (ALT, F4), (ALT, SPACE), (ALT, GRAVE), (ALT, ESC),
                     (ALTGR, TAB), (ALTGR, F4), (CTRL, ESC), (CTRL, SHIFT, ESC), (CTRL, F1), (CTRL, F5),
                     (CTRL, ALT, DELETE), (CTRL, ALT, F1), (CTRL, ALT, D)):
            self.assertNotIn(keys[-1], press(self.f, *keys), keys)

    def test_the_meta_key_never_arrives(self):
        self.assertEqual(press(self.f, META), [])
        self.assertEqual(press(self.f, META, D), [])
        self.assertEqual(press(self.f, SYSRQ), [])

    def test_typing_and_the_remote_go_through(self):
        for keys in ((D,), (SHIFT, D), (ALTGR, E), (ALTGR, SPACE), (ALTGR, GRAVE), (CTRL, D), (ESC,), (F4,),
                     (F1,), (TAB,), (SHIFT, TAB), (ALT, UP), (VOLUMEUP,), (HOMEPAGE,), (SEARCH,)):
            self.assertEqual(press(self.f, *keys), list(keys), keys)

    def test_repeat_and_release_follow_the_press(self):
        self.f.key('kb', ALT, 1)
        self.assertFalse(self.f.key('kb', TAB, 1))
        self.assertFalse(self.f.key('kb', TAB, 2))
        self.assertFalse(self.f.key('kb', TAB, 0))
        self.assertTrue(self.f.key('kb', ALT, 0))
        self.assertTrue(self.f.key('kb', TAB, 1))
        self.assertTrue(self.f.key('kb', TAB, 2))
        self.assertTrue(self.f.key('kb', TAB, 0))

    def test_modifier_on_another_keyboard(self):
        self.f.key('a', ALT, 1)
        self.assertEqual(press(self.f, TAB, device='b'), [])

    def test_a_windows_key_stuck_on_another_device_silences_nothing(self):
        self.f.key('keyboard', META, 1)                 # its release was lost on the air
        self.assertEqual(press(self.f, UP, device='remote'), [UP])
        self.assertEqual(press(self.f, D, device='keyboard'), [])

    def test_unplugged_keyboard_leaves_nothing_held(self):
        self.f.key('a', ALT, 1)
        self.f.forget('a')
        self.assertEqual(press(self.f, TAB, device='b'), [TAB])


class EscapeTest(unittest.TestCase):
    def setUp(self):
        self.calls = []
        self.addCleanup(setattr, keylock, 'ESCAPE_SECONDS', keylock.ESCAPE_SECONDS)
        keylock.ESCAPE_SECONDS = 0.05
        self.f = keylock.Filter(on_escape=lambda: self.calls.append(1))

    def test_held_long_enough(self):
        for code in (CTRL, ALT, ESC):
            self.f.key('kb', code, 1)
        time.sleep(0.2)
        self.assertEqual(self.calls, [1])

    def test_let_go_early(self):
        for code in (CTRL, ALT, ESC):
            self.f.key('kb', code, 1)
        self.f.key('kb', ESC, 0)
        time.sleep(0.2)
        self.assertEqual(self.calls, [])


class DevicesTest(unittest.TestCase):
    def test_which_are_locked(self):
        self.assertTrue(keylock.is_keyboard([ESC, TAB, CTRL, ALT], [], 'USB Keyboard'))
        self.assertFalse(keylock.is_keyboard([116], [], 'Power Button'))
        self.assertFalse(keylock.is_keyboard([288, 289], [0, 1], 'Joystick'))
        self.assertFalse(keylock.is_keyboard([TAB], [0, 1], 'Touch screen'))
        self.assertFalse(keylock.is_keyboard([TAB, CTRL], [], 'FreeTVLauncher keys'))

    def test_bitmap(self):
        self.assertEqual(keylock.bits('3'), [0, 1])
        self.assertEqual(keylock.bits('1 0'), [struct.calcsize('l') * 8])
        self.assertEqual(keylock.bits(''), [])

    def test_asked_only_while_fresh(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, 'ask')
            self.assertFalse(keylock.asked(path))
            Path(path).write_text('')
            self.assertTrue(keylock.asked(path))
            os.utime(path, (time.time() - 60,) * 2)
            self.assertFalse(keylock.asked(path))


class Out:
    def __init__(self, path):
        self.events = []
        self.fd = None

    def write(self, data):
        self.events.append(struct.unpack(keylock.EVENT_FORMAT, data)[2:])

    def emit(self, kind, code, value):
        self.events.append((kind, code, value))

    def close(self):
        pass


class GrabTest(unittest.TestCase):
    def setUp(self):
        self.want = True
        self.held = False
        self.grabs = []

        def ioctl(device, request, arg=0, mutate=True):
            if request == keylock.EVIOCGRAB:
                self.grabs.append(arg)
            else:                               # the keys down, as the kernel tells
                for code in self.down:
                    arg[code // 8] |= 1 << code % 8
                if self.held:
                    arg[0] = 1
        self.down = set()
        self.grab = keylock.Grab('kb', None, keylock.Filter(), make=Out, wanted=lambda: self.want, ioctl=ioctl)
        self.addCleanup(setattr, keylock.time, 'sleep', time.sleep)
        keylock.time.sleep = lambda s: None

    def send(self, code, value):
        (self.down.add if value else self.down.discard)(code)
        data = struct.pack(keylock.EVENT_FORMAT, 0, 0, keylock.EV_KEY, code, value)
        self.grab.event(data, keylock.EV_KEY, code, value)

    def test_a_lost_release_on_another_keyboard_does_not_block_escape(self):
        f = keylock.Filter()
        really = {'kb': {keylock.LEFTALT}}
        f.watch('kb', lambda: really['kb'])
        f.watch('remote', lambda: {158})
        f.key('kb', keylock.LEFTALT, 1)
        self.assertFalse(f.key('remote', ESC, 1))       # Alt+Esc while Alt is held
        f.key('remote', ESC, 0)
        really['kb'] = set()                            # its release never came
        self.assertTrue(f.key('remote', ESC, 1))

    def test_a_reader_that_fails_keeps_what_was_known(self):
        f = keylock.Filter()
        def gone():
            raise OSError
        f.watch('kb', gone)
        f.key('kb', keylock.LEFTALT, 1)
        self.assertFalse(f.key('remote', ESC, 1))

    def test_the_back_button_of_a_remote_reaches_apps_as_escape(self):
        self.grab.update()
        self.send(158, 1)
        self.send(158, 0)
        sent = [(code, value) for _, code, value in self.grab.out.events]
        self.assertEqual(sent, [(ESC, 1), (ESC, 0)])

    def test_the_select_button_of_a_remote_reaches_apps_as_enter(self):
        self.grab.update()
        self.send(353, 1)
        self.send(353, 0)
        sent = [(code, value) for _, code, value in self.grab.out.events]
        self.assertEqual(sent, [(28, 1), (28, 0)])

    def test_the_chosen_button_reaches_apps_as_home(self):
        chosen = [127]
        self.addCleanup(setattr, keylock, 'home_code', keylock.home_code)
        keylock.home_code = lambda path=None: chosen[0]
        self.grab.update()
        self.send(127, 1)
        self.send(127, 0)
        chosen[0] = None
        self.send(127, 1)
        chosen[0] = 127                             # chosen while it was held
        self.send(127, 0)
        sent = [(code, value) for _, code, value in self.grab.out.events]
        self.assertEqual(sent, [(HOMEPAGE, 1), (HOMEPAGE, 0), (127, 1), (127, 0)])

    def test_a_remote_part_with_only_back_is_locked_too(self):
        self.assertTrue(keylock.is_keyboard([158, HOMEPAGE], [32], 'Remote Consumer Control'))

    def test_follows_the_launcher(self):
        self.grab.update()
        self.grab.update()
        self.want = False
        self.grab.update()
        self.assertEqual(self.grabs, [1, 0])

    def test_waits_for_the_keys_to_be_let_go(self):
        self.held = True
        self.grab.update()
        self.assertEqual(self.grabs, [])
        self.held = False
        self.grab.update()
        self.assertEqual(self.grabs, [1])

    def test_repeats_all_but_the_shortcuts(self):
        self.grab.update()
        self.send(ALT, 1)
        self.send(TAB, 1)
        self.send(TAB, 0)
        self.assertEqual(self.grab.out.events, [(keylock.EV_KEY, ALT, 1)])

    def test_nothing_stuck_when_let_go(self):
        self.grab.update()
        self.send(ALT, 1)
        self.want = False
        self.grab.update()
        self.assertIn((keylock.EV_KEY, ALT, 0), self.grab.out.events)

    def test_nothing_repeated_while_free(self):
        self.want = False
        self.grab.update()
        self.assertIsNone(self.grab.out)
        self.send(ALT, 1)


if __name__ == '__main__':
    unittest.main()
