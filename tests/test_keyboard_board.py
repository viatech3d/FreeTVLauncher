import unittest

from modules.keyboard import board as b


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

    def test_focus_survives_a_shorter_page(self):
        board = b.Board('en')
        board.row, board.col = 3, 8
        board.set_content(0, b.PURPOSE_DIGITS)
        board.focused()
