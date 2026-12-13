import os
import unittest
from unittest import mock

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

import FreeTVLauncher as app  # noqa: E402
from modules import window  # noqa: E402

Launcher = app.FreeTVLauncher


class BringBackTest(unittest.TestCase):
    """KWin refuses the focus to a window that takes it by itself from the app in use."""

    def bring_back(self, kwin, meanwhile=lambda win: None, active=False):
        win = mock.Mock(desktop_open=False, inputs_enabled=False)
        win.isMinimized.return_value, win.isFullScreen.return_value = False, True
        win.isActiveWindow.return_value = active
        later = []
        with mock.patch.object(window.QTimer, 'singleShot', side_effect=lambda ms, fn: later.append(fn)), \
                mock.patch.object(window.app_window, 'raise_launcher', return_value=kwin) as script:
            window.bring_back(win)
            win.inputs_enabled = True
            meanwhile(win)
            win.reset_mock()
            self.asked = script.call_count
            for fn in later:
                fn()
            self.again = script.call_count - self.asked
        return win

    def test_kwin_is_asked(self):
        win = self.bring_back(kwin=True)
        self.assertEqual((self.asked, self.again), (1, 2))
        win.hide.assert_not_called()

    def test_another_compositor_sees_a_new_window(self):
        win = self.bring_back(kwin=False)
        win.hide.assert_called_once()
        win.showFullScreen.assert_called_once()

    def test_an_app_opened_again_at_once_keeps_the_screen(self):
        win = self.bring_back(kwin=True, meanwhile=lambda w: setattr(w, 'inputs_enabled', False))
        self.assertEqual(self.again, 0)
        win.activateWindow.assert_not_called()


class FreezeTest(unittest.TestCase):
    def launcher(self, active):
        win = mock.Mock(desktop_open=False, inputs_enabled=True, running={7: {'name': 'x'}}, front=7, frozen={},
                        _freeze_later=False)
        win._saving.return_value = False
        win.isActiveWindow.return_value = active
        return win

    def test_an_app_still_on_screen_is_not_stopped(self):
        win = self.launcher(active=False)
        with mock.patch.object(app.running, 'freeze', return_value=[7]):
            Launcher._freeze_apps(win)
            self.assertEqual((win.frozen, win._freeze_later), ({}, True))
            win.isActiveWindow.return_value = True
            Launcher._freeze_apps(win)
        self.assertEqual((win.frozen, win._freeze_later), ({7: [7]}, False))

    def test_home_held_closes_the_app_that_kept_the_screen(self):
        win = self.launcher(active=False)
        self.assertTrue(Launcher._app_still_in_front(win))
        win.frozen = {7: [7]}
        self.assertFalse(Launcher._app_still_in_front(win))


if __name__ == '__main__':
    unittest.main()
