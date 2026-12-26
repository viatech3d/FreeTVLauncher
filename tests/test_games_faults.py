"""Games: damaged files, full disks, odd names and servers in trouble must not lose anything."""
import errno
import os
import tempfile
import threading
import time
import unittest
import zipfile
from pathlib import Path
from unittest import mock

import requests

from modules.games import bios, detect, identify, inifile, launch, library, paths, states
from modules.games.covers import RETRY_S, Covers
from modules.games.emulators import EMULATORS, n64_checksum
from modules.games.store import Store
from tests.test_games_core import fake_bios, gc_image, sony_image

PNG = b'\x89PNG\r\n\x1a\n'
ODD = os.fsdecode(b'/roms/Pok\xe9mon.iso')           # a name in an old encoding


class Base(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)

    def full_disk(self, room=5):
        """From now on only `room` bytes of each file fit, as with a full disk."""
        real = open

        def small(file, mode='r', *args, **kw):
            f = real(file, mode, *args, **kw)
            if 'w' in mode:
                write = f.write

                def cut(data):
                    write(data[:room])
                    f.flush()
                    raise OSError(errno.ENOSPC, 'No space left on device')
                f = mock.MagicMock(wraps=f)
                f.write = cut
                f.__enter__.return_value = f
                f.__exit__.side_effect = lambda *a: f.close()
            return f
        for name in ('builtins.open', 'io.open'):
            patch = mock.patch(name, small)
            patch.start()
            self.addCleanup(patch.stop)

    def files(self, folder):
        return sorted(f.name for f in Path(folder).iterdir())


class SettingsOfTheEmulatorTest(Base):
    def setUp(self):
        super().setUp()
        self.ini = self.root / 'emu.ini'

    def test_unreadable_file_is_not_replaced(self):
        self.ini.write_text('[Pad]\nA = 1\n')
        with mock.patch.object(Path, 'read_text', side_effect=OSError(errno.EIO, 'read error')), \
                mock.patch.object(Path, 'read_bytes', side_effect=OSError(errno.EIO, 'read error')):
            with self.assertRaises(OSError):
                inifile.update(self.ini, {('UI', 'x'): 1})
        self.assertEqual(self.ini.read_text(), '[Pad]\nA = 1\n')

    def test_letters_in_another_encoding_are_kept(self):
        self.ini.write_bytes(b'[Folders]\nGames = /home/tv/Pok\xe9mon\n')
        inifile.update(self.ini, {('UI', 'x'): 1})
        self.assertIn(b'Games = /home/tv/Pok\xe9mon\n', self.ini.read_bytes())

    def test_linked_file_stays_a_link(self):
        real = self.root / 'dotfiles.ini'
        real.write_text('[UI]\nx = 0\n')
        self.ini.symlink_to(real)
        inifile.update(self.ini, {('UI', 'x'): 1})
        self.assertTrue(self.ini.is_symlink())
        self.assertIn('x = 1', real.read_text())

    def test_permissions_are_kept(self):
        self.ini.write_text('[Account]\npassword = x\n')
        seen, fsync = [], os.fsync
        for mode in (0o600, 0o640):
            self.ini.chmod(mode)
            with mock.patch('os.fsync', side_effect=lambda f: (seen.append(os.fstat(f).st_mode & 0o777), fsync(f))):
                inifile.update(self.ini, {('UI', 'x'): mode})
            self.assertEqual(self.ini.stat().st_mode & 0o777, mode)
            self.assertEqual(seen[-1], mode)            # nor can it be read by others meanwhile

    def test_full_disk_leaves_the_file_and_no_half_backup(self):
        self.ini.write_text('[UI]\nx = 0\n')
        self.full_disk()
        with self.assertRaises(OSError):
            inifile.update(self.ini, {('UI', 'x'): 1})
        self.assertEqual(self.files(self.root), ['emu.ini'])
        self.assertEqual(self.ini.read_text(), '[UI]\nx = 0\n')

    def test_full_disk_leaves_a_whole_file_of_ours(self):
        inifile.write_keeping_backup(self.ini, 'the first keyboard')
        (self.root / 'emu.ini.ftvl-backup').write_text('theirs')
        self.full_disk()
        with self.assertRaises(OSError):
            inifile.write_keeping_backup(self.ini, 'the second keyboard')
        self.assertEqual(self.ini.read_text(), 'the first keyboard')


