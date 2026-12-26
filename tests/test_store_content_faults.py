"""Faults in the store, the search, YouTube, the rows of other apps and the installed apps."""
import gzip
import io
import json
import os
import subprocess
import tempfile
import time
import unittest
import urllib.error
from pathlib import Path
from unittest import mock

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

from PyQt6.QtCore import QBuffer, QEvent, QIODevice, QPoint, QPointF, Qt  # noqa: E402
from PyQt6.QtGui import QColor, QFontMetricsF, QImage, QKeyEvent, QPainter, QWheelEvent  # noqa: E402
from PyQt6.QtWidgets import QApplication, QWidget  # noqa: E402

from modules import store  # noqa: E402
from modules.atv import installed_apps, search, sources, store_screen, theme, youtube  # noqa: E402
from modules.i18n import tr  # noqa: E402

qt = QApplication.instance() or QApplication([])
K = Qt.Key
NO_MODS = Qt.KeyboardModifier.NoModifier
CHANNEL = 'UC' + 'a' * 22


def key(k, repeat=False, text=''):
    return QKeyEvent(QEvent.Type.KeyPress, k, NO_MODS, 0, 0, 0, text, repeat)


def wheel(dy):
    p = QPointF(1500, 500)
    return QWheelEvent(p, p, QPoint(), QPoint(0, dy), Qt.MouseButton.NoButton, NO_MODS,
                       Qt.ScrollPhase.NoScrollPhase, False)


def now(work, done):
    """_bg without a thread."""
    try:
        answer = work()
    except Exception:
        answer = None
    done(answer)


class Later:
    """_bg whose answers arrive when the test says."""

    def __init__(self):
        self.jobs = []

    def __call__(self, work, done):
        self.jobs.append((work, done))

    def step(self):
        now(*self.jobs.pop(0))


def app(app_id, name=None, section='video', source=store.REMOTE):
    return {'id': app_id, 'name': name or app_id, 'summary': '', 'developer': '', 'section': section, 'source': source}


def picture():
    img = QImage(320, 180, QImage.Format.Format_RGB32)
    for x in range(320):
        for y in range(180):
            img.setPixelColor(x, y, QColor((x * 7) % 256, (y * 11) % 256, (x * y) % 256))
    out = QBuffer()
    out.open(QIODevice.OpenModeFlag.WriteOnly)
    img.save(out, 'PNG')
    return bytes(out.data())


