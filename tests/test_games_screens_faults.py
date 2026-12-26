"""Faults in the games screens: the wrong game focused, keys that went too far, frozen or silent pages."""
import os
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

from PyQt6.QtCore import QBuffer, QEvent, QIODevice, QRect, Qt # noqa: E402
from PyQt6.QtGui import QFontMetrics, QImage, QKeyEvent, QPixmap  # noqa: E402
from PyQt6.QtWidgets import QApplication, QWidget  # noqa: E402

import FreeTVLauncher as launcher  # noqa: E402
from modules.atv import cover_picker, games_settings, system_settings as sysset, theme  # noqa: E402
from modules.atv.games import GamesScreen  # noqa: E402
from modules.atv.panel import SidePanel  # noqa: E402
from modules.atv.theme import font  # noqa: E402
from modules.games import covers  # noqa: E402
from modules.games.emulators import EMULATORS  # noqa: E402
from modules.i18n import tr  # noqa: E402

app = QApplication.instance() or QApplication([])
Launcher = launcher.FreeTVLauncher
EMU = next(iter(EMULATORS))
FULL = OSError(28, 'No space left on device')


def press(widget, key, repeat=False):
    widget.keyPressEvent(QKeyEvent(QEvent.Type.KeyPress, key, Qt.KeyboardModifier.NoModifier, '', repeat))


def game(n):
    return {'path': f'/roms/{n:04}.iso', 'title': f'Game {n:04}', 'raw': f'Game {n:04}', 'emu': EMU,
            'platform': EMULATORS[EMU].platform}


def wait(condition, seconds=5):
    end = time.monotonic() + seconds
    while not condition() and time.monotonic() < end:
        app.processEvents()
        time.sleep(0.01)
    return condition()


def png():
    image = QImage(20, 30, QImage.Format.Format_RGB32)
    image.fill(Qt.GlobalColor.red)
    out = QBuffer()
    out.open(QIODevice.OpenModeFlag.WriteOnly)
    image.save(out, 'PNG')
    return bytes(out.data())


class ScreenCase(unittest.TestCase):
    def setUp(self):
        self.parent = QWidget()
        self.parent.resize(1920, 1080)
        self.favorites = set()
        self.store = mock.MagicMock()
        self.store.last_played.return_value = 0
        self.store.plays.return_value = 0
        self.store.is_favorite.side_effect = self.favorites.__contains__
        self.store.toggle_favorite.side_effect = lambda p: self.favorites.symmetric_difference_update({p})
        self.library, self.covers = mock.MagicMock(busy=False), mock.MagicMock()
        self.covers.local.return_value = None
        self.screen = GamesScreen(self.parent, theme.Scale(1920, 1080), mock.MagicMock(), self.store,
                                  self.library, self.covers)

    def open(self, count, *where, **how):
        self.library.snapshot.return_value = [game(n) for n in range(count)]
        self.screen.open(*where, **how)

    @property
    def path(self):
        return self.screen.current()['path']


class KeysTest(ScreenCase):
    def test_a_held_back_does_not_close_the_screen(self):
        """The press closed what was in front (the panel, a question); its repeats came here."""
        self.open(3)
        closed = []
        self.screen.closed.connect(lambda: closed.append(True))
        press(self.screen, Qt.Key.Key_Escape, repeat=True)
        self.assertEqual(closed, [])
        press(self.screen, Qt.Key.Key_Escape)
        self.assertEqual(closed, [True])

    def test_a_held_favorite_changes_once(self):
        self.open(3)
        press(self.screen, Qt.Key.Key_F)
        press(self.screen, Qt.Key.Key_F, repeat=True)
        self.assertEqual(self.favorites, {self.path})

    def test_keys_while_a_game_opens(self):
        """They moved the selection, and closing the game landed on another one."""
        self.open(3)
        self.parent.inputs_enabled = False
        press(self.screen, Qt.Key.Key_Right)
        self.assertEqual(self.path, game(0)['path'])
        self.parent.inputs_enabled = True
        press(self.screen, Qt.Key.Key_Right)
        self.assertEqual(self.path, game(1)['path'])


