import unittest
from unittest import mock

from modules.atv import settings


class OfflineTest(unittest.TestCase):
    def offline(self, *answers):
        """What offline() says with these answers of nmcli, all of them used."""
        with mock.patch.object(settings, '_run', side_effect=[a and a + '\n' for a in answers]) as run:
            said = settings.offline()
        self.assertEqual(run.call_count, len(answers))
        if len(answers) == 2:
            self.assertEqual(run.call_args.args[0][-1], 'check')
        return said

    def test_online_or_unknown_is_not_checked_again(self):
        for state in ('full', 'unknown', ''):
            self.assertFalse(self.offline(state), state)

    def test_an_old_state_after_sleep_is_not_believed(self):
        self.assertFalse(self.offline('limited', 'full'))

    def test_really_offline(self):
        for state in ('none', 'limited', 'portal'):
            self.assertTrue(self.offline(state, state), state)

    def test_a_check_without_answer_keeps_the_first_one(self):
        self.assertTrue(self.offline('limited', ''))


if __name__ == '__main__':
    unittest.main()
