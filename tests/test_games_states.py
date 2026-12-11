import hashlib
import os
import struct
import tempfile
import unittest
import zipfile
from pathlib import Path

from modules.games import identify, paths, states
from modules.games.emulators import EMULATORS, _unzstd, n64_checksum

# a cartridge in its original order, and the two ways files shuffle it
Z64 = b'\x80\x37\x12\x40' + bytes(range(64)) * 4
V64 = bytes(b for i in range(0, len(Z64), 2) for b in Z64[i:i + 2][::-1])
N64 = bytes(b for i in range(0, len(Z64), 4) for b in Z64[i:i + 4][::-1])
CODE = hashlib.md5(Z64).hexdigest()[:8].upper()


class ChecksumTest(unittest.TestCase):
    def test_any_byte_order_and_zip(self):
        with tempfile.TemporaryDirectory() as tmp:
            for name, data in (('a.z64', Z64), ('b.v64', V64), ('c.n64', N64)):
                (Path(tmp) / name).write_bytes(data)
                self.assertEqual(n64_checksum(Path(tmp) / name), CODE, name)
            with zipfile.ZipFile(Path(tmp) / 'd.zip', 'w') as z:
                z.writestr('game.v64', V64)
            self.assertEqual(n64_checksum(Path(tmp) / 'd.zip'), CODE)

    def test_not_a_cartridge(self):
        with tempfile.TemporaryDirectory() as tmp:
            (Path(tmp) / 'x.z64').write_bytes(b'nothing')
            self.assertEqual(n64_checksum(Path(tmp) / 'x.z64'), '')
            self.assertEqual(n64_checksum(Path(tmp) / 'missing.z64'), '')


class StateFilesTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.home = Path(self.tmp.name)
        rom = self.home / 'Game.z64'
        rom.write_bytes(Z64)
        # emulator: (game, file of slot 1, file of slot 8)
        self.cases = {
            'dolphin': ({'id': 'GM8P01', 'path': 'x.iso'}, 'StateSaves/GM8P01.s01', 'StateSaves/GM8P01.s08'),
            'pcsx2': ({'id': 'SCES-53133', 'path': 'x.iso'}, 'states/SCES-53133 (FB0E6D72).01.p2s',
                      'states/SCES-53133 (FB0E6D72).08.p2s'),
            'duckstation': ({'id': 'SCES-01237', 'path': 'x.cue'}, 'states/SCES-01237_1.sav',
                            'states/SCES-01237_8.sav'),
            'flycast': ({'id': '', 'path': 'My Game (Europe).chd'}, 'states/My Game (Europe).state',
                        'states/My Game (Europe)_7.state'),
            'rmg': ({'id': '', 'path': str(rom)}, f'saves/GAME (E) [!]-{CODE}.st1', f'saves/GAME (E) [!]-{CODE}.st8'),
        }

    def put(self, emu_id, name, when):
        file = paths.saves_dir(self.home, EMULATORS[emu_id]) / name
        file.parent.mkdir(parents=True, exist_ok=True)
        file.write_bytes(b'state')
        os.utime(file, (when, when))
        return file

    def test_every_system_is_covered(self):
        self.assertEqual(set(self.cases), set(EMULATORS))

    def test_finds_the_latest(self):
        for emu_id, (game, first, last) in self.cases.items():
            game = dict(game, emu=emu_id)
            self.assertIsNone(states.latest(self.home, game), emu_id)
            a = self.put(emu_id, last, 1000)
            b = self.put(emu_id, first, 2000)
            self.assertEqual({n: f for n, (f, _) in states.saved(self.home, game).items()}, {1: b, 8: a}, emu_id)
            self.assertEqual(states.latest(self.home, game), (1, b, 2000), emu_id)

    def test_disc_without_code_has_none(self):
        for emu_id in ('dolphin', 'pcsx2', 'duckstation'):
            self.assertEqual(states.saved(self.home, {'emu': emu_id, 'id': '', 'path': 'x.iso'}), {})


