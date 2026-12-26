"""Things that went wrong only now and then, or only on some computers."""
import os
import signal
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

from PyQt6.QtCore import QEvent, Qt  # noqa: E402
from PyQt6.QtGui import QKeyEvent  # noqa: E402
from PyQt6.QtWidgets import QApplication, QWidget  # noqa: E402

import FreeTVLauncher as app  # noqa: E402
from modules import i18n  # noqa: E402
from modules.atv import settings, single_instance, theme, youtube  # noqa: E402
from modules.atv.home import HomeScreen  # noqa: E402

qt = QApplication.instance() or QApplication([])
Launcher = app.FreeTVLauncher
ROOT = Path(app.__file__).resolve().parent


def wait(condition, seconds=3):
    end = time.monotonic() + seconds
    while not condition() and time.monotonic() < end:
        qt.processEvents()
        time.sleep(0.01)
    return condition()


class ErrorTest(unittest.TestCase):
    def test_an_error_in_a_timer_does_not_end_the_launcher(self):
        code = ('import sys, FreeTVLauncher as f; from PyQt6.QtCore import QCoreApplication, QTimer\n'
                'sys.excepthook = f.keep_going; a = QCoreApplication([])\n'
                'QTimer.singleShot(1, lambda: [][1]); QTimer.singleShot(50, a.quit); a.exec(); print("alive")')
        done = subprocess.run([sys.executable, '-c', code], capture_output=True, text=True, cwd=ROOT, timeout=60)
        self.assertEqual((done.returncode, done.stdout.strip().splitlines()[-1]), (0, 'alive'))
        self.assertIn('IndexError', done.stderr)


class ThreadTest(unittest.TestCase):
    """A QTimer started from a plain thread never fires."""

    def test_a_channel_is_added(self):
        L = mock.MagicMock()
        L.config_data = {}
        L.panel.text_input.side_effect = lambda title, text, done, **_: done('@x')
        found = {'id': 'UC1', 'name': 'X'}
        with mock.patch.object(youtube, 'resolve_channel', return_value=found):
            settings.youtube_channels_page(L).items[0].on()
            wait(lambda: L.config_data.get('youtube_channels'))
        self.assertEqual(L.config_data.get('youtube_channels'), [found])

    def test_the_video_catalog_can_be_updated_again(self):
        L = mock.MagicMock()
        vm = L.video_wallpaper_manager
        vm.catalog_url, vm.fetch_catalog.return_value = 'http://x', False
        update = next(i for i in settings.video_advanced_page(L).items if i.icon == 'refresh')
        update.on()
        self.assertTrue(wait(lambda: L.toast.call_count == 2))
        update.on()
        self.assertTrue(wait(lambda: vm.fetch_catalog.call_count == 2))

    def test_the_cover_of_the_music_is_drawn(self):
        L = mock.MagicMock()
        L._media_art = {}
        with tempfile.TemporaryDirectory() as tmp, mock.patch.object(app, 'CACHE_DIR', Path(tmp)), \
                mock.patch('urllib.request.urlopen') as urlopen:
            urlopen.return_value.read.return_value = b'x'
            Launcher._fetch_media_art(L, 'http://x/a.jpg')
            self.assertTrue(wait(lambda: L.home.update.called))


