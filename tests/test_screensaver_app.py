import os
import unittest
from unittest import mock

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

from FreeTVLauncher import FreeTVLauncher as Launcher


class ScreensaverOverAppTest(unittest.TestCase):
    def launcher(self, **state):
        fake = mock.Mock(inputs_enabled=False, desktop_open=False, front=7, running={7: {}}, _saver_app=None)
        fake.splash.active = False
        for name, value in state.items():
            setattr(fake, name, value)
        return fake

    def test_covers_the_app_and_goes_back_to_it(self):
        fake = self.launcher()
        Launcher._screensaver_over_app(fake)
        fake._suspend_apps.assert_called_once()
        fake.start_ambient_now.assert_called_once()
        Launcher.wake_from_ambient(fake)
        fake.resume_app.assert_called_once_with(7)

    def test_leaves_the_launcher_and_the_desktop_alone(self):
        for state in ({'inputs_enabled': True}, {'desktop_open': True}, {'front': None}):
            fake = self.launcher(**state)
            Launcher._screensaver_over_app(fake)
            fake._suspend_apps.assert_not_called()


if __name__ == '__main__':
    unittest.main()