class SelectionTest(ScreenCase):
    def test_a_game_asked_for_before_the_first_scan_ends(self):
        self.open(0, 'all', select=game(2)['path'])
        self.screen.set_games([game(n) for n in range(5)])
        self.assertEqual(self.path, game(2)['path'])

    def test_but_not_once_the_user_moved(self):
        self.open(2, 'all', select=game(4)['path'])
        press(self.screen, Qt.Key.Key_Right)
        self.screen.set_games([game(n) for n in range(5)])
        self.assertEqual(self.path, game(1)['path'])

    def test_a_list_that_is_gone_keeps_the_game(self):
        self.open(5, 'fav', select=game(3)['path'])
        self.assertEqual((self.screen.tab, self.path), ('all', game(3)['path']))

    def test_a_game_that_leaves_the_list_hands_over_to_its_neighbour(self):
        self.favorites.update(game(n)['path'] for n in range(5))
        self.open(5, 'fav', select=game(3)['path'])
        press(self.screen, Qt.Key.Key_F)
        self.assertEqual(self.path, game(4)['path'])


class LibraryTest(ScreenCase):
    def test_a_large_library_does_not_read_every_cover(self):
        """Each one is a dozen looks at the disk, on the thread that draws."""
        self.open(3000)
        self.screen.grab()
        self.assertLess(self.covers.local.call_count, 60)
        self.assertGreater(self.covers.local.call_count, 0)

    def test_a_cover_that_arrives_is_drawn(self):
        self.open(1)
        self.screen.grab()
        self.screen.cover_ready(game(0)['path'], '/covers/a.png')
        self.screen.art._load.return_value = QPixmap(10, 10)
        self.screen.grab()
        self.screen.art._load.assert_called_with('/covers/a.png')

    def test_a_long_word_fits_its_card(self):
        s, w, h = self.screen.s, 182, 210
        for title in ('Teenage Mutant Ninja Turtles', 'Donaudampfschifffahrtsgesellschaft',
                      'The Lord of the Rings: The Battle for Middle-earth II - The Rise of the Witch-king'):
            with self.subTest(title):
                f, flags = self.screen._title_font(title, w, h)
                box = QFontMetrics(f).boundingRect(QRect(0, 0, w, 9999), flags, title)
                self.assertLessEqual(box.width(), w)
                self.assertLessEqual(box.height(), h)
        self.assertEqual(self.screen._title_font('Halo', w, h)[0], font(s(30), theme.QFont.Weight.Bold))

    def test_no_image_is_not_cut_in_the_cover_picker(self):
        """In Italian it is wider than a cover."""
        picker = cover_picker.CoverPicker(self.parent, theme.Scale(1920, 1080), self.covers)
        picker.resize(1920, 1080)
        picker.game, picker.results, picker.data = game(0), [('A', ''), ('B', '')], {0: None, 1: None}
        w, h, gap, margin, *_ = picker._metrics()

        def edges(text):
            with mock.patch.object(cover_picker, 'tr', lambda t: text if t == 'No image' else t):
                image = picker.grab().toImage()
            left = int(margin + w + gap)
            return [image.copy(x, 260, 5, int(h) - 40) for x in (left, left + int(w) - 5)]
        self.assertEqual(edges('Nessuna immagine'), edges(''))

    def test_one_game_is_not_plural(self):
        self.assertEqual(games_settings.games_text(1), tr('1 game'))
        self.assertEqual(games_settings.games_text(2), tr('{0} games').format(2))


class SettingsCase(unittest.TestCase):
    def setUp(self):
        self.L = mock.MagicMock()
        self.parent = QWidget()
        self.L.panel = self.panel = SidePanel(self.parent, theme.Scale(1920, 1080))
        self.emu = EMULATORS[EMU]

    def item(self, page, title):
        return next(i for i in page.items if i.title == title)


class SettingsTest(SettingsCase):
    def test_the_count_follows_the_scan(self):
        self.L.glib.snapshot.return_value = []
        with mock.patch.object(games_settings.detect, 'installed', return_value=[]):
            again = self.item(games_settings.games_page(self.L), tr('Scan again'))
        self.L.glib.snapshot.return_value = [game(0)]
        again.invalidate_all()
        self.assertEqual(again.subtitle, tr('1 game'))

    def test_another_program_brings_its_games(self):
        page = games_settings.program_page(self.L, self.emu)
        self.item(page, tr('Automatic')).on()
        self.L.emulators_changed.assert_called_once()

    def set_up(self, answer, found=True, pads=('Pad',)):
        page = games_settings.controller_page(self.L, self.emu)
        with mock.patch.object(games_settings.launch, 'setup_controllers', side_effect=answer), \
                mock.patch.object(games_settings.detect, 'find', return_value=found), \
                mock.patch.object(games_settings.controllers, 'pads', return_value=list(pads)):
            self.item(page, tr('Set up now')).on()
        return self.L.toast.call_args.args[0]

    def test_why_the_controller_was_not_set_up(self):
        self.assertEqual(self.set_up([1]), tr('Controller set up'))
        self.assertEqual(self.set_up([0], pads=()), tr('No controller found'))
        self.assertEqual(self.set_up([0], found=None), tr('{0} not installed').format(self.emu.name))
        self.assertEqual(self.set_up(FULL), tr('Could not set up {0}').format(self.emu.name))