class YouTubeTest(unittest.TestCase):
    def test_a_video_opens_however_the_app_was_installed(self):
        L = mock.MagicMock()
        L.youtube_app = lambda: Launcher.youtube_app(L)
        L.youtube_command = Launcher.youtube_command
        L.apps = []
        L.is_running.return_value = False
        L._when_online = lambda name, go: go()
        with tempfile.TemporaryDirectory() as tmp:
            apps = Path(tmp) / 'applications'
            apps.mkdir()
            (apps / 'rocks.shy.VacuumTube.desktop').write_text(
                '[Desktop Entry]\nType=Application\nName=VacuumTube\nExec="/bin/true" --extract\n')
            with mock.patch.dict(os.environ, XDG_DATA_HOME=tmp):
                Launcher.open_youtube_video(L, {'id': 'abc'})
        L.launch_entry.assert_called_once()
        self.assertIn('/bin/true', L.launch_entry.call_args.kwargs['extra_command'])
        self.assertIn('watch?v=abc', L.launch_entry.call_args.kwargs['extra_command'])

    def test_topics_do_not_repeat_the_recommendations(self):
        feed = mock.MagicMock()
        feed.settings_fn.return_value = {'show_topics': True, 'show_subscriptions': False}
        video = [{'id': 'a'}]
        with tempfile.TemporaryDirectory() as tmp, \
                mock.patch.object(youtube, 'parse_shelves', return_value=[('Recommended', video, None),
                                                                          ('Music', [{'id': 'b'}], None)]), \
                mock.patch.object(youtube, 'more_tiles', return_value=[]):
            feed.cache_file = Path(tmp) / 'c.json'
            youtube.YouTubeFeed._work(feed)
        self.assertEqual([r['videos'][0]['id'] for r in feed.rows], ['a', 'b'])


class YouTubeNameTest(unittest.TestCase):
    PATH = 'flatpak run rocks.shy.VacuumTube'

    def test_a_saved_list_gets_the_new_name_and_keeps_those_of_the_user(self):
        L = mock.Mock(apps=[{'name': 'VacuumTube', 'path': self.PATH}, {'name': 'Tele', 'path': self.PATH}],
                      config_data={'recents': ['VacuumTube', 'Other']})
        Launcher._name_youtube(L)
        self.assertEqual([a['name'] for a in L.apps], ['YouTube', 'Tele'])
        self.assertEqual(L.config_data['recents'], ['YouTube', 'Other'])

    def test_installed_next_to_another_app_called_youtube(self):
        from modules.atv import installed_apps
        with tempfile.TemporaryDirectory() as tmp:
            (Path(tmp) / 'applications').mkdir()
            for file, name in (('web', 'YouTube'), ('rocks.shy.VacuumTube', 'VacuumTube')):
                (Path(tmp) / 'applications' / f'{file}.desktop').write_text(
                    f'[Desktop Entry]\nType=Application\nName={name}\nExec=/bin/true {file}\n')
            with mock.patch.object(installed_apps, '_data_dirs', return_value=[tmp]):
                found = installed_apps.scan_installed()
        self.assertEqual([a['name'] for a in found], ['YouTube', 'YouTube'])

    def test_the_store_uses_it_too(self):
        from modules import store
        for apps in ({}, {store.VACUUMTUBE: {'name': 'VacuumTube'}}):
            self.assertEqual(store.with_vacuumtube(apps, 'x86_64')[store.VACUUMTUBE]['name'], 'YouTube')


class LanguageTest(unittest.TestCase):
    def test_the_config_folder_of_the_user_is_respected(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp) / 'FreeTVLauncher'
            folder.mkdir()
            (folder / 'launcher_apps.json').write_text('{"language": "de"}')
            env = dict(os.environ, XDG_CONFIG_HOME=tmp)
            out = subprocess.run([sys.executable, '-c', 'from modules import i18n; print(i18n.LANGUAGE)'],
                                 capture_output=True, text=True, cwd=ROOT, env=env).stdout
        self.assertEqual(out.strip(), 'de')


