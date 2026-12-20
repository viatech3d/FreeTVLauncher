import unittest

from modules.keys import REMOTE_ACTIONS, NEEDED, remote_action


class RemoteActionsTest(unittest.TestCase):
    def test_a_scan_code_is_the_evdev_code_plus_8(self):
        self.assertEqual(remote_action(65 + 8), 'settings')
        self.assertEqual(remote_action(66 + 8), 'options')
        self.assertEqual(remote_action(362 + 8), 'home')
        self.assertEqual({remote_action(402 + 8), remote_action(403 + 8)}, {'tab'})
        self.assertEqual((remote_action(168 + 8), remote_action(208 + 8)), ('previous', 'next'))

    def test_other_buttons_are_not_ours(self):
        for scan_code in (0, 28 + 8, 103 + 8, 172 + 8, 158 + 8):
            self.assertIsNone(remote_action(scan_code))

    def test_nothing_that_moves_around_is_taken(self):
        self.assertFalse(set(REMOTE_ACTIONS) & NEEDED)


if __name__ == '__main__':
    unittest.main()
