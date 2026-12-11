import os
import unittest

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

from PyQt6.QtCore import QEvent, Qt
from PyQt6.QtGui import QKeyEvent
from PyQt6.QtWidgets import QApplication, QWidget

from modules.atv.resume_prompt import ResumePrompt

app = QApplication.instance() or QApplication([])


def press(widget, key):
    widget.keyPressEvent(QKeyEvent(QEvent.Type.KeyPress, key, Qt.KeyboardModifier.NoModifier))


class PromptTest(unittest.TestCase):
    def setUp(self):
        self.parent = QWidget()
        self.parent.resize(1920, 1080)
        self.prompt = ResumePrompt(self.parent, lambda v: v)
        self.got = []
        self.prompt.chosen.connect(lambda game, state: self.got.append(('start', game['title'], state)))
        self.prompt.go_back.connect(lambda path: self.got.append(('back', path)))
        self.prompt.replace.connect(lambda game: self.got.append(('replace', game['title'])))
        self.game = {'title': 'New', 'path': 'new.iso'}

    def answer(self, *keys):
        for key in keys:
            press(self.prompt, key)
        self.prompt.grab()                      # it paints
        return self.got

    def test_another_game_open(self):
        self.prompt.open_running(self.game, 'Old', 'old.iso')
        self.assertEqual(self.answer(Qt.Key.Key_Return), [('back', 'old.iso')])

    def test_close_it(self):
        self.prompt.open_running(self.game, 'Old', 'old.iso')
        self.assertEqual(self.answer(Qt.Key.Key_Down, Qt.Key.Key_Return), [('replace', 'New')])

    def test_back_does_nothing(self):
        self.prompt.open_running(self.game, 'Old', 'old.iso')
        self.assertEqual(self.answer(Qt.Key.Key_Escape), [])

    def test_continue_or_start_over(self):
        state = (3, None, 0)
        self.prompt.open(self.game, state)
        self.answer(Qt.Key.Key_Return)
        self.prompt.open(self.game, state)
        self.assertEqual(self.answer(Qt.Key.Key_Down, Qt.Key.Key_Return),
                         [('start', 'New', state), ('start', 'New', None)])


if __name__ == '__main__':
    unittest.main()
