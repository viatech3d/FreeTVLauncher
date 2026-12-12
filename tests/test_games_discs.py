"""Games whose disc is in several files."""
import os
import tempfile
import unittest
from pathlib import Path

from modules.games import check, discs, identify, library
from modules.games.emulators import EMULATORS
from tests.test_games_core import sony_image

DATA = discs.SYNC + b'\x00\x02\x00\x02'
PS1 = 'BOOT = cdrom:\\SCES_012.34;1\n'


class DiscsTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name) / 'ps1'
        self.root.mkdir()
        self.made = Path(tmp.name) / 'made'

    def data(self, name):
        (self.root / name).write_bytes(DATA.ljust(discs.SECTOR * 20, b'\0'))
        return self.root / name

    def song(self, name, silence=discs.GAP):
        (self.root / name).write_bytes(bytes(silence * discs.SECTOR) + b'\x01' * discs.SECTOR)
        return self.root / name

    def text(self, name, text, encoding='utf-8'):
        (self.root / name).write_bytes(text.encode(encoding))
        return self.root / name

    def scan(self, emu='duckstation'):
        return library.scan(EMULATORS[emu], [(self.root, True)])

    def names(self, emu='duckstation'):
        return [Path(g['path']).name for g in self.scan(emu)]

    def playable(self, path, emu='duckstation'):
        return discs.playable(path, EMULATORS[emu], self.made)

    def test_names_of_tracks(self):
        for name, want in (('Tekken 3 (Europe) (Track 1).bin', ('Tekken 3 (Europe)', 1)),
                           ('T (Disc 2) (Track 03).bin', ('T (Disc 2)', 3)), ('T [Track 2].bin', ('T', 2)),
                           ('T (Track 1) (EU).bin.ecm', ('T (EU)', 1)), ('T (Track 02 of 12).bin', ('T', 2)),
                           ('T - Track 12.bin', ('T', 12)), ('t_track02.img', ('t', 2)), ('track01.bin', ('', 1)),
                           ('Soundtrack 2.bin', ('Soundtrack 2', None)), ('Track & Field.bin', ('Track & Field', None)),
                           ('Race Track 2.z64', ('Race Track 2', None))):
            self.assertEqual(discs.track(name), want)

    def test_tracks_without_a_sheet_are_one_game_with_its_music(self):
        one = self.data('T3 (Europe) (Track 1).bin')
        self.song('T3 (Europe) (Track 2).bin')
        self.song('T3 (Europe) (Track 3).bin', 0)
        game, = self.scan()
        self.assertEqual((game['path'], game['title'], game['raw']), (str(one), 'T3', 'T3 (Europe)'))
        self.assertIsNone(check.problem(one, 'duckstation'))
        sheet, folders = self.playable(one)
        self.assertEqual(sheet.name, 'T3 (Europe).cue')
        self.assertEqual(sheet.read_text(), (
            'FILE "track01.bin" BINARY\n  TRACK 01 MODE2/2352\n    INDEX 01 00:00:00\n'
            'FILE "track02.bin" BINARY\n  TRACK 02 AUDIO\n    INDEX 00 00:00:00\n    INDEX 01 00:02:00\n'
            'FILE "track03.bin" BINARY\n  TRACK 03 AUDIO\n    INDEX 01 00:00:00\n'))
        self.assertEqual(os.path.realpath(sheet.parent / 'track01.bin'), os.path.realpath(one))
        self.assertIn(str(self.root), folders)
        self.assertEqual(len(list(self.root.iterdir())), 3)         # nothing left beside the game
        self.assertEqual(self.playable(one)[0], sheet)

    def test_many_tracks_and_two_discs(self):
        for disc in (1, 2):
            self.data(f'T (Disc {disc}) (Track 01).bin')
            for n in range(2, 13):
                self.song(f'T (Disc {disc}) (Track {n:02d}).bin', 0)
        self.assertEqual([g['title'] for g in self.scan()], ['T (Disc 1)', 'T (Disc 2)'])
        sheet, _ = self.playable(self.root / 'T (Disc 2) (Track 01).bin')
        self.assertEqual(sheet.read_text().count('AUDIO'), 11)

    def test_a_gap_in_the_tracks(self):
        one = self.data('T (Track 1).bin')
        self.song('T (Track 2).bin')
        self.song('T (Track 4).bin')
        self.assertEqual(self.names(), [one.name])
        self.assertNotIn('TRACK 04', self.playable(one)[0].read_text())
        one.unlink()
        self.assertEqual(self.names(), ['T (Track 2).bin'])
        self.assertEqual(check.problem(self.root / 'T (Track 2).bin', 'duckstation'),
                         ('Missing file: {0}', 'T (Track 1)'))

    def test_games_called_like_tracks_are_kept(self):
        for n in (1, 2):
            sony_image(self.root / f'Race Track {n}.bin', PS1)
        self.assertEqual(len(self.scan()), 2)
        self.assertIsNone(check.problem(self.root / 'Race Track 2.bin', 'duckstation'))

    def test_a_folder_names_tracks_without_a_name(self):
        self.data('track01.bin')
        self.song('track02.bin')
        self.assertEqual([g['raw'] for g in self.scan()], ['ps1'])
        self.assertEqual(self.playable(self.root / 'track01.bin')[0].name, 'ps1.cue')

    def test_a_right_sheet_is_used_as_it_is(self):
        self.data('T.bin')
        cue = self.text('T.cue', 'FILE "T.bin" BINARY\r\n  TRACK 01 MODE2/2352\r\n    INDEX 01 00:00:00\r\n')
        self.assertEqual(self.names(), ['T.cue'])
        self.assertEqual(self.playable(cue), (cue, {str(self.root)}))
        self.assertFalse(self.made.exists())

    def test_a_sheet_of_files_renamed_later_is_mended(self):
        self.data('Tekken (Track 1).bin')
        self.song('Tekken (Track 2).bin')
        cue = self.text('Tekken.cue', 'FILE "C:\\rips\\tk (Track 1).bin" BINARY\n  TRACK 01 MODE2/2352\n    INDEX 01 00:00:00\n'
                                      'FILE "tk (Track 2).bin" BINARY\n  TRACK 02 AUDIO\n    INDEX 01 00:02:00\n')
        self.assertEqual(self.names(), ['Tekken.cue'])
        self.assertIsNone(check.problem(cue, 'duckstation'))
        sheet, _ = self.playable(cue)
        self.assertEqual(discs.names(sheet), ['track01.bin', 'track02.bin'])
        self.assertIn('    INDEX 01 00:02:00', sheet.read_text())

    def test_other_case_old_letters_and_no_quotes(self):
        self.data('CAÑA.BIN')
        cue = self.text('x.cue', 'FILE caña.bin BINARY\n  TRACK 01 MODE2/2352\n    INDEX 01 00:00:00\n', 'latin-1')
        (self.root / 'CAÑA.BIN').rename(self.root / 'caña.BIN')
        self.assertEqual(self.names(), ['x.cue'])
        sheet, _ = self.playable(cue)
        self.assertTrue((sheet.parent / discs.names(sheet)[0]).is_file())

    def test_ccd_and_mds(self):
        for a, b in (('A.ccd', 'A.img'), ('B.mds', 'B.mdf')):
            self.text(a, 'x')
            self.data(b)
        self.assertEqual(self.names(), ['A.ccd', 'B.mds'])
        self.text('A.cue', 'FILE "A.img" BINARY\n')             # both sheets: one game
        self.assertEqual(self.names(), ['A.cue', 'B.mds'])

    def test_an_mdf_alone_gets_a_sheet(self):
        self.assertIn('MODE2/2352', self.playable(self.data('B.mdf'))[0].read_text())

    def test_a_packed_disc_hides_its_useless_sheet(self):
        self.text('S.cue', 'FILE "S.bin" BINARY\n')
        self.text('S.bin.ecm', 'ECM')
        self.assertEqual([(g['raw'], g['title']) for g in self.scan()], [('S', 'S')])

    def test_playstation_2_cds(self):
        sony_image(self.root / 'G (Track 1).bin', 'BOOT2 = cdrom0:\\SLUS_204.32;1\n')
        self.song('G (Track 2).bin')
        self.song('other.bin')
        self.text('G.cue', 'FILE "G (Track 1).bin" BINARY\nFILE "G (Track 2).bin" BINARY\n')
        self.assertEqual([(Path(g['path']).name, g['title']) for g in self.scan('pcsx2')], [('G (Track 1).bin', 'G')])
        self.assertEqual(self.names(), ['other.bin'])
        one = self.root / 'G (Track 1).bin'
        self.assertEqual(self.playable(one, 'pcsx2')[0], one)

    def test_dreamcast(self):
        self.data('D (Track 1).bin')
        self.song('D (Track 2).bin')
        (self.root / 'D (Track 3).bin').write_bytes(DATA + b'SEGA SEGAKATANA SEGA ENTERPRISES'.ljust(2336, b'\0'))
        cue = self.text('D.cue', ''.join(f'FILE "D (Track {n}).bin" BINARY\n' for n in (1, 2, 3)))
        self.assertEqual(identify.sniff(cue), {'platform': 'dc'})
        self.assertEqual(self.names('flycast'), ['D.cue'])
        self.assertEqual(self.names(), [])

    def test_a_cue_is_read_again_when_its_files_arrive(self):
        cue = self.text('T.cue', 'FILE "T.bin" BINARY\n')
        known = {g['path']: g for g in self.scan()}
        sony_image(self.root / 'T.bin', PS1)
        game, = library.scan(EMULATORS['duckstation'], [(self.root, True)], known)
        self.assertEqual((game['path'], game['id']), (str(cue), 'SCES-01234'))


if __name__ == '__main__':
    unittest.main()
