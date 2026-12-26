"""Faults in the wallpaper, the screensaver, the online photos, the video, the covers and the sounds."""
import json
import os
import resource
import signal
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

from PyQt6.QtCore import QBuffer, QIODevice, QTimer  # noqa: E402
from PyQt6.QtGui import QColor, QImage  # noqa: E402
from PyQt6.QtWidgets import QApplication, QWidget  # noqa: E402

from modules import background_manager, covers, online_photos, slideshow, sounds, video  # noqa: E402

ASSETS = Path(__file__).resolve().parent.parent / 'assets'
qt = QApplication.instance() or QApplication([])


def until(check, seconds=5):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        qt.processEvents()
        if check():
            return True
        time.sleep(0.01)
    return False


def photo(path, w=320, h=180, color='red'):
    img = QImage(w, h, QImage.Format.Format_RGB32)
    img.fill(QColor(color))
    assert img.save(str(path))
    return str(path)


def jpeg(w=1200, h=700):
    img = QImage(w, h, QImage.Format.Format_RGB32)
    img.fill(QColor('blue'))
    out = QBuffer()
    out.open(QIODevice.OpenModeFlag.WriteOnly)
    img.save(out, 'JPG', 92)
    return bytes(out.data())


class Temp(unittest.TestCase):
    def setUp(self):
        t = tempfile.TemporaryDirectory()
        self.addCleanup(t.cleanup)
        self.dir = Path(t.name)


class Slides(Temp):
    def widget(self):
        parent = QWidget()
        parent.resize(320, 180)
        w = slideshow.create_slideshow(parent, 'raster')
        w.setGeometry(0, 0, 320, 180)
        self.addCleanup(parent.deleteLater)
        self.addCleanup(w.stop)
        w.keep = parent
        return w

    def test_folder_on_a_dead_disk(self):
        good = photo(self.dir / 'a.png')
        real = os.stat

        def stat(p, *a, **k):
            if str(p).startswith('/dead'):
                raise OSError(5, 'Input/output error')
            return real(p, *a, **k)
        with mock.patch('os.stat', stat):
            self.assertEqual(slideshow.scan_folders(['/dead/photos', str(self.dir)]), [good])

    def test_playlist_skips_deleted_photos(self):
        for n in 'abc':
            photo(self.dir / f'{n}.png')
        p = slideshow.Playlist([str(self.dir)], 'sequential')
        (self.dir / 'a.png').unlink()
        (self.dir / 'b.png').unlink()
        self.assertEqual(p.next(), str(self.dir / 'c.png'))

    def test_huge_photo_is_shown(self):
        f = self.dir / 'huge.jpg'
        photo(f, 12000, 9000)
        img = slideshow._read(str(f))
        self.assertIsNotNone(img)
        self.assertAlmostEqual(img.width() / img.height(), 4 / 3, places=2)

    def test_very_long_photo_does_not_fill_the_memory(self):
        img = QImage(4000, 1, QImage.Format.Format_RGB32)
        img.fill(QColor('red'))
        out = slideshow._scaled(img, 192, 108, True)
        self.assertLess(out.width() * out.height(), 10 * 192 * 108)

    def test_damaged_image_shows_the_fallback(self):
        bad = self.dir / 'bad.jpg'
        bad.write_bytes(b'not a photo')
        w = self.widget()
        w.fallback = photo(self.dir / 'ok.png')
        w.show_static(str(bad))
        self.assertTrue(until(lambda: w.cur is not None))

    def test_photos_that_come_back(self):
        f = self.dir / 'photos'
        f.mkdir()
        photo(f / 'a.png')
        w = self.widget()
        p = slideshow.Playlist([str(f)], 'sequential')
        (f / 'a.png').rename(self.dir / 'away.png')
        w.start_playlist(p, interval_ms=100, transition='none', kenburns=False, pair=False)
        until(lambda: False, 0.5)
        self.assertIsNone(w.cur)
        (self.dir / 'away.png').rename(f / 'a.png')
        self.assertTrue(until(lambda: w.cur is not None))

    def test_motion_does_not_jump_with_the_interval(self):
        photo(self.dir / 'a.png', 1600, 900)
        w = self.widget()
        w.start_playlist(slideshow.Playlist([str(self.dir)], 'sequential'), interval_ms=2000,
                         transition='none', kenburns=True, pair=False)
        self.assertTrue(until(lambda: w.cur is not None))
        until(lambda: False, 0.8)
        with mock.patch.object(w, '_now', return_value=w._now()):
            before = w._src_rect(w.cur, w._now())
            w.configure(interval_ms=300000)
            after = w._src_rect(w.cur, w._now())
        self.assertAlmostEqual(before.width(), after.width(), delta=0.5)
        self.assertAlmostEqual(before.x(), after.x(), delta=0.5)


