import zipfile
import io
import os
import tempfile
import unittest
from unittest import mock
from pathlib import Path

from modules.games import discover, match
from tests.test_games_core import fake_bios, gc_image


class MatchTest(unittest.TestCase):
    def test_emulator_tiles_and_game_entries(self):
        tile = {'path': '/usr/bin/flatpak run --branch=stable --command=pcsx2-qt net.pcsx2.PCSX2'}
        self.assertEqual(match.emulator_of(tile).id, 'pcsx2')
        self.assertEqual(match.emulator_of({'path': '/usr/bin/dolphin-emu'}).id, 'dolphin')
        self.assertEqual(match.emulator_of({'path': 'x', 'game': {'emu': 'flycast'}}).id, 'flycast')
        self.assertIsNone(match.emulator_of({'path': '/usr/bin/firefox'}))


class DiscoverTest(unittest.TestCase):
    def test_finds_folders_by_disc_and_by_name(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / 'Games/cube').mkdir(parents=True)
            (root / 'Games/dreamcast').mkdir()
            gc_image(root / 'Games/cube/a.iso')
            (root / 'Games/dreamcast/x.chd').write_bytes(b'x')
            (root / 'Games/dreamcast/readme.img').write_bytes(b'x')
            found = {(e, p.name) for e, p in discover.find_games([root], defaults=False)}
            self.assertIn(('dolphin', 'cube'), found)
            self.assertIn(('flycast', 'dreamcast'), found)
            self.assertFalse([f for f in found if f[0] == 'duckstation'])


if __name__ == '__main__':
    unittest.main()


class ControllerAndStatesTest(unittest.TestCase):
    def test_state_keys_and_hotkeys(self):
        from modules.games.emulators import EMULATORS
        d = EMULATORS['dolphin']
        self.assertEqual(d.state_keys('load', 3), (61,))
        self.assertEqual(d.state_keys('save', 3), (87,))
        hot = EMULATORS['pcsx2'].hotkeys()
        self.assertEqual(hot[('Hotkeys', 'LoadStateFromSlot3')], 'Keyboard/F3')
        self.assertEqual(hot[('Hotkeys', 'SaveStateToSlot3')], 'Keyboard/F11')
        self.assertEqual(hot[('Hotkeys', 'SaveStateToSlot')], '')
        self.assertIn(('Hotkeys', 'SaveGameState8'), EMULATORS['duckstation'].hotkeys())

    def test_controller_bindings(self):
        from modules.games.emulators import EMULATORS
        opts = {'pad_auto': True, 'pad_rumble': True, 'pad_swap': False}
        files = EMULATORS['pcsx2'].controller_files(['Pad A', 'Pad B'], opts)
        ini = files['inis/PCSX2.ini']
        self.assertEqual(ini[('Pad1', 'Cross')], 'SDL-0/A')
        self.assertEqual(ini[('Pad2', 'Cross')], 'SDL-1/A')
        self.assertIs(ini[('InputSources', 'SDL')], True)
        opts['pad_swap'] = True
        self.assertEqual(EMULATORS['duckstation'].controller_files(['P'], opts)['settings.ini'][('Pad1', 'Cross')], 'SDL-0/B')
        gc = EMULATORS['dolphin'].controller_files(['Twin USB PS2 Adapter'], opts)['GCPadNew.ini']
        self.assertEqual(gc[('GCPad1', 'Device')], 'SDL/0/Twin USB PS2 Adapter')
        self.assertEqual(gc[('GCPad1', 'Buttons/A')], '`Button B`')
        self.assertEqual(EMULATORS['dolphin'].controller_args(['P'], opts)[1::2],
                         [f'Dolphin.Core.SIDevice{i}={6 if i == 0 else 0}' for i in range(4)])
        self.assertEqual(EMULATORS['flycast'].controller_files(['P'], opts), {})

    def test_language_defaults_to_the_system(self):
        from modules.games.emulators import EMULATORS
        d = EMULATORS['dolphin']
        args = ' '.join(d.args('/g.iso', d.values({'language': 'fr'})))
        self.assertIn('Dolphin.Core.SelectedLanguage=2', args)
        self.assertIn('SYSCONF.IPL.LNG=3', args)