class StaleMenuTest(unittest.TestCase):
    """The menu and the app being moved, when the list changes under them."""

    def setUp(self):
        L = self.L = mock.MagicMock()
        self.a, self.b = ({'name': n, 'path': n, 'category': 'Games'} for n in 'ab')
        self.video = {'name': 'Video', 'path': 'video'}
        L.apps, L.running, L.front, L.recents = [self.a, self.b], {9: self.video}, 9, []
        L.config_data = {'youtube_rows': False}
        L.home_order.return_value = ['@apps']
        L.is_favorite = Launcher.is_favorite
        parent = self.parent = QWidget()
        for name in ('apps', 'config_data', 'is_favorite', 'home_order', 'running', 'front'):
            setattr(parent, name, getattr(L, name))
        self.home = HomeScreen(parent, theme.Scale(1920, 1080), None)
        self.home.L = L
        self.home._sound = mock.Mock()
        self.home.zone = 'content'

    def focus(self, kind, col):
        self.home.row = next(i for i, r in enumerate(self.home.rows) if r['kind'] == kind)
        self.home.cols[self.home.row] = col

    def key(self, key):
        self.home.keyPressEvent(QKeyEvent(QEvent.Type.KeyPress, key, Qt.KeyboardModifier.NoModifier))

    def test_the_app_closes_with_its_menu_open(self):
        self.focus('open', 0)
        self.home.open_menu()
        self.assertIsNotNone(self.home.menu)
        self.L.running.clear()
        self.home.rebuild()
        self.assertIsNone(self.home.menu)

    def test_the_menu_is_never_about_another_app(self):
        self.focus('apps', 0)
        self.home.open_menu()
        self.L.apps.insert(0, {'name': 'new', 'path': 'new', 'category': 'Games'})
        self.home.rebuild()
        self.assertIsNone(self.home.menu)

    def test_the_menu_stays_when_nothing_changed(self):
        self.focus('apps', 0)
        self.home.open_menu()
        self.home.rebuild()
        self.assertIsNotNone(self.home.menu)

    def test_the_app_being_moved_is_removed(self):
        self.focus('apps', 1)
        self.home.moving = 1
        self.home.rebuild()
        self.assertEqual(self.home.moving, 1)
        self.L.apps.pop()
        self.home.rebuild()
        self.assertIsNone(self.home.moving)
        self.key(Qt.Key.Key_Left)


class LeftoverTest(unittest.TestCase):
    def test_a_frozen_one_can_close_by_itself(self):
        child = subprocess.Popen(['sleep', '60'])
        self.addCleanup(child.kill)
        os.kill(child.pid, signal.SIGSTOP)
        with mock.patch.object(single_instance, '_pids', lambda _: [child.pid] if child.poll() is None else []), \
                mock.patch.object(single_instance, '_is_main', return_value=True), \
                mock.patch.object(single_instance.subprocess, 'run') as kill:
            single_instance.close_leftovers('flatpak run rocks.shy.VacuumTube')
        kill.assert_not_called()
        self.assertEqual(child.returncode, -signal.SIGTERM)


class WifiTest(unittest.TestCase):
    def test_a_saved_network_whose_password_changed(self):
        L = mock.MagicMock()
        listing = {'list': '*:Casa:80:WPA2\n', 'show': 'Casa\n'}
        with mock.patch.object(settings, '_run', side_effect=lambda cmd, **_: listing.get(cmd[-1]) or listing['list']), \
                mock.patch.object(settings.sysset, '_bg', lambda work, done: done(work())), \
                mock.patch.object(settings.QTimer, 'singleShot', side_effect=lambda ms, fn: fn()), \
                mock.patch.object(settings.subprocess, 'Popen') as popen:
            popen.return_value.poll.return_value = popen.return_value.returncode = 4
            page = settings.wifi_page(L)
            L.panel.stack = [page]
            page.items[1].on()
        L.panel.text_input.assert_called_once()


class TextTest(unittest.TestCase):
    def test_the_texts_of_the_code_are_in_every_language(self):
        import ast
        texts = set()
        for file in [ROOT / 'FreeTVLauncher.py', *(ROOT / 'modules').rglob('*.py')]:
            for node in ast.walk(ast.parse(file.read_text(encoding='utf-8'))):
                if isinstance(node, ast.Call) and getattr(node.func, 'id', '') == 'tr' and node.args \
                        and isinstance(node.args[0], ast.Constant):
                    texts.add(node.args[0].value)
        for file in i18n.LOCALES_DIR.glob('*.json'):
            self.assertEqual(sorted(texts - set(i18n._read(file))), [], file.name)


if __name__ == '__main__':
    unittest.main()