class BrowserTest(SettingsCase):
    def setUp(self):
        super().setUp()
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        (self.root / 'psp').mkdir()
        (self.root / 'psp' / 'inside').mkdir()
        (self.root / 'a.iso').write_text('x')
        self.picked = []

    def browse(self, mode='file'):
        page = games_settings.browser_page(self.L, self.root, mode, self.picked.append)
        self.panel.open(page)
        return page

    def titles(self, page):
        return [i.title for i in page.items]

    def test_a_slow_disk_does_not_stop_the_screen(self):
        answer, real = threading.Event(), os.scandir
        self.addCleanup(answer.set)
        drawing = threading.current_thread()

        def slow(path):
            self.assertIsNot(threading.current_thread(), drawing)
            answer.wait(5)
            return real(path)
        with mock.patch.object(games_settings.os, 'scandir', slow):
            page = self.browse()
            self.assertIn(tr('Loading…'), self.titles(page))
            answer.set()
            self.assertTrue(wait(lambda: 'a.iso' in self.titles(page)))
        self.assertNotIn(tr('Loading…'), self.titles(page))

    def test_a_late_answer_of_another_folder(self):
        page = self.browse()
        self.assertTrue(wait(lambda: 'psp' in self.titles(page)))
        late = []
        with mock.patch.object(sysset, '_bg', lambda work, done: late.append((work, done))):
            self.item(page, 'psp').on()
            self.panel.refresh()
            self.item(page, tr('Up')).on()
            self.panel.refresh()
        for work, done in reversed(late):
            done(work())
        self.assertIn('a.iso', self.titles(page))
        self.assertNotIn('inside', self.titles(page))

    def test_a_folder_that_cannot_be_read(self):
        with mock.patch.object(games_settings.os, 'scandir', side_effect=PermissionError):
            page = self.browse()
            self.assertTrue(wait(lambda: tr('Cannot open this folder') in self.titles(page)))


class CoverTest(unittest.TestCase):
    """The cover the user chose, with a disk or a file that fails."""
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.L = mock.MagicMock()
        self.L.gcovers = covers.Covers(self.root)
        self.L._cover_set = lambda *a: Launcher._cover_set(self.L, *a)
        self.game = dict(game(0), path=str(self.root / 'g.iso'))
        Launcher.set_chosen_cover(self.L, self.game, png())
        self.before = self.L.gcovers.local(self.game)
        self.assertTrue(self.before)
        self.L.reset_mock()

    def said(self, text):
        self.assertEqual(self.L.toast.call_args.args[0], text)
        self.L.games.cover_ready.assert_not_called()
        self.assertEqual(self.L.gcovers.local(self.game), self.before)

    def test_a_full_disk(self):
        with mock.patch.object(covers.paths, 'write_whole', side_effect=FULL):
            Launcher.set_chosen_cover(self.L, self.game, png())
        self.said(tr('Could not save the cover'))

    def test_a_file_that_cannot_be_read(self):
        Launcher.set_game_cover(self.L, self.game, self.root / 'gone.png')
        self.said(tr('Could not open {0}').format('gone.png'))

    def test_a_damaged_image(self):
        broken = self.root / 'broken.png'
        broken.write_bytes(png()[:20])
        Launcher.set_game_cover(self.L, self.game, broken)
        self.said(tr('Not an image'))

    def test_a_good_one(self):
        Launcher.set_chosen_cover(self.L, self.game, png())
        self.assertEqual(self.L.toast.call_args.args[0], tr('Cover set'))
        self.L.games.cover_ready.assert_called_once()


