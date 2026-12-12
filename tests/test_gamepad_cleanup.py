import os
import unittest
from unittest import mock

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

from PyQt6.QtCore import QObject  # noqa: E402
from PyQt6.QtWidgets import QApplication  # noqa: E402

from modules.atv import gamepad  # noqa: E402

app = QApplication.instance() or QApplication([])


class GamepadCleanupTest(unittest.TestCase):
    def test_the_pad_is_not_read_once_closed(self):
        owner = QObject()
        with mock.patch.object(gamepad, 'AVAILABLE', True), mock.patch.object(gamepad, 'pygame', create=True) as pygame, \
                mock.patch.object(gamepad.Gamepad, '_detect_pad'):
            pad = gamepad.Gamepad(owner)
            js = pad.js = mock.Mock()
            pad.gc = mock.Mock()
            pad.cleanup()
            pygame.quit.assert_called_once()
            self.assertFalse(pad._poll.isActive())
            self.assertFalse(pad._detect.isActive())
            pad._tick()                 # one already on its way
            self.assertIsNone(pad.name)
        js.get_name.assert_not_called()

    def test_without_pygame(self):
        with mock.patch.object(gamepad, 'AVAILABLE', False):
            gamepad.Gamepad(QObject()).cleanup()


if __name__ == '__main__':
    unittest.main()
