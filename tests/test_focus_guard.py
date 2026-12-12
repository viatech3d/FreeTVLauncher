import os
import time
import unittest
from pathlib import Path
from unittest import mock

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

import FreeTVLauncher as app  # noqa: E402
from modules import app_window  # noqa: E402

Launcher = next(c for c in vars(app).values() if isinstance(c, type) and hasattr(c, '_guard_focus'))


class FocusGuardTest(unittest.TestCase):
    """Right after desktop mode, with the keyboard not locked yet."""

    def guard(self, since=0.0, prompt=False, **state):
        win = mock.Mock(kiosk_locked=True, running={}, inputs_enabled=True, _back_since=time.monotonic() - since)
        win.isActiveWindow.return_value = False
        win.splash.active = False
        for name, value in state.items():
            setattr(win, name, value)
        win._lost_focus = lambda: Launcher._lost_focus(win)
        with mock.patch.object(app.kiosk, 'password_prompt', return_value=prompt), \
                mock.patch.object(app.QApplication, 'activeModalWidget', return_value=None):
            Launcher._guard_focus(win)
        return win._take_focus_back.called

    def test_another_window_does_not_stay(self):
        self.assertTrue(self.guard())

    def test_left_alone(self):
        self.assertFalse(self.guard(prompt=True))               # a password is being asked for
        self.assertFalse(self.guard(running={1: {}}))           # an app was opened
        self.assertFalse(self.guard(kiosk_locked=False))        # the lock is off, or it is desktop mode again
        self.assertFalse(self.guard(since=app.BACK_GUARD_S + 1))
        self.assertFalse(self.guard(_back_since=None))

    def test_kwin_focuses_the_launcher(self):
        with mock.patch.object(app_window, '_run_script', return_value=True) as run:
            app_window.raise_launcher()
        self.assertIn('"FreeTVLauncher"', Path(run.call_args.args[0]).read_text())


if __name__ == '__main__':
    unittest.main()