class DownloadTest(unittest.TestCase):
    """Asking for a download while another one runs, and the search for missing covers."""
    BUSY = 'A download is already in progress…'

    def test_covers_asked_for_during_a_download(self):
        L = mock.MagicMock()
        L._cover_job.isRunning.return_value = True
        with mock.patch.object(launcher, 'GameCoverWorker') as worker:
            Launcher.fetch_game_covers(L, [game(0)], force=True)
            self.assertEqual(L.toast.call_args.args[0], tr(self.BUSY))
            L.toast.reset_mock()
            Launcher.fetch_game_covers(L, silent=True)          # by itself, after a scan
            L.toast.assert_not_called()
        worker.assert_not_called()

    def test_a_scan_asks_in_silence(self):
        L = mock.MagicMock()
        L.main_call.side_effect = lambda fn: fn()
        Launcher.games_changed(L)
        L.fetch_game_covers.assert_called_once_with(silent=True)

    def test_a_bios_asked_for_during_a_download(self):
        L = mock.MagicMock()
        with mock.patch.object(launcher, 'BiosWorker') as worker:
            Launcher.fetch_bios(L, mock.Mock(id='x'), 'http://example.invalid')
        self.assertEqual(L.toast.call_args.args[0], tr(self.BUSY))
        worker.assert_not_called()

    def test_the_disk_is_not_asked_by_the_interface(self):
        with tempfile.TemporaryDirectory() as folder:
            store = covers.Covers(folder)
            have, missing = dict(game(0), path=f'{folder}/a.iso'), dict(game(1), path=f'{folder}/b.iso')
            file = store.choose(have, png())
            L = mock.MagicMock(_cover_job=None, gcovers=store)
            L.glib.snapshot.return_value = [have, missing]
            asked, threads = [], []
            real = store.local

            def local(g):
                threads.append(threading.current_thread() is threading.main_thread())
                return real(g)
            with mock.patch.object(store, 'local', local), \
                    mock.patch.object(store, '_libretro_urls', side_effect=lambda g: asked.append(g['title']) or []):
                Launcher.fetch_game_covers(L)
                self.assertTrue(L._cover_job.wait(5000))
            self.assertEqual(asked, ['Game 0001'])              # only the one without a cover
            self.assertNotIn(True, threads)
            self.assertEqual(store.local(have), file)


# an emulator that writes its settings, as it had them, when it is asked to close
SAVES = '''import signal, sys, time
def save(*_):
    open(sys.argv[1], 'w').write('old')
    sys.exit(0)
for s in (signal.SIGTERM, signal.SIGINT, signal.SIGHUP):
    signal.signal(s, save)
open(sys.argv[1] + '.up', 'w')
time.sleep(30)
'''


class ReplacedGameTest(unittest.TestCase):
    def test_the_game_left_does_not_undo_the_settings_of_the_next(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        root = Path(folder.name)
        config = root / 'emu.ini'
        (root / 'emu.py').write_text(SAVES)
        proc = subprocess.Popen(f'{sys.executable} {root / "emu.py"} {config}; true', shell=True, start_new_session=True)
        self.addCleanup(proc.kill)
        self.assertTrue(wait(Path(f'{config}.up').exists))
        L = mock.MagicMock(front=None, inputs_enabled=True, desktop_open=False, frozen={}, closing={})
        L.running = {proc.pid: {'name': 'A', 'path': 'emu a', 'game': game(0)}}
        L.pid_of.return_value = proc.pid
        L._state_game.side_effect = lambda g: g
        L._forget_app.side_effect = L.running.pop
        L._after_closing = None
        for name in ('close_app', 'play_game', '_end_game', '_ask_to_end', '_check_closing', '_wait_to_open',
                     '_forget_next', '_open_next'):
            setattr(L, name, getattr(Launcher, name).__get__(L))

        def entry(*_):
            config.write_text('new')
            return {'name': 'B', 'path': 'emu b', 'game': game(1)}
        with mock.patch.object(launcher.game_launch, 'entry', entry), mock.patch.object(launcher.keysend, 'prepare'):
            Launcher.play_game(L, dict(game(1), replace=True), state=None)
            self.assertTrue(wait(lambda: L.launch_entry.called))
        self.assertIsNotNone(proc.wait(5))              # it had ended before
        self.assertEqual(config.read_text(), 'new')
        L.launch_entry.assert_called_once()


if __name__ == '__main__':
    unittest.main()
