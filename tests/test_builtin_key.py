import re
import unittest
from pathlib import Path

from modules import builtin_key


class BuiltinKeyTest(unittest.TestCase):
    def test_what_is_sealed_comes_back(self):
        self.assertEqual(builtin_key.unseal(builtin_key.seal('0123abcd')), '0123abcd')

    def test_the_same_text_is_sealed_differently_each_time(self):
        self.assertNotEqual(builtin_key.seal('0123abcd'), builtin_key.seal('0123abcd'))

    def test_a_changed_string_gives_nothing(self):
        blob = builtin_key.seal('0123abcd')
        self.assertEqual(builtin_key.unseal(blob[:-2] + ('zz' if blob[-2:] != 'zz' else 'yy')), '')
        self.assertEqual(builtin_key.unseal(''), '')

    def test_the_key_that_comes_with_the_launcher(self):
        key = builtin_key.steamgriddb()
        self.assertRegex(key, r'^[0-9a-f]{32}$')
        self.assertNotIn(key, Path(builtin_key.__file__).read_text())


if __name__ == '__main__':
    unittest.main()
