import unittest

from PyQt6.QtGui import QImage, QPainter
from PyQt6.QtWidgets import QApplication

from modules.atv.theme import Scale
from modules.keyboard import board as b

app = QApplication.instance() or QApplication([])


def go(board, action=None, value=None):
    """Focuses the first key with that action or value."""
    for r, row in enumerate(board.rows()):
        for c, key in enumerate(row):
            if (action is None or key.action == action) and (value is None or key.value == value):
                board.row, board.col = r, c
                return key
    raise AssertionError(f'no key {action} {value}')


def texts(board):
    return {k.value for row in board.rows() for k in row if k.action == 'text'}


class LayoutTest(unittest.TestCase):
    def test_layout_follows_the_language(self):
        first = {lang: ''.join(k.value for k in b.Board(lang).rows()[0] if k.action == 'text')
                 for lang in ('en', 'de', 'fr')}
        self.assertTrue(first['en'].startswith('qwerty'))
        self.assertTrue(first['de'].startswith('qwertz'))
        self.assertTrue(first['fr'].startswith('azerty'))
        self.assertIn('ñ', texts(b.Board('es')))
        self.assertNotIn('ñ', texts(b.Board('en')))

    def test_every_letter_is_there(self):
        for lang in ('en', 'es', 'fr', 'de', 'it', 'xx'):
            self.assertTrue(set('abcdefghijklmnopqrstuvwxyz') <= texts(b.Board(lang)), lang)

    def test_every_sign_of_a_password_or_an_address(self):
        """Where the last row had the accents, there were no brackets, bars or tildes."""
        for lang in ('en', 'es', 'fr', 'de', 'it', 'xx'):
            found, board = set(), b.Board(lang)
            for board.page in ('letters', 'symbols'):
                for board.shift in (False, True):
                    found |= texts(board)
            self.assertEqual({chr(n) for n in range(32, 127)} - found, set(), lang)

    def test_every_accent_of_french(self):
        board = b.Board('fr')
        board.page = 'symbols'
        self.assertTrue(set('àâçéèêëîïôùûœ') <= texts(board))

    def test_keys_for_the_kind_of_field(self):
        board = b.Board('en')
        board.set_content(0, b.PURPOSE_EMAIL)
        self.assertTrue({'@', '.com'} <= texts(board))
        board.set_content(0, b.PURPOSE_URL)
        self.assertTrue({'/', '.com'} <= texts(board))
        board.set_content(0, b.PURPOSE_NUMBER)
        self.assertEqual(board.page, 'numbers')
        self.assertTrue(set('0123456789') <= texts(board))

    def test_password_is_secret(self):
        board = b.Board('en')
        self.assertFalse(board.secret)
        board.set_content(0, b.PURPOSE_PASSWORD)
        self.assertTrue(board.secret)
        board.set_content(b.HINT_SENSITIVE, 0)
        self.assertTrue(board.secret)


class PreviewTest(unittest.TestCase):
    def drawn(self, before, after):
        """The line of text above the keys, and whether it fits."""
        texts = []

        class Painter(QPainter):
            def drawText(self, *args):
                texts.append((args[-1], self.fontMetrics().horizontalAdvance(args[-1]) <= args[0].width()))
                super().drawText(*args)
        board = b.Board('es')
        board.preview = (before, after)
        image = QImage(1920, 440, QImage.Format.Format_ARGB32_Premultiplied)
        painter = Painter(image)
        board.paint(painter, 1920, 440, Scale(1920, 1080))
        painter.end()
        return texts[0]

    def test_the_cursor_is_always_seen(self):
        long = 'some words and more ' * 30
        for before, after in ((long, ''), ('', long), (long, long), ('short', long), (long, 'short')):
            text, fits = self.drawn(before, after)
            self.assertTrue(fits, text)
            self.assertIn('|', text)
            self.assertTrue(before[-5:] + '|' + after[:5] in text, text)

    def test_several_lines_are_drawn_as_one(self):
        self.assertEqual(self.drawn('one\ntwo', '\nthree')[0], 'one two| three')


class NavigationTest(unittest.TestCase):
    def test_wraps_around(self):
        board = b.Board('en')
        board.move(-1, 0)
        self.assertEqual(board.focused().action, 'backspace')
        board.move(1, 0)
        self.assertEqual(board.focused().value, 'q')
        board.move(0, -1)
        self.assertEqual(board.row, len(board.rows()) - 1)

    def test_down_and_up_stay_close(self):
        board = b.Board('en')
        go(board, value='t')
        board.move(0, 1)
        self.assertIn(board.focused().value, ('f', 'g'))
        board.move(0, -1)
        self.assertIn(board.focused().value, ('r', 't', 'y'))

    def test_shift_lasts_one_letter(self):
        board = b.Board('en')
        go(board, 'shift')
        self.assertIsNone(board.press())
        go(board, value='A')
        self.assertEqual(board.press().value, 'A')
        self.assertFalse(board.shift)

    def test_symbols_page_and_back(self):
        board = b.Board('es')
        go(board, 'page')
        board.press()
        self.assertTrue({'1', '@', '¿'} <= texts(board))
        go(board, 'page')
        board.press()
        self.assertEqual(board.page, 'letters')

    def test_changing_the_page_leaves_the_focus_on_the_way_back(self):
        for lang in ('es', 'en', 'fr'):
            board = b.Board(lang)
            for page in ('symbols', 'letters'):
                go(board, 'page')
                board.press()
                self.assertEqual(board.page, page)
                self.assertEqual(board.focused().action, 'page')

    def test_accents_follow_shift(self):
        board = b.Board('es')
        board.shift = True
        go(board, 'page')
        board.press()
        self.assertTrue({'Á', 'É'} <= texts(board))

    def test_focus_survives_a_shorter_page(self):
        board = b.Board('en')
        board.row, board.col = 3, 8
        board.set_content(0, b.PURPOSE_DIGITS)
        board.focused()
