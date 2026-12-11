import os
import unittest
from unittest import mock

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

from PyQt6.QtCore import QEvent, Qt
from PyQt6.QtGui import QKeyEvent
from PyQt6.QtWidgets import QApplication, QWidget

from modules.atv.games import BACK_KEYS, GamesScreen

app = QApplication.instance() or QApplication([])


def press(widget, key):
    widget.keyPressEvent(QKeyEvent(QEvent.Type.KeyPress, key, Qt.KeyboardModifier.NoModifier))


class BackTest(unittest.TestCase):
    def setUp(self):
        self.parent = QWidget()
        self.parent.resize(1920, 1080)
        self.screen = GamesScreen(self.parent, lambda v: v, mock.MagicMock(), mock.MagicMock(),
                                  mock.MagicMock(), mock.MagicMock())
        self.screen.tabs = [('all', 'All'), ('dolphin', 'GameCube')]
        self.closed = []
        self.screen.closed.connect(lambda: self.closed.append(True))

    def test_from_the_games_and_from_the_lists(self):
        for zone in ('grid', 'tabs'):
            for key in BACK_KEYS:
                with self.subTest(zone=zone, key=key.name):
                    self.screen.zone = zone
                    self.closed.clear()
                    press(self.screen, key)
                    self.assertEqual(self.closed, [True])


if __name__ == '__main__':
    unittest.main()