class StoreTest(Base):
    def test_damaged_file_is_kept_aside(self):
        for name in ('games.json', 'games_stats.json'):
            (self.root / name).write_text('{"/g/x.iso": {"fav": true, "seco')
        store = Store(self.root)
        store.toggle_favorite('/g/y.iso')
        store.frontend = True
        for name in ('games.json', 'games_stats.json'):
            self.assertIn('/g/x.iso', (self.root / f'{name}.corrupt').read_text(), name)

    def test_disk_that_fails_for_a_moment_loses_nothing(self):
        before = Store(self.root)
        before.toggle_favorite('/g/x.iso')
        before.add_path('dolphin', '/g')
        saved = {name: (self.root / name).read_bytes() for name in ('games.json', 'games_stats.json')}
        with mock.patch.object(Path, 'read_text', side_effect=OSError(errno.EIO, 'read error')):
            store = Store(self.root)
            store.toggle_favorite('/g/y.iso')
            store.style = 'other'
        self.assertEqual(self.files(self.root), sorted(saved))              # none kept aside
        for name, data in saved.items():
            self.assertEqual((self.root / name).read_bytes(), data, name)
        with mock.patch('modules.games.store.RETRY_S', 0):                  # it answers again
            self.assertTrue(store.is_favorite('/g/x.iso'))
            store.toggle_favorite('/g/z.iso')
            store.style = 'other'
        again = Store(self.root)
        self.assertTrue(again.is_favorite('/g/x.iso') and again.is_favorite('/g/z.iso'))
        self.assertEqual((again.style, again.emulator('dolphin')['paths'][0]['path']), ('other', '/g'))

    def test_game_with_a_name_in_another_encoding(self):
        store = Store(self.root)
        self.assertTrue(store.toggle_favorite(ODD))
        store.add_path('dolphin', os.path.dirname(ODD))
        again = Store(self.root)
        self.assertTrue(again.is_favorite(ODD))

    def test_reaches_the_disk_before_the_old_one_goes(self):
        done = []
        fsync, replace = os.fsync, os.replace
        with mock.patch('os.fsync', side_effect=lambda f: (done.append('fsync'), fsync(f))), \
                mock.patch('os.replace', side_effect=lambda *a: (done.append('replace'), replace(*a))):
            Store(self.root).toggle_favorite('/g/x.iso')
        self.assertEqual(done, ['fsync', 'replace'])


