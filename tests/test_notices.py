import tempfile
import unittest
from pathlib import Path

from modules.notices import LIMIT, Notices


class NoticesTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.file = Path(tmp.name) / 'new' / 'notifications.json'
        self.n = Notices(self.file)

    def keys(self):
        return [n['key'] for n in self.n.items]

    def test_newest_first_and_kept_on_disk(self):
        self.n.add('a', 'A')
        self.n.add('b', 'B', 'text', action='game', arg='/x')
        again = Notices(self.file)
        self.assertEqual([n['key'] for n in again.items], ['b', 'a'])
        self.assertEqual(again.items[0]['arg'], '/x')
        self.assertEqual(again.unread(), 2)

    def test_same_key_replaces(self):
        self.n.add('a', 'A')
        self.n.add('b', 'B')
        self.assertTrue(self.n.add('a', 'A again'))
        self.assertEqual(self.keys(), ['a', 'b'])
        self.assertEqual(self.n.items[0]['title'], 'A again')

    def test_read(self):
        self.n.add('a', 'A')
        self.n.mark_read()
        self.assertEqual(Notices(self.file).unread(), 0)

    def test_same_tag_is_not_news(self):
        self.assertTrue(self.n.add('u', '2 updates', tag='x,y'))
        self.n.mark_read()
        self.assertFalse(self.n.add('u', '2 updates', tag='x,y'))
        self.assertEqual(self.n.unread(), 0)
        self.assertTrue(self.n.add('u', '3 updates', tag='x,y,z'))
        self.assertEqual(self.n.unread(), 1)

    def test_dismissed_stays_away_until_it_changes(self):
        self.n.add('u', '2 updates', tag='x,y')
        self.n.dismiss('u')
        self.assertFalse(Notices(self.file).add('u', '2 updates', tag='x,y'))
        self.assertTrue(self.n.add('u', '3 updates', tag='x,y,z'))

    def test_one_off_comes_back(self):
        self.n.add('game', 'Did not start')
        self.n.dismiss('game')
        self.assertTrue(self.n.add('game', 'Did not start'))

    def test_clear_and_remove(self):
        self.n.add('a', 'A')
        self.n.add('u', 'U', tag='1')
        self.n.clear()
        self.assertEqual(self.keys(), [])
        self.assertFalse(self.n.add('u', 'U', tag='1'))
        self.n.remove('missing')

    def test_limit(self):
        for i in range(LIMIT + 5):
            self.n.add(f'k{i}', 'x')
        self.assertEqual(len(self.n.items), LIMIT)
        self.assertEqual(self.n.items[0]['key'], f'k{LIMIT + 4}')

    def test_damaged_file(self):
        self.file.parent.mkdir()
        for text in ('not json', '[]', '{"items": [1, {"title": "no key"}]}'):
            self.file.write_text(text)
            self.assertEqual(Notices(self.file).items, [], text)


if __name__ == '__main__':
    unittest.main()