class Folder(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir = Path(tmp.name)

    def patch(self, target, name, *args, **kw):
        p = mock.patch.object(target, name, *args, **kw)
        self.addCleanup(p.stop)
        return p.start()


# ====================================================================== store
class StoreFaults(Folder):
    def test_damaged_catalogue_still_offers_youtube(self):
        good = gzip.compress(b'<components>' + os.urandom(3000).hex().encode() + b'</components>')
        self.patch(store, 'appstream_dir', return_value=self.dir)
        self.patch(store.platform, 'machine', return_value='x86_64')
        for data in (good[:-900], good[:200] + bytes(50) + good[250:], b'<html>'):
            (self.dir / 'appstream.xml.gz').write_bytes(data)
            self.assertIn(store.VACUUMTUBE, store.load_catalog('es'))

    def test_ranking_cache_of_another_shape_is_ignored(self):
        self.patch(store, '_open', side_effect=OSError('offline'))
        for text in ('[1, 2]', '{"a": "many"}', '"x"'):
            (self.dir / 'store_ranking.json').write_text(text)
            store.ordered({'a': app('a')}, store.ranking(self.dir))

    def test_ranking_is_used_although_it_cannot_be_saved(self):
        self.patch(store, '_open', side_effect=lambda *_: io.BytesIO(
            b'{"hits": [{"app_id": "a", "installs_last_month": 7}]}'))
        self.patch(Path, 'write_text', side_effect=OSError('No space left on device'))
        self.assertEqual(store.ranking(self.dir), {'a': 7})

    def test_failed_list_is_not_an_empty_one(self):
        self.patch(store, '_flatpak', return_value=subprocess.CompletedProcess([], 1, '', 'error'))
        with self.assertRaises(OSError):
            store.installed()

    def test_disk_full_at_the_end_of_youtube_leaves_nothing_half_installed(self):
        data = b'x' * 100
        release = {'assets': [{'name': 'VacuumTube-x86_64.AppImage', 'browser_download_url': 'u', 'size': 100,
                               'digest': 'sha256:' + store.hashlib.sha256(data).hexdigest()}]}
        self.patch(store, '_data_home', return_value=self.dir)
        self.patch(store, '_open', side_effect=[io.BytesIO(json.dumps(release).encode()), io.BytesIO(data)])
        self.patch(Path, 'write_text', side_effect=OSError('No space left on device'))
        self.assertFalse(store._install_release(lambda _: None, 'x86_64'))
        self.assertFalse(store.appimage_path().exists())
        self.assertEqual([p for p in self.dir.rglob('*') if p.is_file()], [])


class StoreScreenFaults(Folder):
    def setUp(self):
        super().setUp()
        self.parent = QWidget()
        self.parent.resize(1920, 1080)
        L = self.parent
        L.apps, L.running, L.parental_control = [], {}, mock.Mock(is_enabled=False)
        for name in ('panel', 'home', 'toast', 'note_activity', 'sound_manager', 'add_app', 'save_config',
                     'emulators_changed', 'close_app', 'launch_entry'):
            setattr(L, name, mock.MagicMock())
        self.L = L
        self.screen = store_screen.StoreScreen(L, theme.Scale(1920, 1080), mock.MagicMock(), self.dir)
        self.patch(store_screen, '_bg', side_effect=now)
        self.patch(store, 'refresh_appstream')
        self.patch(store, 'load_catalog', return_value={i: app(i) for i in 'abcd'})
        self.patch(store, 'ranking', return_value={})
        self.patch(store, 'installed', return_value={})
        self.patch(store, 'appstream_dir', return_value=self.dir)

    def section(self, name):
        self.screen.section = self.screen.sections().index(name)

    def labels(self, app_id):
        return {i.title: i for i in self.screen.app_page(self.screen.apps[app_id]).items}

    def test_catalogue_on_disk_is_shown_before_asking_for_a_new_one(self):
        later = Later()
        with mock.patch.object(store_screen, '_bg', later):
            self.screen.load()
            later.step()
            store.refresh_appstream.assert_not_called()
            self.assertEqual(set(self.screen.apps), set('abcd'))
            self.assertTrue(self.screen.loading)
            later.step()
        store.refresh_appstream.assert_called_once()
        self.assertFalse(self.screen.loading)

    def test_apps_are_shown_although_the_installed_ones_are_unknown(self):
        store.installed.side_effect = FileNotFoundError('flatpak')
        self.screen.where = {'a': 'user'}
        self.screen.load()
        self.assertEqual(set(self.screen.apps), set('abcd'))
        self.assertEqual(self.screen.where, {'a': 'user'})

    def test_installed_app_is_not_announced_as_failed(self):
        self.screen.load()
        store.installed.side_effect = subprocess.TimeoutExpired('flatpak', 30)
        self.patch(store, 'install', return_value=True)
        self.screen._start(self.screen.apps['a'], True)
        self.assertEqual(self.L.toast.call_args.args[0], tr('{0} installed').format('a'))
        self.assertEqual(self.screen.where, {'a': 'user'})
        self.patch(store, 'uninstall', return_value=True)
        self.screen._start(self.screen.apps['a'], False)
        self.assertEqual(self.L.toast.call_args.args[0], tr('{0} uninstalled').format('a'))
        self.assertEqual(self.screen.where, {})

    def test_failed_install_is_announced_as_such(self):
        self.screen.load()
        for answer in ({'return_value': False}, {'side_effect': FileNotFoundError('flatpak')}):
            with mock.patch.object(store, 'install', **answer):
                self.screen._start(self.screen.apps['a'], True)
            self.assertEqual(self.L.toast.call_args.args[0], tr('Could not install {0}').format('a'))
            self.assertIsNone(self.screen.busy)
            self.L.add_app.assert_not_called()

    def test_double_ok_installs_once(self):
        self.screen.load()
        later = Later()
        with mock.patch.object(store_screen, '_bg', later):
            self.screen._start(self.screen.apps['a'], True)
            self.screen._start(self.screen.apps['a'], True)
        self.assertEqual(len(later.jobs), 1)
        self.screen._tick.stop()

    def test_uninstall_waits_for_the_other_install(self):
        self.screen.load()
        self.screen.where = {'a': 'user'}
        self.screen.busy = ('b', True)
        self.assertFalse(self.labels('a')[tr('Uninstall')].enabled)
        self.screen.busy = None
        self.assertTrue(self.labels('a')[tr('Uninstall')].enabled)

    def test_unknown_download_size_is_asked_again(self):
        self.screen.load()
        self.patch(store, 'download_size', side_effect=['', '20 MB'])
        self.screen.show_app(self.screen.apps['a'])
        self.screen.show_app(self.screen.apps['a'])
        self.assertEqual(self.screen.sizes, {'a': '20 MB'})

    def test_focus_follows_the_app_when_the_order_changes(self):
        self.screen.load()
        self.section('popular')
        self.screen.zone, self.screen.idx = 'grid', 1
        store.ranking.return_value = {'d': 9, 'c': 8}
        self.screen.load()
        self.assertEqual(self.screen.results()[self.screen.idx]['id'], 'b')

    def test_focus_leaves_a_list_that_became_empty(self):
        store.installed.return_value = {'a': 'user'}
        self.screen.load()
        self.section('installed')
        self.screen.zone, self.screen.idx = 'grid', 0
        store.installed.return_value = {}
        self.patch(store, 'uninstall', return_value=True)
        self.screen._start(self.screen.apps['a'], False)
        self.assertEqual(self.screen.zone, 'tabs')

    def test_no_catalogue_is_told(self):
        store.load_catalog.return_value = {store.VACUUMTUBE: app(store.VACUUMTUBE, source='release')}
        store.appstream_dir.return_value = None
        self.screen.load()
        self.section('music')
        with mock.patch.object(store_screen, 'tr', side_effect=lambda t: t) as said:
            self.screen.grab()
        self.assertIn(mock.call('Could not download the catalog'), said.call_args_list)

    def test_long_search_stays_on_the_screen(self):
        self.screen.resize(1920, 1080)
        self.screen.query = 'a very long search ' * 12
        self.screen.grab()
        self.assertLessEqual(max(r.right() for r, _ in self.screen._hits), 1920 - 90)

    def test_app_named_like_another_one_can_be_opened(self):
        for folder, exe in (('a', '/bin/true'), ('b', '/bin/sh')):
            (self.dir / folder / 'applications').mkdir(parents=True)
            name = 'org.store.App' if folder == 'b' else 'system'
            (self.dir / folder / 'applications' / f'{name}.desktop').write_text(
                f'[Desktop Entry]\nType=Application\nName=Player\nExec={exe}\n')
        self.patch(installed_apps, '_data_dirs', return_value=[str(self.dir / 'a'), str(self.dir / 'b')])
        self.assertEqual(self.screen._entry('org.store.App')['path'], '/bin/sh')
        self.assertIsNone(self.screen._entry('org.store.Other'))


# ====================================================================== search
class SearchFaults(unittest.TestCase):
    def setUp(self):
        self.parent = QWidget()
        self.parent.resize(1920, 1080)
        self.parent.apps = [{'name': f'App {i}', 'category': 'Other'} for i in range(30)]
        self.parent.category_label = lambda c: c
        self.parent.note_activity = self.parent.sound_manager = self.parent.launch_app = mock.MagicMock()
        self.art = mock.MagicMock()
        self.screen = search.SearchScreen(self.parent, theme.Scale(1920, 1080), self.art)
        self.patch = mock.patch.object(QPainter, 'drawPixmap')
        self.patch.start()
        self.addCleanup(self.patch.stop)
        self.screen.open()
        self.screen.grab()

    def test_ok_still_held_from_home_writes_nothing(self):
        for _ in range(4):
            self.screen.keyPressEvent(key(K.Key_Return, True))
        self.assertEqual(self.screen.text, '')
        self.screen.keyPressEvent(key(K.Key_Return))
        self.screen.keyPressEvent(key(K.Key_Return, True))
        self.assertEqual(self.screen.text, 'aa')

    def test_every_result_is_reached_and_seen_whole(self):
        s = self.screen
        s.zone, s.r = 'results', 0
        for _ in range(30):
            s.keyPressEvent(key(K.Key_Down))
            s.grab()
            shown = {i: rect for rect, (kind, i) in s._hits if kind == 'res'}
            self.assertIn(s.r, shown)
            self.assertTrue(all(rect.bottom() + 40 <= 1080 for rect in shown.values()))
        self.assertEqual(s.r // s._res_cols, 29 // s._res_cols)

    def test_wheel_reaches_the_last_results(self):
        for _ in range(30):
            self.screen.wheelEvent(wheel(-120))
        self.screen.grab()
        self.assertIn(('res', 29), [a for _, a in self.screen._hits])

    def test_long_text_shows_its_end(self):
        with mock.patch.object(QPainter, 'drawText') as draw:
            self.screen.text = 'long text ' * 30 + 'end'
            self.screen.grab()
        shown = [c.args[2] for c in draw.call_args_list if str(c.args[2]).endswith('end')]
        self.assertTrue(shown)
        width = QFontMetricsF(theme.font(self.screen.s(30))).horizontalAdvance(shown[0])
        self.assertLess(width, 1920 - 192 - 100)

    def test_list_that_shrinks_keeps_a_result_focused(self):
        self.screen.zone, self.screen.r = 'results', 20
        del self.parent.apps[3:]
        self.screen.grab()
        self.assertEqual(self.screen.r, 2)
        self.parent.apps.clear()
        self.screen.grab()
        self.assertEqual(self.screen.zone, 'kbd')


# ====================================================================== youtube
def tile(vid, **changes):
    return {'tileRenderer': dict({'onSelectCommand': {'watchEndpoint': {'videoId': vid}},
                                  'metadata': {'tileMetadataRenderer': {'title': {'simpleText': vid}}}}, **changes)}


def shelf(*tiles):
    return {'shelfRenderer': {'content': {'horizontalListRenderer': {'items': list(tiles)}}}}


def entry(vid, published='2026-01-01T00:00:00+00:00', views='5'):
    return (f'<entry><yt:videoId>{vid}</yt:videoId><title>{vid}</title><published>{published}</published>'
            f'<media:group><media:community><media:statistics views="{views}"/></media:community></media:group></entry>')


def rss(*entries):
    return ('<feed xmlns="http://www.w3.org/2005/Atom" xmlns:yt="http://www.youtube.com/xml/schemas/2015" '
            'xmlns:media="http://search.yahoo.com/mrss/">' + ''.join(entries) + '</feed>').encode()


class YouTubeFaults(Folder):
    OLD = [{'title': 'Old', 'videos': [{'id': 'old', 'title': 'Old'}]}]

    def feed(self, cached=None, **cfg):
        self.cfg = dict({'enabled': True, 'use_account': False, 'channels': []}, **cfg)
        if cached is not None:
            (self.dir / 'youtube_cache.json').write_text(json.dumps(cached))
        feed = youtube.YouTubeFeed(None, self.dir, self.dir, lambda: self.cfg)
        feed.account = mock.Mock(available=mock.Mock(return_value=True))
        feed._thumbs = mock.Mock()
        self.addCleanup(lambda: feed.timer.stop())
        return feed

    def cached(self, source):
        return {'rows': self.OLD, 'source': source, 'fetched_at': time.time()}

    def test_change_during_a_refresh_is_not_lost(self):
        feed = self.feed(channels=[{'id': CHANNEL}])
        asked = []

        def videos(channels):
            asked.append(list(channels))
            if len(asked) == 1:
                self.cfg['channels'] = [{'id': 'new'}]
                feed.refresh()
            return []

        class Now:
            def __init__(self, target, **_):
                self.start = target
        self.patch(youtube, 'rss_videos', side_effect=videos)
        self.patch(youtube.threading, 'Thread', Now)
        feed.refresh()
        self.assertEqual(asked, [[{'id': CHANNEL}], [{'id': 'new'}]])
        self.assertFalse(feed._busy)

    def test_removed_channels_and_account_leave_home(self):
        for source in ('account', 'channels'):
            feed = self.feed(self.cached(source))
            feed._work()
            self.assertEqual(feed.rows, [])
            self.assertEqual(json.loads(feed.cache_file.read_text())['rows'], [])

    def test_no_network_keeps_the_rows(self):
        self.patch(youtube, '_get', side_effect=OSError('offline'))
        feed = self.feed(self.cached('channels'), channels=[{'id': CHANNEL}])
        feed._work()
        self.assertEqual(feed.rows, self.OLD)
        feed = self.feed(self.cached('account'), use_account=True)
        feed.account.browse.side_effect = OSError('offline')
        feed._work()
        self.assertEqual(feed.rows, self.OLD)

    def test_recommendations_survive_a_failure_after_them(self):
        feed = self.feed(use_account=True)
        feed.account.browse.side_effect = [
            {'c': [{'shelfRenderer': {'content': {'horizontalListRenderer': {
                'items': [tile('one')], 'continuations': [{'nextContinuationData': {'continuation': 't'}}]}}}}]},
            OSError('continuation'), OSError('subscriptions')]
        feed._work()
        self.assertEqual([v['id'] for r in feed.rows for v in r['videos']], ['one'])
        self.assertEqual(feed.source, 'account')

    def test_full_disk_does_not_hide_new_rows(self):
        feed = self.feed(channels=[{'id': CHANNEL}])
        self.patch(youtube, '_get', return_value=rss(entry('new')))
        self.patch(Path, 'write_text', side_effect=OSError('No space left on device'))
        seen = mock.Mock()
        feed.updated.connect(seen)
        feed._work()
        seen.assert_called_once()

    def test_damaged_cache_is_ignored(self):
        for data in ({'rows': None}, {'rows': [1]}, {'rows': [{'title': 't'}]}, {'rows': 'x'}, [],
                     {'rows': [{'title': 't', 'videos': [{}]}]}, {'rows': [], 'fetched_at': None}):
            self.assertEqual(self.feed(data).rows, [], data)

    def test_starts_without_its_pictures_folder(self):
        self.patch(Path, 'mkdir', side_effect=OSError('read-only'))
        self.feed()

    def test_only_whole_pictures_are_kept(self):
        feed = self.feed()
        get = self.patch(youtube, '_get', return_value=b'<html>' + b'sign in ' * 1000)
        self.assertFalse(feed._download_thumb('a'))
        self.assertIsNone(feed.thumb_path('a'))
        get.return_value = picture()
        real = Path.write_bytes

        def full(path, data):
            real(path, data[:100])
            raise OSError('No space left on device')
        with mock.patch.object(Path, 'write_bytes', full):
            self.assertFalse(feed._download_thumb('a'))
        self.assertIsNone(feed.thumb_path('a'))
        self.assertTrue(feed._download_thumb('a'))
        self.assertIsNotNone(feed.thumb_path('a'))
        self.assertEqual([p.name for p in self.dir.glob('youtube/*')], ['a.jpg'])

    def test_channel_with_accents_is_found(self):
        self.patch(youtube.time, 'sleep')
        for text in ('@EspañaTV', 'https://www.youtube.com/@Espa%C3%B1aTV', 'EspañaTV', 'youtube.com/@EspañaTV'):
            with mock.patch.object(youtube, '_get', side_effect=[
                    f'"externalId":"{CHANNEL}"'.encode(), rss()]) as get:
                self.assertEqual(youtube.resolve_channel(text)['id'], CHANNEL)
            self.assertEqual(get.call_args_list[0].args[0], 'https://www.youtube.com/@Espa%C3%B1aTV')

    def test_odd_video_does_not_hide_the_others(self):
        self.patch(youtube, '_get', return_value=rss(entry('a', views='many'), entry('', views='1'),
                                                     entry('b', published='2026-01-01T00:00:00')))
        self.assertEqual({v['id'] for v in youtube.rss_videos([{'id': CHANNEL}])}, {'a', 'b'})
        answer = [shelf(tile('a', header=None), tile('b', metadata=None), {'tileRenderer': None},
                        tile('c', onSelectCommand=[1]), tile('d')), {'shelfRenderer': {'content': None}}]
        found = [v['id'] for _, vids, _ in youtube.parse_shelves(answer, with_cont=True) for v in vids]
        self.assertEqual(found, ['a', 'b', 'd'])

    def test_session_file_that_vanishes_meanwhile(self):
        base = self.dir / 'Local Storage' / 'leveldb'
        base.mkdir(parents=True)
        (base / '1.log').write_bytes(b'"refreshToken":"1//abc"')
        (base / '2.log').symlink_to(self.dir / 'gone')
        self.patch(youtube, 'SESSION_DIRS', [str(self.dir)])
        self.assertEqual(youtube.find_refresh_token(), '1//abc')


# ====================================================================== rows of other apps
def source(**changes):
    item = {'id': '1', 'title': 'T', 'action': 'play', 'target': 'x', 'card': 'https://x/a.png'}
    return dict({'schema': sources.SCHEMA, 'id': 'app', 'name': 'App', 'app': {'play': ['/bin/sh', '{target}']},
                 'rows': [{'id': 'r', 'title': 'Row', 'items': [item]}]}, **changes)


class SourceFaults(Folder):
    def setUp(self):
        super().setUp()
        self.threads = []

        class Kept:
            def __init__(_, target, **__):
                _.start = lambda: self.threads.append(target)
        self.patch(sources.threading, 'Thread', Kept)

    def write(self, name, data):
        (self.dir / f'{name}.json').write_text(json.dumps(data))

    def feed(self):
        feed = sources.SourceFeed(None, self.dir, self.dir / 'cache')
        for timer in (feed._poll, feed._refresher):
            self.addCleanup(lambda t=timer, _=feed: t.stop())
        return feed

    def test_file_of_another_shape_does_not_stop_the_launcher(self):
        self.write('good', source(id='good'))
        self.write('a', source(rows={'a': 1}))
        self.write('b', source(rows=[{'id': 'c', 'title': 't', 'items': 5}]))
        big = source()
        big['rows'][0]['items'][0]['progress'] = 10 ** 400
        self.write('c', dict(big, id='big'))
        self.write('d', source(app={'play': ['/bin/\0sh']}))
        (self.dir / 'e.json').write_text('[' * 200_000)
        self.assertEqual(set(self.feed().sources), {'good', 'big'})

    def test_odd_characters_in_an_address_can_be_painted(self):
        data = source()
        data['rows'][0]['items'][0]['card'] = 'https://x/\ud800.png'
        self.write('a', data)
        feed = self.feed()
        self.assertIsNone(feed.image_path(feed.rows()[0][2]['items'][0]))

    def test_file_that_vanishes_meanwhile_does_not_empty_the_rest(self):
        self.write('a', source())
        (self.dir / 'b.json').symlink_to(self.dir / 'gone')
        self.assertEqual(set(self.feed().sources), {'app'})

    def test_app_removed_or_installed_later(self):
        exe = self.dir / 'player'
        self.write('a', source(app={'play': [str(exe), '{target}']}))
        feed = self.feed()
        self.assertEqual(feed.rows(), [])
        seen = mock.Mock()
        feed.updated.connect(seen)
        exe.write_text('')
        exe.chmod(0o755)
        feed.load()
        self.assertEqual(len(feed.rows()), 1)
        feed.load()
        self.assertEqual(seen.call_count, 1)
        exe.unlink()
        feed.load()
        self.assertEqual(feed.rows(), [])

    def download(self, feed, *answers):
        with mock.patch('urllib.request.urlopen', side_effect=answers) as asked:
            while self.threads:
                self.threads.pop(0)()
        return asked.call_count

    def test_pictures_wait_for_the_network(self):
        self.write('a', source())
        feed = self.feed()
        item = feed.rows()[0][2]['items'][0]
        self.download(feed, urllib.error.URLError('offline'))
        feed.load()
        self.download(feed, io.BytesIO(picture()))
        self.assertIsNotNone(feed.image_path(item))
        feed.load()
        self.assertEqual(self.threads, [])

    def test_picture_that_does_not_exist_is_asked_once(self):
        self.write('a', source())
        feed = self.feed()
        self.download(feed, urllib.error.HTTPError('u', 404, 'gone', {}, None))
        feed.load()
        self.assertEqual(self.threads, [])

    def test_pictures_of_a_file_changed_while_downloading(self):
        self.write('a', source())
        feed = self.feed()

        def answer(request, timeout):
            if request.full_url.endswith('a.png'):
                other = source()
                other['rows'][0]['items'][0]['card'] = 'https://x/b.png'
                self.write('a', dict(other, name='Another name'))
                feed.load()
            return io.BytesIO(picture())
        with mock.patch('urllib.request.urlopen', side_effect=answer):
            while self.threads:
                self.threads.pop(0)()
        self.assertIsNotNone(feed.image_path(feed.rows()[0][2]['items'][0]))

    def test_page_instead_of_a_picture_is_not_kept(self):
        self.write('a', source())
        feed = self.feed()
        self.download(feed, io.BytesIO(b'<html>' + b'sign in ' * 1000))
        self.assertIsNone(feed.image_path(feed.rows()[0][2]['items'][0]))


# ====================================================================== installed apps
class InstalledFaults(Folder):
    def test_percent_signs_of_an_address_are_kept(self):
        path = self.dir / 'a.desktop'
        path.write_text('[Desktop Entry]\nName=A\nExec=/bin/sh https://x/ma%%c3%%b1ana %U\n')
        self.assertEqual(installed_apps.parse_desktop(path, [])['path'], '/bin/sh https://x/ma%c3%b1ana')

    def test_flatpak_command_written_by_hand_is_the_same_app(self):
        entry = {'path': '/usr/bin/flatpak run --branch=stable --command=x org.example.App'}
        self.assertTrue(installed_apps.is_same_app({'path': 'flatpak run org.example.App'}, entry))
        self.assertFalse(installed_apps.is_same_app({'path': 'flatpak run org.example.Other'}, entry))


if __name__ == '__main__':
    unittest.main()