class BiosTest(Base):
    def setUp(self):
        super().setUp()
        self.store = Store(self.root / 'cfg')
        self.chosen = self.root / 'chosen'
        self.chosen.mkdir()

    def test_folder_of_the_user_does_not_replace_an_imported_one(self):
        emu = EMULATORS['pcsx2']
        mine, other = fake_bios('ps2'), fake_bios('ps2')[:-1] + b'x' + bytes(4096)
        bios.keep(self.store, emu, 'bios.bin', mine)
        (self.chosen / 'bios.bin').write_bytes(other)
        self.store.set_setting(emu.id, 'bios', str(self.chosen))
        for _ in range(2):
            launch.sync_bios(emu, self.store)
        kept = bios.own_dir(self.store, emu)
        self.assertEqual({(kept / n).read_bytes() for n in self.files(kept)}, {mine, other})
        self.assertEqual(len(self.files(kept)), 2)

    def test_another_one_of_the_same_size_is_used_too(self):
        emu = EMULATORS['duckstation']
        other = fake_bios('ps1')[:-1] + b'x'
        bios.keep(self.store, emu, 'bios.bin', fake_bios('ps1'))
        (self.chosen / 'bios.bin').write_bytes(other)
        self.store.set_setting(emu.id, 'bios', str(self.chosen))
        launch.sync_bios(emu, self.store)
        kept = bios.own_dir(self.store, emu)
        self.assertIn(other, [(kept / n).read_bytes() for n in self.files(kept)])

    def test_clock_file_of_the_console_is_left_alone(self):
        emu = EMULATORS['pcsx2']
        (self.chosen / 'bios.bin').write_bytes(fake_bios('ps2'))
        (self.chosen / 'bios.nvm').write_bytes(b'a' * 1024)
        self.store.set_setting(emu.id, 'bios', str(self.chosen))
        launch.sync_bios(emu, self.store)
        kept = bios.own_dir(self.store, emu)
        had = self.files(kept)
        if 'bios.nvm' in had:
            (kept / 'bios.nvm').write_bytes(b'b' * 1025)        # what the emulator saved in it
        launch.sync_bios(emu, self.store)
        self.assertEqual(self.files(kept), had)
        if 'bios.nvm' in had:
            self.assertEqual((kept / 'bios.nvm').read_bytes(), b'b' * 1025)

    def test_full_disk_leaves_no_half_bios(self):
        emu = EMULATORS['pcsx2']
        kept = bios.own_dir(self.store, emu)
        self.full_disk(3 << 20)
        with self.assertRaises(OSError):
            bios.keep(self.store, emu, 'bios.bin', fake_bios('ps2'))
        self.assertEqual(self.files(kept), [])

    @unittest.skipUnless(os.getuid(), 'root reads everything')
    def test_file_that_cannot_be_read_does_not_stop_a_game_that_has_its_bios(self):
        emu = EMULATORS['pcsx2']
        bios.keep(self.store, emu, 'bios.bin', fake_bios('ps2'))
        (self.chosen / 'more.bin').write_bytes(fake_bios('ps2'))
        (self.chosen / 'more.bin').chmod(0)
        self.store.set_setting(emu.id, 'bios', str(self.chosen))
        self.assertEqual(launch.sync_bios(emu, self.store), 'bios.bin')

    def test_bios_cut_short_by_an_earlier_version_is_mended(self):
        emu = EMULATORS['pcsx2']
        kept = bios.own_dir(self.store, emu)
        kept.mkdir(parents=True)
        (kept / 'bios.bin').write_bytes(fake_bios('ps2')[:3 << 20])
        bios.keep(self.store, emu, 'bios.bin', fake_bios('ps2'))
        self.assertEqual(self.files(kept), ['bios.bin'])
        self.assertEqual((kept / 'bios.bin').read_bytes(), fake_bios('ps2'))

    def test_damaged_entry_does_not_lose_the_rest(self):
        z = self.root / 'pack.zip'
        with zipfile.ZipFile(z, 'w', zipfile.ZIP_DEFLATED) as zf:
            zf.writestr('a.bin', os.urandom(1024) * 512)
            zf.writestr('b.bin', fake_bios('ps1'))
        data = bytearray(z.read_bytes())
        data[40:60] = b'\xff' * 20                              # inside the first one
        z.write_bytes(bytes(data))
        self.assertEqual(bios.import_bios(self.store, EMULATORS['duckstation'], z), ['b.bin'])


