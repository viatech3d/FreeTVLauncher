import unittest
from unittest import mock

from modules.atv.panel import Item


class LiveValueTest(unittest.TestCase):
    def setUp(self):
        self.calls = 0

    def slow(self):
        self.calls += 1
        return f'value {self.calls}'

    def test_read_once_per_frame_burst(self):
        it = Item('tile', 'Network', self.slow)
        for _ in range(20):         # frames of one animation
            self.assertEqual(it.subtitle, 'value 1')
        self.assertEqual(self.calls, 1)

    def test_read_again_after_a_key(self):
        it = Item('tile', 'Network', self.slow)
        it.subtitle
        Item.invalidate_all()
        self.assertEqual(it.subtitle, 'value 2')

    def test_read_again_after_a_while(self):
        it = Item('tile', 'Network', self.slow)
        with mock.patch('modules.atv.panel.time.monotonic', return_value=100.0):
            it.subtitle
        with mock.patch('modules.atv.panel.time.monotonic', return_value=100.0 + Item.MAX_AGE_S + 0.1):
            self.assertEqual(it.subtitle, 'value 2')

    def test_toggle_shows_the_new_state_at_once(self):
        on = [False]
        it = Item('toggle', 'Wi-Fi', value=lambda: on[0])
        self.assertFalse(it.state())
        on[0] = True                # OK pressed: the panel invalidates first
        Item.invalidate_all()
        self.assertTrue(it.state())

    def test_errors_and_plain_values(self):
        it = Item('tile', 'x', lambda: 1 / 0, value=lambda: 1 / 0)
        self.assertIsNone(it.subtitle)
        self.assertFalse(it.state())
        self.assertEqual(Item('tile', 'x', 'fixed').subtitle, 'fixed')
