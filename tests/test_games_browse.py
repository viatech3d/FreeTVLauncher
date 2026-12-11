import unittest

from modules.games.library import initial, letter_jump

TITLES = ['007 - GoldenEye', '1080 Snowboarding', 'Banjo-Kazooie', 'Banjo-Tooie', 'Blast Corps',
          'Castlevania', 'Doom 64', 'Zelda']


class LetterTest(unittest.TestCase):
    def test_initial(self):
        self.assertEqual([initial(t) for t in ('007', 'banjo', 'Écco', '[Demo] x', '')], ['#', 'B', 'E', 'D', '#'])

    def test_next_letter(self):
        self.assertEqual(letter_jump(TITLES, 0, 1), 2)      # digits are one group
        self.assertEqual(letter_jump(TITLES, 3, 1), 5)
        self.assertEqual(letter_jump(TITLES, 7, 1), 0)      # round to the start

    def test_previous_letter(self):
        self.assertEqual(letter_jump(TITLES, 4, -1), 2)     # first the start of this letter
        self.assertEqual(letter_jump(TITLES, 2, -1), 0)
        self.assertEqual(letter_jump(TITLES, 0, -1), 7)     # round to the end

    def test_empty(self):
        self.assertEqual(letter_jump([], 0, 1), 0)


if __name__ == '__main__':
    unittest.main()