class CoverTest(Base):
    GAME = {'emu': 'rmg', 'raw': 'Game', 'path': '/roms/Game.z64'}

    def answers(self, *codes, content=b''):
        def get(url, **kw):
            r = requests.Response()
            r.status_code = codes[min(len(asked), len(codes) - 1)]
            r._content = content
            asked.append(url)
            return r
        asked = []
        patch = mock.patch('modules.games.covers.requests.get', side_effect=get)
        patch.start()
        self.addCleanup(patch.stop)
        return asked

    def covers(self):
        covers = Covers(self.root)
        covers._index['Nintendo - Nintendo 64'] = []
        covers._index['Nintendo - GameCube'] = []
        return covers

    def test_full_disk_keeps_the_cover_the_user_had(self):
        covers = self.covers()
        file = covers.choose(self.GAME, PNG + b'the first one')
        self.full_disk()
        with self.assertRaises(OSError):
            covers.choose(self.GAME, PNG + b'the second one')
        self.assertEqual(covers.local(self.GAME), file)
        self.assertEqual(Path(file).read_bytes(), PNG + b'the first one')

    def test_new_choice_of_another_kind_wins(self):
        covers = self.covers()
        covers.choose(self.GAME, PNG + b'one')
        file = covers.choose(self.GAME, b'\xff\xd8\xff two')
        self.assertEqual(covers.local(self.GAME), file)
        self.assertEqual(Path(file).read_bytes(), b'\xff\xd8\xff two')

    def test_long_name(self):
        game = dict(self.GAME, raw='\u6f22' * 90)
        file = self.covers().choose(game, PNG)
        self.assertEqual(Path(file).read_bytes(), PNG)

    def test_server_in_trouble_is_asked_again(self):
        for code in (429, 503):
            with self.subTest(code):
                covers = self.covers()
                asked = self.answers(code)
                self.assertIsNone(covers.fetch(self.GAME))
                before = len(asked)
                covers.fetch(self.GAME)
                self.assertGreater(len(asked), before)

    def test_a_page_instead_of_a_picture_is_asked_again(self):
        covers = self.covers()
        asked = self.answers(200, content=b'<html>Log in to this network</html>')
        covers.fetch(self.GAME)
        before = len(asked)
        covers.fetch(self.GAME)
        self.assertGreater(len(asked), before)

    def test_missing_one_is_remembered(self):
        covers = self.covers()
        asked = self.answers(404)
        covers.fetch(self.GAME)
        before = len(asked)
        covers.fetch(self.GAME)
        self.assertEqual(len(asked), before)

    def test_one_server_in_trouble_leaves_the_other(self):
        game = {'emu': 'dolphin', 'raw': 'Game', 'id': 'GM8E01', 'path': '/roms/Game.iso'}
        self.answers(503, 503, 200, content=PNG)
        self.assertIsNotNone(self.covers().fetch(game))

    def test_clock_that_was_ahead(self):
        covers = self.covers()
        with mock.patch('time.time', return_value=time.time() + 100 * RETRY_S):
            covers._missed('key', remember=True)
        self.assertFalse(covers._missed('key'))


class LibraryTest(Base):
    def scan(self, emu):
        return [Path(g['path']).name for g in library.scan(EMULATORS[emu], [(self.root, True)])]

    def test_list_of_discs_full_of_zeros(self):
        sony_image(self.root / 'good.iso', 'BOOT = cdrom:\\SCES_012.34;1\n')
        (self.root / 'bad.m3u').write_bytes(bytes(64))
        self.assertIn('good.iso', self.scan('duckstation'))

    def test_sheet_with_zeros(self):
        sony_image(self.root / 'good.iso', 'BOOT = cdrom:\\SCES_012.34;1\n')
        (self.root / 'bad.cue').write_bytes(b'FILE "a\0b.bin" BINARY\n')
        self.assertIn('good.iso', self.scan('duckstation'))

    def test_discs_of_a_list_are_not_shown_twice(self):
        for n in (1, 2):
            sony_image(self.root / f'Pok\u00e9 (Disc {n}).iso', 'BOOT = cdrom:\\SCES_012.34;1\n')
        lines = 'Pok\u00e9 (Disc 1).iso\r\nPOK\u00c9 (Disc 2).ISO\r\n'
        for text in (('\ufeff' + lines).encode(), lines.encode('latin-1'),
                     lines.replace('Pok', '.\\Pok').encode()):
            (self.root / 'Pok.m3u').write_bytes(text)
            found = library.scan(EMULATORS['duckstation'], [(self.root, True)])
            self.assertEqual([(Path(g['path']).name, g['id']) for g in found], [('Pok.m3u', 'SCES-01234')], text)

    def test_japanese_title(self):
        gc_image(self.root / 'x.iso', b'GM8J01', '\u30ab\u30fc\u30d3\u30a3'.encode('cp932'))
        self.assertEqual(identify.sniff(self.root / 'x.iso')['name'], '\u30ab\u30fc\u30d3\u30a3')

    def test_disc_with_an_impossible_code_can_be_asked_for_its_states(self):
        for code in (bytes(6), b'../../'):
            gc_image(self.root / 'x.iso', code)
            info = identify.sniff(self.root / 'x.iso')
            self.assertEqual((info['platform'], info['id']), ('gc', ''))
            self.assertEqual(states.saved(self.root, {'emu': 'dolphin', 'path': 'x.iso', 'id': info['id']}), {})

    def test_folder_added_during_a_scan_is_scanned(self):
        lib = library.Library(Store(self.root / 'cfg'))
        roms, go, first, second = [], threading.Event(), threading.Event(), threading.Event()

        def scan(emu, folders, known=None):
            seen = [dict(path=p) for p in roms]
            first.set()
            go.wait(5)
            return seen
        with mock.patch('modules.games.library.scan', scan), \
                mock.patch('modules.games.detect.installed', return_value=[EMULATORS['dolphin']]):
            lib.refresh()
            self.assertTrue(first.wait(5))
            roms.append('/new/game.iso')
            lib.refresh(second.set)
            go.set()
            self.assertTrue(second.wait(5))
        self.assertEqual([g['path'] for g in lib.snapshot()], ['/new/game.iso'])