class Feed(Temp):
    def feed(self):
        return online_photos.OnlinePhotoFeed(self.dir / 'cache', (1920, 1080))

    def test_titles_without_html_codes(self):
        self.assertEqual(online_photos._strip_html('<b>Tom &amp; Ana</b>'), 'Tom & Ana')

    def test_cache_that_cannot_be_created(self):
        (self.dir / 'file').write_text('')
        online_photos.OnlinePhotoFeed(self.dir / 'file' / 'cache')      # must not raise

    def test_full_disk_saving_the_index(self):
        f = self.feed()
        with mock.patch.object(Path, 'write_text', side_effect=OSError(28, 'full')):
            f._save_index()

    def test_damaged_index_keeps_the_photos(self):
        for text in ('{"pho', '[]', '{"photos": []}'):
            with self.subTest(text):
                d = self.dir / 'cache' / 'bing'
                d.mkdir(parents=True, exist_ok=True)
                shot = photo(d / '0123456789abcdef.jpg')
                (self.dir / 'cache' / 'index.json').write_text(text)
                f = self.feed()
                self.assertTrue(os.path.exists(shot))
                self.assertEqual(f.captions(), {shot: ''})

    def test_cut_download_is_refused(self):
        f, dest = self.feed(), self.dir / 'x.jpg'
        data = jpeg()
        with mock.patch.object(online_photos, '_get', return_value=data[:len(data) // 3]):
            self.assertFalse(f._download('u', dest))
        self.assertFalse(dest.exists())
        with mock.patch.object(online_photos, '_get', return_value=data):
            self.assertTrue(f._download('u', dest))

    def test_full_disk_leaves_no_half_photo(self):
        f, dest = self.feed(), self.dir / 'x.jpg'
        old = resource.getrlimit(resource.RLIMIT_FSIZE)
        handler = signal.signal(signal.SIGXFSZ, signal.SIG_IGN)
        try:
            for limit in (100, 4096, 8192):
                with mock.patch.object(online_photos, '_get', return_value=jpeg()):
                    resource.setrlimit(resource.RLIMIT_FSIZE, (limit, old[1]))
                    try:
                        f._download('u', dest)
                    except OSError:
                        pass
                    finally:
                        resource.setrlimit(resource.RLIMIT_FSIZE, old)
                self.assertFalse(dest.exists(), limit)
                self.assertEqual(list(self.dir.glob('*.part')), [])
        finally:
            signal.signal(signal.SIGXFSZ, handler)

    def test_leftovers_are_removed(self):
        f = self.feed()
        d = self.dir / 'cache' / 'bing'
        d.mkdir()
        (d / 'old.part').write_bytes(b'half')
        with mock.patch.object(online_photos, '_bing_items', return_value=[]):
            f._work(['bing'])
        self.assertFalse((d / 'old.part').exists())

    def test_titles_survive_a_shutdown(self):
        f = self.feed()
        items = [{'id': 'a', 'url': 'a', 'caption': 'One'}, {'id': 'b', 'url': 'b', 'caption': 'Two'},
                 {'id': 'c', 'url': 'c', 'caption': 'Three'}]

        def download(url, dest):
            if url == 'c':
                raise SystemExit        # switched off half way
            dest.write_bytes(b'x')
            return True
        with mock.patch.object(online_photos, '_bing_items', return_value=items), \
                mock.patch.object(f, '_download', download), self.assertRaises(SystemExit):
            f._work(['bing'])
        self.assertEqual(set(self.feed().captions().values()), {'One', 'Two'})

    def test_lost_title_comes_back(self):
        f = self.feed()
        item = {'id': 'a', 'url': 'a', 'caption': 'One'}
        with mock.patch.object(online_photos, '_bing_items', return_value=[item]), \
                mock.patch.object(f, '_download', lambda url, dest: bool(dest.write_bytes(b'x'))):
            f._work(['bing'])
            f.index['photos'].clear()
            f._work(['bing'])
        self.assertEqual(list(f.captions().values()), ['One'])

    def test_paintings_found_twice(self):
        def get(url, *a, **k):
            if '/objects/' in url:
                n = int(url.rsplit('/', 1)[1])
                return {'primaryImage': f'http://x/{n}.jpg', 'title': f'T{n}', 'isPublicDomain': True, 'objectID': n}
            return {'objectIDs': list(range(1, 11)), 'total': 10}
        with mock.patch.object(online_photos, '_get', get), \
                mock.patch.object(online_photos.random, 'shuffle', lambda x: x.sort()), \
                mock.patch.object(online_photos.time, 'sleep', lambda s: None):
            self.assertGreater(len(online_photos._met_items(5)), 5)


class Player:
    def __init__(self):
        self.time_pos, self.idle_active, self.pause, self.played = None, True, False, []

    def play(self, url):
        self.played.append(url)

    def terminate(self):
        pass


class WithManager(Temp):
    def manager(self, **wallpaper):
        parent = QWidget()
        parent.resize(320, 180)
        self.addCleanup(parent.deleteLater)
        patch = mock.patch.object(online_photos, 'default_cache_dir', return_value=self.dir / 'cache')
        patch.start()
        self.addCleanup(patch.stop)
        off = mock.patch.object(online_photos.OnlinePhotoFeed, '_work', lambda f, s: setattr(f, '_busy', False))
        off.start()
        self.addCleanup(off.stop)
        bm = background_manager.BackgroundManager(parent, {'wallpaper': {'renderer': 'raster', **wallpaper}}, ASSETS)
        bm.initialize()
        self.addCleanup(bm.cleanup)
        return bm


class Backgrounds(WithManager):
    def test_missing_image_shows_the_default_one(self):
        bm = self.manager(mode='image', image='/nowhere/a.jpg')
        self.assertTrue(until(lambda: bm.widget.cur is not None))

    def test_slow_folder_does_not_block(self):
        photo(self.dir / 'a.png')
        real = slideshow.scan_folders

        def slow(folders, *a, **k):
            if str(self.dir) in map(str, folders):
                time.sleep(1.5)
            return real(folders, *a, **k)
        with mock.patch.object(slideshow, 'scan_folders', slow):
            start = time.monotonic()
            bm = self.manager(mode='slideshow', slideshow_origin='folders', folders=[str(self.dir)])
            self.assertLess(time.monotonic() - start, 1)
            self.assertTrue(until(lambda: bm.widget.playlist is not None and bm.widget.cur is not None))

    def test_folder_answer_after_changing_the_mode(self):
        photo(self.dir / 'a.png')
        bm = self.manager(mode='slideshow', slideshow_origin='folders', folders=[str(self.dir)])
        bm._apply('solid')
        until(lambda: False, 0.5)
        self.assertIsNone(bm.widget.playlist)

    def test_without_network_it_tries_again_soon(self):
        bm = self.manager(mode='image')
        bm.active_mode, bm._waiting_online, bm.feed.offline = 'ambient', True, True
        with mock.patch.object(background_manager.QTimer, 'singleShot') as later, \
                mock.patch.object(bm.feed, 'count', return_value=0):
            bm._on_feed_updated(0)
        self.assertEqual([c.args[1] for c in later.call_args_list], [bm._refresh_online])

    def test_deleted_online_photos_are_replaced(self):
        d = self.dir / 'cache' / 'bing'
        d.mkdir(parents=True)
        (self.dir / 'cache' / 'index.json').write_text(json.dumps(
            {'format': online_photos.CACHE_FORMAT, 'photos': {'bing/a.jpg': {}}, 'refreshed': {}}))
        photo(d / 'a.jpg')
        bm = self.manager(mode='ambient', ambient_origin='online', online_sources=['bing'])
        self.assertTrue(until(lambda: bm.widget.playlist is not None and bm.widget.cur is not None))
        first = bm.widget.playlist
        bm.clear_online_cache()
        self.assertTrue(until(lambda: bm.widget.playlist is not first))


class Videos(WithManager):
    def wallpaper(self, entries=({'url_1080p': 'http://x/1.mp4'},)):
        """The video as wallpaper, with a pretend player and clock."""
        bm = self.manager(mode='image')
        until(lambda: False, 0.1)
        self.clock = 1000.0
        self.asked = 0
        for p in (mock.patch.object(video, 'CACHE_FILE', self.dir / 'videos.json'),
                  mock.patch.object(video, '_own_entries', lambda: []),
                  mock.patch.object(video.time, 'monotonic', lambda: self.clock)):
            p.start()
            self.addCleanup(p.stop)
        self.timers = QWidget()
        self.addCleanup(self.timers.deleteLater)
        v = video.VideoWallpaper(self.timers, {}, bm)
        bm.video = v
        v._remote = list(entries)

        def start():
            v.player, v.surface = Player(), QWidget(bm.parent)
            v.surface.release = lambda: None
            return True

        def refresh():
            self.asked += 1
        for name, f in (('_start', start), ('_refresh_in_background', refresh)):
            p = mock.patch.object(v, name, f)
            p.start()
            self.addCleanup(p.stop)
        self.addCleanup(v._stop)
        return v, bm

    def wait(self, seconds):
        """The clock goes on and the timers fire, without really waiting."""
        for _ in range(seconds):
            self.clock += 1
            for t in self.timers.findChildren(QTimer):
                if not t.isActive():
                    t.setProperty('waited', 0)
                    continue
                waited = (t.property('waited') or 0) + 1000
                t.setProperty('waited', waited)
                if waited >= t.interval():
                    t.setProperty('waited', 0)
                    if t.isSingleShot():
                        t.stop()
                    t.timeout.emit()

    @staticmethod
    def photo_shown(bm):
        return bm.widget.isVisibleTo(bm.parent)

    def test_video_starts_with_the_launcher(self):
        v, bm = self.wallpaper()
        bm.mode = 'video'
        bm.attach_video(v)
        bm.start_deferred()
        self.assertEqual(len(v.player.played) if v.player else 0, 1)

    def test_photo_until_the_video_is_seen(self):
        v, bm = self.wallpaper()
        v.toggle_enabled(True)
        self.assertTrue(self.photo_shown(bm))
        v.player.time_pos = 0.1
        self.wait(2)
        self.assertFalse(self.photo_shown(bm))

    def test_network_lost_while_playing(self):
        v, bm = self.wallpaper()
        v.toggle_enabled(True)
        v.player.time_pos = 1.0
        self.wait(30)
        v.player.time_pos = None
        self.wait(30)
        self.assertTrue(self.photo_shown(bm))
        self.assertGreater(len(v.player.played), 1)

    def test_empty_catalog_is_asked_for_again(self):
        v, bm = self.wallpaper(entries=())
        v.toggle_enabled(True)
        self.wait(150)
        self.assertGreater(self.asked, 1)
        self.assertLess(self.asked, 5)

    def test_no_change_of_video_behind_an_app(self):
        v, bm = self.wallpaper()
        v.pause_for_app_focus()
        v.toggle_enabled(True)
        self.wait(1300)
        self.assertEqual(len(v.player.played), 1)
        v.resume_from_app_focus()
        self.wait(5)
        v.player.time_pos = 1.0
        self.wait(2)
        self.assertFalse(self.photo_shown(bm))

    def test_catalog_answers(self):
        v, bm = self.wallpaper()
        good = [{'url_1080p': 'http://x/1.mp4'}]
        v._remote = list(good)
        for bad in ([], {'error': 'x'}):
            with mock.patch.object(video.requests, 'get', return_value=mock.Mock(json=lambda bad=bad: bad)):
                v.fetch_catalog(force=True)
            self.assertEqual(v._remote, good)

    def test_catalog_with_a_full_disk(self):
        v, bm = self.wallpaper(entries=())
        good = [{'url_1080p': 'http://x/1.mp4'}]
        with mock.patch.object(video.requests, 'get', return_value=mock.Mock(json=lambda: good)), \
                mock.patch.object(Path, 'write_text', side_effect=OSError(28, 'full')):
            self.assertTrue(v.fetch_catalog(force=True))
        self.assertEqual(v._remote, good)

    def test_videos_folder_on_a_full_disk(self):
        with mock.patch.object(Path, 'mkdir', side_effect=OSError(28, 'full')):
            video.user_videos_dir()


class CoversAndSounds(Temp):
    def cover(self, content):
        with open(self.dir / 'App.png', 'wb') as f:
            f.write(b'the cover it had')
        source = covers.CoverSource('key', self.dir)
        with mock.patch.object(source, '_get', side_effect=[[{'id': 1}], [{'url': 'http://x/a.png'}]]), \
                mock.patch.object(covers, 'safe_name', return_value='App'), \
                mock.patch.object(covers.requests, 'get', return_value=mock.Mock(content=content)):
            return source.download('App')

    def test_cover_that_is_not_an_image(self):
        self.assertIsNone(self.cover(b'<html>sign in to the wifi</html>'))
        self.assertEqual((self.dir / 'App.png').read_bytes(), b'the cover it had')

    def test_cover_with_a_full_disk(self):
        def full(path, data):
            with open(path, 'wb') as f:
                f.write(data[:10])
            raise OSError(28, 'full')
        content = jpeg()
        with mock.patch.object(Path, 'write_bytes', full), self.assertRaises(OSError):
            self.cover(content)
        self.assertEqual([(f.name, f.read_bytes()) for f in self.dir.iterdir()], [('App.png', b'the cover it had')])

    def test_mixer_that_starts_late(self):
        s = sounds.Sounds(True)
        clip = mock.Mock()
        with mock.patch.object(s, '_load', side_effect=[{}, {'select': clip}]) as load, \
                mock.patch('time.monotonic', side_effect=lambda: self.t):
            self.t = 100
            s._play('select')
            s._play('select')
            self.assertEqual(load.call_count, 1)
            self.t = 120
            s._play('select')
        clip.play.assert_called_once()


if __name__ == '__main__':
    unittest.main()