class BiosFetchTest(unittest.TestCase):
    def setUp(self):
        from modules.games import bios, biosfetch
        from modules.games.emulators import EMULATORS
        from modules.games.store import Store
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.bios, self.biosfetch = bios, biosfetch
        self.store, self.emu = Store(tmp.name), EMULATORS['duckstation']

    def fetch(self, url, data):
        reply = mock.MagicMock(url=url)
        reply.__enter__.return_value = reply
        reply.iter_content.return_value = [data]
        with mock.patch.object(self.biosfetch.requests, 'get', return_value=reply):
            return self.biosfetch.fetch(self.store, self.emu, url)

    def test_a_file_from_the_address_given(self):
        self.assertEqual(self.fetch('https://example.com/x/scph5501.bin', fake_bios('ps1')), ['scph5501.bin'])
        self.assertTrue(self.bios.has_bios(self.store, self.emu))

    def test_a_zip(self):
        data = io.BytesIO()
        with zipfile.ZipFile(data, 'w') as z:
            z.writestr('inside/scph5502.bin', fake_bios('ps1'))
        self.assertEqual(self.fetch('https://example.com/bios.zip', data.getvalue()), ['scph5502.bin'])

    def test_anything_else_is_not_kept(self):
        self.assertEqual(self.fetch('https://example.com/page.html', b'<html>'), [])
        self.assertFalse(self.bios.has_bios(self.store, self.emu))

    def test_only_web_addresses(self):
        for url in ('', 'https://', 'file:///etc/passwd', 'ftp://example.com/a.bin', 'scph5501.bin'):
            self.assertFalse(self.biosfetch.valid(url), url)
        self.assertTrue(self.biosfetch.valid(' http://192.168.0.2/bios.zip '))

    def test_github_pages(self):
        read = self.biosfetch.github
        self.assertEqual(read('https://github.com/someone/files'), ('someone', 'files', 'HEAD', '', False))
        self.assertEqual(read('https://github.com/someone/files/tree/main/a/Play%20Station'),
                         ('someone', 'files', 'main', 'a/Play Station', False))
        self.assertEqual(read('https://github.com/someone/files/blob/main/a.bin'),
                         ('someone', 'files', 'main', 'a.bin', True))
        self.assertIsNone(read('https://github.com/someone/files/archive/refs/heads/main.zip'))
        self.assertIsNone(read('https://example.com/someone/files'))

    def test_a_github_folder_is_searched(self):
        size = 512 << 10
        tree = {'tree': [{'type': 'blob', 'path': 'PlayStation/one.bin', 'size': size},
                         {'type': 'blob', 'path': 'PlayStation 2/other.bin', 'size': size},
                         {'type': 'blob', 'path': 'Saturn/same-size.bin', 'size': size},
                         {'type': 'blob', 'path': 'PlayStation/readme.md', 'size': 20},
                         {'type': 'tree', 'path': 'PlayStation'}]}
        asked = []

        def get(url, **options):
            asked.append(url)
            reply = mock.MagicMock(url=url)
            reply.__enter__.return_value = reply
            reply.json.return_value = tree
            reply.iter_content.return_value = [fake_bios('ps1')]
            return reply
        with mock.patch.object(self.biosfetch.requests, 'get', side_effect=get):
            kept = self.biosfetch.fetch(self.store, self.emu, 'https://github.com/someone/files')
        self.assertEqual(kept, ['one.bin'])
        self.assertEqual(asked[1:], ['https://raw.githubusercontent.com/someone/files/HEAD/PlayStation/one.bin'])


class FlycastTest(unittest.TestCase):
    def test_flycast_keys_and_menu(self):
        from modules.games.emulators import EMULATORS
        f = EMULATORS['flycast']
        self.assertTrue(f.own_menu)
        self.assertFalse(EMULATORS['dolphin'].own_menu)
        self.assertEqual(f.state_script('save', 3, 1), [(65,), (65,), (63,)])
        self.assertEqual(f.state_script('load', 1, 3), [(66,), (66,), (64,)])
        self.assertIn('btn_quick_save', f.extra_files()['mappings/SDL_Keyboard.cfg'])
        self.assertNotIn('btn_menu', f.extra_files()['mappings/SDL_Keyboard.cfg'])