class StatesTest(Base):
    def test_damaged_cartridge_zip(self):
        z = self.root / 'game.zip'
        with zipfile.ZipFile(z, 'w', zipfile.ZIP_DEFLATED) as zf:
            zf.writestr('game.z64', os.urandom(1024) * 64)
        data = bytearray(z.read_bytes())
        whole = bytes(data)
        data[40:60] = b'\xff' * 20
        z.write_bytes(bytes(data))
        self.assertEqual(n64_checksum(z), '')
        data = bytearray(whole)
        data[6] |= 1                                            # with a password
        data[data.rindex(b'PK\x01\x02') + 8] |= 1
        z.write_bytes(bytes(data))
        self.assertEqual(states.saved(self.root, {'emu': 'rmg', 'path': str(z)}), {})

    def test_state_replaced_while_it_is_looked_at(self):
        game = {'emu': 'rmg', 'path': 'x.z64'}
        file = self.root / 'state'
        file.write_bytes(b'whole')
        looks = iter([FileNotFoundError('being replaced'), True, True, True])

        def whole(_):
            look = next(looks)
            if look is not True:
                raise look
            return True
        emu = EMULATORS['rmg']
        with mock.patch.object(emu, 'state_file', return_value=file), mock.patch.object(emu, 'state_whole', whole), \
                mock.patch.object(states, 'KEY_GAP_S', 0.01):
            self.assertTrue(states._written(self.root, game, 1, None))

    def dreamcast(self, name, sheet='disc.gdi'):
        folder = self.root / 'dc' / name
        folder.mkdir(parents=True)
        (folder / 'track01.bin').write_bytes(b'SEGA SEGAKATANA' + bytes(100))
        (folder / sheet).write_text('1\n1 0 4 2352 track01.bin 0\n')
        return {'emu': 'flycast', 'path': str(folder / sheet), 'title': name, 'raw': name, 'id': '', 'platform': 'Dreamcast'}

    def folder_given(self, game, store):
        """Where the emulator is told to keep the states of a game."""
        with mock.patch('modules.games.detect.find', return_value=detect.Found('system', ['flycast'])), \
                mock.patch('modules.games.controllers.pads', return_value=[]), \
                mock.patch.dict(os.environ, {'XDG_CONFIG_HOME': str(self.root / 'xdg'), 'XDG_DATA_HOME': str(self.root / 'xdg')}):
            argv = launch.plan(game, store)
        return Path([a.split('=', 1)[1] for a in argv if 'SavestatePath=' in a][-1])

    def test_dreamcast_games_in_files_of_the_same_name(self):
        store = Store(self.root / 'cfg')
        one, two = self.dreamcast('Crazy Taxi'), self.dreamcast('Ikaruga')
        file = self.folder_given(one, store) / 'disc.state'
        file.write_bytes(b'taxi')
        self.assertEqual(states.latest(store.home, one)[1], file)
        self.assertIsNone(states.latest(store.home, two))
        other = self.folder_given(two, store) / 'disc.state'
        other.write_bytes(b'ikaruga')
        self.assertEqual(file.read_bytes(), b'taxi')

    def test_dreamcast_discs_of_one_game_in_folders_called_the_same(self):
        store = Store(self.root / 'cfg')
        given = {self.folder_given(self.dreamcast(n), store) for n in ('A/Disc 1', 'B/Disc 1', 'B/Disc 2')}
        self.assertEqual(len(given), 3)

    def test_dreamcast_states_from_before_are_still_there(self):
        store = Store(self.root / 'cfg')
        game = self.dreamcast('Crazy Taxi')
        old = paths.saves_dir(store.home, EMULATORS['flycast']) / 'states' / 'disc_2.state'
        old.parent.mkdir(parents=True)
        old.write_bytes(b'from before')
        os.utime(old, (1000, 1000))
        self.assertEqual(states.latest(store.home, game)[0], 3)
        folder = self.folder_given(game, store)
        self.assertEqual((folder / 'disc_2.state').read_bytes(), b'from before')
        self.assertEqual(states.latest(store.home, game), (3, folder / 'disc_2.state', 1000))
        self.assertTrue(old.exists())
        (folder / 'disc_2.state').write_bytes(b'a newer one')
        self.folder_given(game, store)
        self.assertEqual((folder / 'disc_2.state').read_bytes(), b'a newer one')

    def test_dreamcast_games_in_folders_called_the_same(self):
        store = Store(self.root / 'cfg')
        one, two = self.dreamcast('A/GDI'), self.dreamcast('B/GDI')
        shared = paths.saves_dir(store.home, EMULATORS['flycast']) / 'states'
        named = shared / 'GDI'                                      # once told apart by that name alone
        named.mkdir(parents=True)
        for file, data in ((shared / 'disc.state', b'oldest'), (named / 'disc.state', b'old'),
                           (shared / 'disc_1.state', b'only here')):
            file.write_bytes(data)
        self.assertIn(states.latest(store.home, one)[1].parent, (named, shared))        # seen before the copy
        a, b = self.folder_given(one, store), self.folder_given(two, store)
        self.assertNotEqual(a, b)
        for folder in (a, b):
            self.assertEqual((folder / 'disc.state').read_bytes(), b'old')
            self.assertEqual((folder / 'disc_1.state').read_bytes(), b'only here')
        (a / 'disc.state').write_bytes(b'new of A')
        self.folder_given(one, store)
        self.assertEqual((a / 'disc.state').read_bytes(), b'new of A')
        self.assertEqual((b / 'disc.state').read_bytes(), b'old')
        self.assertEqual((named / 'disc.state').read_bytes(), b'old')
        self.assertEqual((shared / 'disc.state').read_bytes(), b'oldest')

    def test_dreamcast_game_with_its_own_name_stays_where_it_was(self):
        store = Store(self.root / 'cfg')
        game = self.dreamcast('x', 'Crazy Taxi.gdi')
        self.assertEqual(self.folder_given(game, store), paths.saves_dir(store.home, EMULATORS['flycast']) / 'states')


class FoldersTest(Base):
    def test_one_that_cannot_be_made_leaves_the_rest(self):
        (self.root / 'roms').mkdir()
        (self.root / 'gone').write_text('')                     # where a disk was
        (self.root / 'roms' / 'gamecube').symlink_to(self.root / 'gone' / 'gc')
        paths.prepare(self.root, EMULATORS.values())
        self.assertTrue((self.root / 'roms' / 'ps2').is_dir())
        self.assertTrue((self.root / 'saves' / 'dolphin').is_dir())


if __name__ == '__main__':
    unittest.main()
