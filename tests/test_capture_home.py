import time
import unittest
from unittest import mock

from FreeTVLauncher import FreeTVLauncher


class CapturedHomeTest(unittest.TestCase):
    """Home pressed to choose a button must not close the settings it was chosen in."""

    def send(self, ignore_until):
        launcher = mock.MagicMock(desktop_open=False, ignore_home_until=ignore_until)
        launcher.panel.is_open = True
        launcher._close_screens = lambda: FreeTVLauncher._close_screens(launcher)
        with mock.patch('modules.kiosk.password_prompt', return_value=False):
            FreeTVLauncher.on_control_command(launcher, 'home')
        return launcher.panel.close.called

    def test_the_captured_press_is_not_a_home(self):
        self.assertFalse(self.send(time.monotonic() + 1))

    def test_a_later_one_is(self):
        self.assertTrue(self.send(time.monotonic() - 1))


if __name__ == '__main__':
    unittest.main()