class ResumeArgsTest(unittest.TestCase):
    def command(self, emu_id, state):
        emu = EMULATORS[emu_id]
        return emu.command(emu.args('/roms/game', emu.values({})), emu.resume_args(state))

    def test_starts_on_the_state(self):
        state = (3, Path('/saves/file'))
        self.assertIn('--save_state=/saves/file', self.command('dolphin', state))
        for emu_id in ('pcsx2', 'duckstation'):
            self.assertEqual(self.command(emu_id, state)[-4:], ['-statefile', '/saves/file', '--', '/roms/game'])
        fly = self.command('flycast', state)
        self.assertEqual(fly[-3:], ['-config', 'config:Dreamcast.AutoLoadState=yes', '/roms/game'])
        self.assertEqual(self.command('rmg', state)[-2:], ['--load-state-slot', '3'])

    def test_start_over_loads_nothing(self):
        for emu_id in EMULATORS:
            text = ' '.join(self.command(emu_id, None))
            for word in ('save_state', '-statefile', 'AutoLoadState=yes', 'load-state-slot'):
                self.assertNotIn(word, text, emu_id)


PNG = b'\x89PNG picture'


class PictureTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.home = Path(self.tmp.name)
        self.file = self.home / 'state'

    def picture(self, emu_id):
        return states.picture(self.home, {'emu': emu_id, 'id': 'CODE', 'path': 'x.iso'}, 1, self.file)

    def test_inside_a_pcsx2_state(self):
        with zipfile.ZipFile(self.file, 'w') as z:
            z.writestr('Screenshot.png', PNG)
        self.assertEqual(self.picture('pcsx2'), PNG)

    def test_inside_a_flycast_state(self):
        self.file.write_bytes(b'FLYSAVE1' + struct.pack('<QII', 0, 800, len(PNG)) + PNG + b'rest')
        self.assertEqual(self.picture('flycast'), PNG)

    def test_inside_a_duckstation_state(self):
        # "zstd -c" of 2 x 1 RGBA pixels
        packed = bytes.fromhex('28b52ffd2008410000') + bytes(range(8))
        if _unzstd(packed, 8) is None:
            self.skipTest('no zstd here')
        head = b'DUCC' + bytes(176) + struct.pack('<5I', 2, 2, 1, len(packed), 200)
        self.file.write_bytes(head + packed)
        self.assertEqual(self.picture('duckstation'), (2, 1, bytes(range(8))))

    def test_damaged_state_has_none(self):
        self.file.write_bytes(b'not a state')
        for emu_id in EMULATORS:
            self.assertIsNone(self.picture(emu_id), emu_id)

    def test_screenshot_kept_beside_the_state(self):
        for emu_id in ('dolphin', 'rmg'):
            emu = EMULATORS[emu_id]
            game = {'emu': emu_id, 'id': 'CODE', 'path': 'game.iso'}
            self.file.write_bytes(b'state')
            folder = emu.shots_dir(self.home) / 'CODE'
            folder.mkdir(parents=True)

            def press(key):
                self.assertEqual(key, emu.shot_key)
                (folder / 'shot.png').write_bytes(PNG)

            self.assertTrue(states.take_picture(self.home, game, 1, press, wait=3), emu_id)
            self.assertFalse((folder / 'shot.png').exists())
            self.assertEqual(states.picture(self.home, game, 1, self.file), PNG)
            # saved again without a new screenshot: the old one is not shown as this one
            os.utime(self.file, (1000, 1000))
            self.assertIsNone(states.picture(self.home, game, 1, self.file))
            self.assertFalse(states.take_picture(self.home, game, 1, lambda key: None, wait=0.3))
            self.assertFalse(states.picture_file(self.home, game, 1).exists())

    def test_every_system_has_a_way(self):
        for emu_id, emu in EMULATORS.items():
            inside = type(emu).state_picture is not type(emu).__mro__[-2].state_picture
            self.assertTrue(inside or (emu.shot_key and emu.shots_dir(self.home)), emu_id)


class BootLineTest(unittest.TestCase):
    def test_program_in_a_folder(self):
        for text, code in (('BOOT = cdrom:\\TEKKEN3\\SCES_012.37;1', 'SCES-01237'),
                           ('BOOT2 = cdrom0:\\SCES_531.33;1', 'SCES-53133'),
                           ('BOOT=cdrom:SLUS_005.94;1', 'SLUS-00594'),
                           ('BOOT = cdrom:\\EXE\\A\\SLPS_000.01;1', 'SLPS-00001')):
            self.assertEqual(identify._system_cnf(text).get('id'), code, text)


if __name__ == '__main__':
    unittest.main()
