import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from PyQt6.QtWidgets import QApplication

from modules.atv import sources
from modules.atv.home import is_source, is_video

app = QApplication.instance() or QApplication([])

ITEM = {'id': 'movie/1', 'title': 'Title', 'subtitle': 'S1 · E2', 'card': 'https://x.test/a.jpg',
        'action': 'play', 'target': 'movie/1', 'progress': 0.4, 'badge': 'New'}


def data(**changes):
    d = {'schema': sources.SCHEMA, 'id': 'app', 'name': 'App',
         'app': {'play': ['/bin/app', '--play', '{target}'], 'open': ['/bin/app', '--open', '{target}']},
         'rows': [{'id': 'continue', 'title': 'Continue', 'items': [ITEM]}]}
    d.update(changes)
    return d


class ParseTest(unittest.TestCase):
    def test_reads_rows_and_items(self):
        src = sources.parse(data())
        item = src['rows'][0]['items'][0]
        self.assertEqual((item['id'], item['src'], item['progress']), ('app:movie/1', 'app', 0.4))
        self.assertTrue(is_video(item) and is_source(item))

    def test_other_schema_or_junk_is_ignored(self):
        self.assertIsNone(sources.parse(data(schema='other/1')))
        self.assertIsNone(sources.parse(data(id='../x')))
        self.assertIsNone(sources.parse([1]))

    def test_item_without_command_is_dropped(self):
        d = data(app={'play': ['relative', '{target}']})
        self.assertEqual(sources.parse(d)['rows'], [])

    def test_progress_is_kept_in_range(self):
        d = data()
        d['rows'][0]['items'] = [dict(ITEM, progress=7), dict(ITEM, id='b', progress='x')]
        items = sources.parse(d)['rows'][0]['items']
        self.assertEqual([i['progress'] for i in items], [1.0, 0.0])

    def test_command_fills_the_target(self):
        src = sources.parse(data())
        item = src['rows'][0]['items'][0]
        self.assertEqual(sources.argv(src, item), ['/bin/app', '--play', 'movie/1'])


class FeedTest(unittest.TestCase):
    def test_a_source_of_an_uninstalled_app_is_hidden(self):
        self.assertFalse(sources.installed(sources.parse(data())))
        self.assertTrue(sources.installed(sources.parse(data(app={'play': ['/bin/sh', '{target}']}))))

    def test_loads_files_and_ignores_broken_ones(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp) / 'sources'
            folder.mkdir()
            (folder / 'a.json').write_text(json.dumps(data(app={'play': ['/bin/sh', '{target}']})))
            (folder / 'b.json').write_text('{broken')
            with mock.patch.object(sources.SourceFeed, '_download'), \
                    mock.patch('modules.atv.sources.QTimer.singleShot'):
                feed = sources.SourceFeed(None, folder, Path(tmp) / 'cache')
                self.assertEqual(feed.keys(), ['@src:app:continue'])
                feed.refresh()          # no refresh command: nothing runs
                self.assertFalse(feed._busy)


if __name__ == '__main__':
    unittest.main()
