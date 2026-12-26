import os
import struct
import tempfile
import threading
import unittest
from unittest import mock
import zipfile
from pathlib import Path

import requests

from modules.games.covers import Covers, rank
from modules.games import bios, check, controllers, detect, health, identify, inifile, library, launch
from modules.games.emulators import EMULATORS
from modules.games.store import Store


def gc_image(path, game_id=b'GM8E01', name=b'Some Game'):
    head = bytearray(0x440)
    head[0:6] = game_id
    head[0x1C:0x20] = struct.pack('>I', identify.GC_MAGIC)
    head[0x20:0x20 + len(name)] = name
    Path(path).write_bytes(bytes(head))


def sony_image(path, boot):
    """A tiny ISO 9660 image with a SYSTEM.CNF."""
    img = bytearray(2048 * 20)
    pvd = 16 * 2048
    img[pvd + 1:pvd + 6] = b'CD001'
    img[pvd + 156 + 2:pvd + 156 + 6] = struct.pack('<I', 18)
    img[pvd + 156 + 10:pvd + 156 + 14] = struct.pack('<I', 2048)
    cnf = boot.encode()
    rec = bytearray(34 + 12)
    rec[0] = len(rec)
    rec[2:6] = struct.pack('<I', 19)
    rec[10:14] = struct.pack('<I', len(cnf))
    rec[32] = 12
    rec[33:45] = b'SYSTEM.CNF;1'
    img[18 * 2048:18 * 2048 + len(rec)] = rec
    img[19 * 2048:19 * 2048 + len(cnf)] = cnf
    Path(path).write_bytes(bytes(img))


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()


class IdentifyTest(Base):
    def test_gamecube_header(self):
        gc_image(self.root / 'game.iso', b'GM8E01', b'Metroid Prime')
        info = identify.sniff(self.root / 'game.iso')
        self.assertEqual((info['platform'], info['id'], info['name']), ('gc', 'GM8E01', 'Metroid Prime'))

    def test_ps2_and_ps1_serials(self):
        sony_image(self.root / 'a.iso', 'BOOT2 = cdrom0:\\SLUS_204.32;1\nVER = 1.00\n')
        sony_image(self.root / 'b.iso', 'BOOT = cdrom:\\SCES_012.34;1\n')
        self.assertEqual(identify.sniff(self.root / 'a.iso'), {'platform': 'ps2', 'id': 'SLUS-20432'})
        self.assertEqual(identify.sniff(self.root / 'b.iso'), {'platform': 'ps1', 'id': 'SCES-01234'})

    def test_titles(self):
        self.assertEqual(identify.title_of('God of War (Europe, Australia) (En,Fr)'), 'God of War')
        self.assertEqual(identify.title_of('metroid_prime'), 'Metroid Prime')
        self.assertEqual(identify.title_of('Final Fantasy VII (USA) (Disc 2)'), 'Final Fantasy VII (Disc 2)')
        self.assertEqual(identify.region_of('Tekken (Europe)'), 'EN')


class ScanTest(Base):
    def test_recursive_or_not(self):
        (self.root / 'a/b').mkdir(parents=True)
        gc_image(self.root / 'one.iso')
        gc_image(self.root / 'a/b/two.iso', b'GM8P01', b'Two')
        emu = EMULATORS['dolphin']
        self.assertEqual(len(library.scan(emu, [(self.root, True)])), 2)
        self.assertEqual(len(library.scan(emu, [(self.root, False)])), 1)

    def test_later_discs_and_cue_tracks_are_not_games(self):
        d = self.root / 'mgs'
        d.mkdir()
        gc_image(d / 'game.iso', b'GGSE01', b'MGS')
        gc_image(d / 'disc2.iso', b'GGSE01', b'MGS')
        games = library.scan(EMULATORS['dolphin'], [(self.root, True)])
        self.assertEqual([g['title'] for g in games], ['MGS'])
        (self.root / 'ps1').mkdir()
        (self.root / 'ps1/T (Track 1).bin').write_bytes(b'x')
        (self.root / 'ps1/T (Track 2).bin').write_bytes(b'x')
        (self.root / 'ps1/T.cue').write_text('FILE "T (Track 1).bin" BINARY\nFILE "T (Track 2).bin" BINARY\n')
        games = library.scan(EMULATORS['duckstation'], [(self.root / 'ps1', True)])
        self.assertEqual([g['title'] for g in games], ['T'])

    def test_a_disc_of_another_platform_is_left_out(self):
        sony_image(self.root / 'ps2.iso', 'BOOT2 = cdrom0:\\SLUS_204.32;1\n')
        self.assertEqual(len(library.scan(EMULATORS['pcsx2'], [(self.root, True)])), 1)
        self.assertEqual(len(library.scan(EMULATORS['duckstation'], [(self.root, True)])), 0)

    def test_symlink_loop_and_hidden(self):
        (self.root / 'x').mkdir()
        os.symlink(self.root, self.root / 'x/loop')
        (self.root / '.hid').mkdir()
        gc_image(self.root / '.hid/h.iso')
        gc_image(self.root / 'x/g.iso')
        self.assertEqual(len(library.scan(EMULATORS['dolphin'], [(self.root, True)])), 1)


class IniTest(Base):
    def test_keeps_the_rest(self):
        f = self.root / 's.ini'
        f.write_text('[A]\nx = 1\ny = 2\n\n[B]\nz = 3\n')
        inifile.update(f, {('A', 'x'): 9, ('A', 'n'): True, ('C', 'k'): 'v'})
        self.assertEqual(inifile.read(f, 'A', 'x'), '9')
        self.assertEqual(inifile.read(f, 'A', 'y'), '2')
        self.assertEqual(inifile.read(f, 'A', 'n'), 'true')
        self.assertEqual(inifile.read(f, 'B', 'z'), '3')
        self.assertEqual(inifile.read(f, 'C', 'k'), 'v')
        self.assertTrue((self.root / 's.ini.ftvl-backup').exists())

    def test_creates_the_file(self):
        f = self.root / 'new/dir/s.ini'
        inifile.update(f, {('UI', 'a'): 'b'})
        self.assertEqual(inifile.read(f, 'UI', 'a'), 'b')


def fake_bios(console):
    """The size and marks of a real one, and nothing else."""
    if console == 'ps1':
        data = b'\0' * 0x108 + b'Sony Computer Entertainment Inc.'
        return data.ljust(512 << 10, b'\0')
    data = b'\0' * 0x108 + b'Sony Computer Entertainment Inc.' + b'RESET\0\0\0\0\0' + b'ROMVER'
    return data.ljust(4 << 20, b'\0')


class BiosTest(Base):
    def test_zip_import_keeps_only_bios_and_flat_names(self):
        store = Store(self.root / 'cfg')
        emu = EMULATORS['duckstation']
        z = self.root / 'b.zip'
        with zipfile.ZipFile(z, 'w') as zf:
            zf.writestr('x/../../scph1001.bin', fake_bios('ps1'))
            zf.writestr('not-one.bin', b'0' * 512 * 1024)
            zf.writestr('readme.txt', 'hi')
            zf.writestr('big.bin', b'0' * 1000)
        self.assertEqual(bios.import_bios(store, emu, z), ['scph1001.bin'])
        self.assertTrue((bios.own_dir(store, emu) / 'scph1001.bin').exists())
        self.assertFalse((self.root / 'scph1001.bin').exists())
        self.assertTrue(bios.has_bios(store, emu))

    def test_loose_file_and_wrong_file(self):
        store = Store(self.root / 'cfg')
        emu = EMULATORS['pcsx2']
        good, bad = self.root / 'scph39001.bin', self.root / 'a.bin'
        good.write_bytes(fake_bios('ps2'))
        bad.write_bytes(b'0' * (4 << 20))
        self.assertEqual(bios.import_bios(store, emu, good), ['scph39001.bin'])
        self.assertEqual(bios.import_bios(store, emu, bad), [])

    def test_found_by_its_contents_whatever_the_name(self):
        store = Store(self.root / 'cfg')
        inner = self.root / 'inner.zip'
        with zipfile.ZipFile(inner, 'w') as zf:
            zf.writestr('Europe BIOS v3.rom', fake_bios('ps1'))
        z = self.root / 'pack.zip'
        with zipfile.ZipFile(z, 'w') as zf:
            zf.write(inner, 'more/inner.zip')
            zf.writestr('a/whatever.dat', fake_bios('ps2'))
        self.assertEqual(bios.import_bios(store, EMULATORS['duckstation'], z), ['Europe BIOS v3.bin'])
        self.assertEqual(bios.import_bios(store, EMULATORS['pcsx2'], z), ['whatever.bin'])

    def test_two_with_the_same_name_are_both_kept(self):
        store = Store(self.root / 'cfg')
        z = self.root / 'two.zip'
        with zipfile.ZipFile(z, 'w') as zf:
            zf.writestr('usa/bios.bin', fake_bios('ps1'))
            zf.writestr('europe/bios.bin', fake_bios('ps1')[:-1] + b'x')
            zf.writestr('copy/bios.bin', fake_bios('ps1'))
        self.assertEqual(bios.import_bios(store, EMULATORS['duckstation'], z), ['bios.bin', 'bios-2.bin'])


class CommandTest(Base):
    def test_dolphin_and_flycast_arguments(self):
        d = EMULATORS['dolphin']
        a = d.args('/g/x.iso', d.values({}))
        self.assertIn('--exec=/g/x.iso', a)
        self.assertIn('Dolphin.Display.Fullscreen=True', a)
        self.assertIn('Graphics.Settings.InternalResolution=2', a)
        self.assertNotIn('Dolphin.Core.GFXBackend=', ' '.join(a))
        f = EMULATORS['flycast']
        a = f.args('/g/x.chd', f.values({'scale': 1440}))
        self.assertEqual(a[-1], '/g/x.chd')
        self.assertIn('config:rend.Resolution=1440', a)

    def test_sony_settings_go_to_the_ini(self):
        p = EMULATORS['pcsx2']
        v = p.ini_values(p.values({'scale': 3}), True, 'scph.bin')
        self.assertEqual(v[('EmuCore/GS', 'upscale_multiplier')], 3)
        self.assertEqual(v[('Filenames', 'BIOS')], 'scph.bin')
        self.assertIs(v[('UI', 'SetupWizardIncomplete')], False)

    def test_missing_bios_is_said(self):
        store = Store(self.root / 'cfg')
        game = self.root / 'g.iso'
        sony_image(game, 'BOOT2 = cdrom0:\\SLUS_204.32;1\n')
        g = {'emu': 'pcsx2', 'path': str(game), 'title': 'G', 'raw': 'g'}
        with mock.patch('pathlib.Path.home', return_value=self.root), \
                mock.patch.dict(os.environ, {'XDG_DATA_HOME': str(self.root / 'data')}), \
                mock.patch('modules.games.detect.find') as find:
            find.return_value = detect.Found('binary', ['pcsx2'])
            with self.assertRaises(launch.LaunchError):
                launch.plan(g, store)


class StorageTest(Base):
    def test_everything_is_kept_in_the_launcher_folder(self):
        store = Store(self.root)
        home = store.home
        for eid in ('pcsx2', 'duckstation'):
            emu = EMULATORS[eid]
            st = emu.storage(home)
            for value in st['ini'].values():
                self.assertTrue(str(value).startswith(str(home)), value)
            self.assertTrue(any(str(home) in str(f) for f in st['rw']))
        self.assertEqual(EMULATORS['dolphin'].storage(home)['args'][0], '-u')
        self.assertTrue(EMULATORS['dolphin'].files_dir(home, True).is_relative_to(home))
        fly = ' '.join(EMULATORS['flycast'].storage(home)['args'])
        self.assertIn('SavestatePath=' + str(home), fly)
        self.assertIn('VMUPath=', fly)

    def test_prepare_makes_the_folders(self):
        from modules.games import paths
        paths.prepare(self.root, EMULATORS.values())
        for name in ('gamecube', 'wii', 'ps2', 'ps1', 'dreamcast'):
            self.assertTrue((self.root / 'roms' / name).is_dir(), name)
        self.assertTrue((self.root / 'bios' / 'pcsx2').is_dir())

    def test_a_foreign_file_is_kept_aside_once(self):
        f = self.root / 'a' / 'x.cfg'
        f.parent.mkdir()
        f.write_text('theirs')
        inifile.write_keeping_backup(f, 'ours')
        inifile.write_keeping_backup(f, 'ours2')
        self.assertEqual(f.read_text(), 'ours2')
        self.assertEqual((f.parent / 'x.cfg.ftvl-backup').read_text(), 'theirs')


class StoreTest(Base):
    def test_paths_and_favorites_persist(self):
        s = Store(self.root)
        s.add_path('dolphin', '/games/gc')
        self.assertFalse(s.add_path('dolphin', '/games/gc'))
        s.toggle_favorite('/g/x.iso')
        s.add_time('/g/x.iso', 90)
        s2 = Store(self.root)
        own = [(self.root / 'launcher' / 'roms' / n, True) for n in ('gamecube', 'wii')]
        self.assertEqual(s2.paths('dolphin'), own + [(Path('/games/gc'), True)])
        self.assertEqual(s2.paths('pcsx2'), [(self.root / 'launcher' / 'roms' / 'ps2', True)])
        self.assertTrue(s2.is_favorite('/g/x.iso'))
        self.assertEqual(s2.played('/g/x.iso'), 90)


class InstalledTest(unittest.TestCase):
    def test_only_installed_emulators_take_part(self):
        with tempfile.TemporaryDirectory() as tmp:
            store = Store(Path(tmp))
            for system, name in (('gamecube', 'A.rvz'), ('ps2', 'B.iso')):
                folder = store.home / 'roms' / system
                folder.mkdir(parents=True)
                (folder / name).write_bytes(b'0' * 64)
            only_dolphin = lambda emu, custom='': emu.id == 'dolphin' or None
            done = threading.Event()
            lib = library.Library(store)
            with mock.patch.object(detect, 'find', only_dolphin):
                lib.refresh(done.set)
                self.assertTrue(done.wait(10))
            self.assertEqual([g['emu'] for g in lib.snapshot()], ['dolphin'])


class NewSettingsFileTest(unittest.TestCase):
    def test_pcsx2_version_is_added_once_and_never_changed(self):
        emu = EMULATORS['pcsx2']
        with tempfile.TemporaryDirectory() as tmp:
            store = Store(Path(tmp) / 'cfg')
            bios_dir = store.home / 'bios' / 'pcsx2'
            bios_dir.mkdir(parents=True)
            (bios_dir / 'ps2-0230e-20080220.bin').write_bytes(b'0' * (4 << 20))
            game = store.home / 'roms' / 'ps2' / 'A.iso'
            game.parent.mkdir(parents=True)
            sony_image(game, 'cdrom0:\\SLES_500.00;1')
            found = detect.Found('system', ['pcsx2-qt'])
            ini = Path(tmp) / 'xdg' / 'PCSX2' / 'inis' / 'PCSX2.ini'
            with mock.patch.dict(os.environ, {'XDG_CONFIG_HOME': str(Path(tmp) / 'xdg')}), \
                    mock.patch.object(detect, 'find', lambda *a: found), \
                    mock.patch('modules.games.controllers.pads', lambda: []):
                launch.plan({'emu': emu.id, 'path': str(game)}, store)
                self.assertEqual(inifile.read(ini, 'UI', 'SettingsVersion'), '1')
                inifile.update(ini, {('UI', 'SettingsVersion'): 2})
                launch.plan({'emu': emu.id, 'path': str(game)}, store)
                self.assertEqual(inifile.read(ini, 'UI', 'SettingsVersion'), '2')

    def test_a_flatpak_gets_a_locale_its_sandbox_has(self):
        # without the user's locale in it Dolphin aborted on every save state
        with tempfile.TemporaryDirectory() as tmp:
            store = Store(Path(tmp) / 'cfg')
            game = Path(tmp) / 'A.iso'
            game.write_bytes(b'0' * 4096)
            found = detect.Found('flatpak', ['flatpak', 'run'], flatpak='org.DolphinEmu.dolphin-emu')
            with mock.patch.object(detect, 'find', lambda *a: found), \
                    mock.patch.object(launch.check, 'problem', lambda *a: None), \
                    mock.patch('modules.games.controllers.pads', lambda: []):
                argv = launch.plan({'emu': 'dolphin', 'path': str(game)}, store)
        self.assertIn('--env=LC_ALL=C.UTF-8', argv[:argv.index(found.flatpak)])


class HotkeyTest(unittest.TestCase):
    def test_duckstation_saves_without_its_slot_picker(self):
        duck = EMULATORS['duckstation']
        self.assertEqual(duck.state_script('save', 3, 1), [(87,)])     # one key, whatever the slot before
        keys = duck.hotkeys()
        # the names are swapped: "Global" is the one that saves the game's own slot
        self.assertEqual(keys[('Hotkeys', 'SaveGlobalState3')], 'Keyboard/F11')
        self.assertEqual(keys[('Hotkeys', 'LoadGlobalState3')], 'Keyboard/F3')
        self.assertEqual(keys[('Hotkeys', 'SaveGameState3')], '')
        self.assertEqual(keys[('Hotkeys', 'SelectNextSaveStateSlot')], '')
        self.assertEqual(keys[('Hotkeys', 'ToggleFullscreen')], '')    # F11 is a save key

    def test_one_key_does_one_thing(self):
        """A combo such as Shift+F1 made Dolphin load while saving."""
        for emu in EMULATORS.values():
            seen = {}
            for kind in ('save', 'load'):
                for slot in range(1, emu.slots + 1):
                    script = emu.state_script(kind, slot, slot)       # already on that slot
                    self.assertEqual({len(keys) for keys in script}, {1}, (emu.id, kind, slot))
                    seen.setdefault(script[-1] if len(script) == 1 else tuple(script), set()).add(kind)
            self.assertTrue(all(len(kinds) == 1 for kinds in seen.values()), emu.id)

    def test_every_slot_is_bound_to_the_key_pressed(self):
        dolphin = EMULATORS['dolphin'].hotkeys()
        self.assertEqual(dolphin[('Hotkeys', 'Save State/Save State Slot 5')], '`Insert`')
        self.assertEqual(dolphin[('Hotkeys', 'Load State/Load State Slot 5')], '`F5`')
        self.assertEqual(EMULATORS['dolphin'].state_keys('save', 5), (110,))
        self.assertEqual(EMULATORS['dolphin'].state_keys('load', 5), (63,))

    def test_other_shortcuts_on_our_keys_are_cleared(self):
        mine = {'Custom': 'Keyboard/F8', 'Mine': 'Keyboard/Control & Keyboard/Insert',
                'Other': 'Keyboard/Tab', 'LoadStateFromSlot1': 'Keyboard/F1'}
        self.assertEqual(EMULATORS['pcsx2'].other_hotkeys(mine),
                         {('Hotkeys', 'Custom'): '', ('Hotkeys', 'Mine'): ''})
        duck = EMULATORS['duckstation'].other_hotkeys({'FastForward': 'Keyboard/F7', 'Shot': 'Keyboard/P'})
        self.assertEqual(duck, {('Hotkeys', 'FastForward'): ''})

    def test_a_second_binding_of_a_hotkey_goes_away(self):
        from modules.games import inifile
        with tempfile.TemporaryDirectory() as tmp:
            ini = Path(tmp) / 'a.ini'
            ini.write_text('[Hotkeys]\nSave = Keyboard/F1\nSave = SDL-0/Back\nOther = x\n')
            inifile.update(ini, {('Hotkeys', 'Save'): 'Keyboard/F5'})
            self.assertEqual(ini.read_text(), '[Hotkeys]\nSave = Keyboard/F5\nOther = x\n')
            self.assertEqual(inifile.section(ini, 'Hotkeys'), {'Save': 'Keyboard/F5', 'Other': 'x'})

    def test_pause_button(self):
        with tempfile.TemporaryDirectory() as tmp:
            store = Store(tmp)
            self.assertEqual(store.pause_button, 'start+select')
            store.pause_button = 'guide'
            self.assertEqual(Store(tmp).pause_button, 'guide')
            opts = controllers.options(store, 'pcsx2')
            ini = EMULATORS['pcsx2'].controller_files(['P'], opts)['inis/PCSX2.ini']
            self.assertEqual(ini[('Pad1', 'Analog')], '')       # the game must not get it too
            store.data['pause_button'] = 'nonsense'
            self.assertEqual(store.pause_button, 'start+select')

    def test_rmg_chooses_the_slot_then_saves_or_loads(self):
        rmg = EMULATORS['rmg']
        self.assertEqual(rmg.state_script('save', 3, 1), [(61,), (67,)])
        self.assertEqual(rmg.state_script('load', 8, 8), [(66,), (68,)])
        keys = rmg.hotkeys()
        section = "Rosalie's Mupen GUI KeyBindings"
        self.assertEqual(keys[(section, 'SaveStateSlot3')], '"F3"')
        self.assertEqual(keys[(section, 'SaveState')], '"F9"')
        self.assertEqual(keys[(section, 'LoadState')], '"F10"')
        self.assertEqual(keys[(section, 'SoftReset')], '""')          # F1 would reset the console
        bound = [v for v in keys.values() if v != '""']
        self.assertEqual(len(bound), len(set(bound)))
        self.assertEqual(rmg.other_hotkeys({'Mine': '"F9"', 'Other': '"Shift+F1"'}), {(section, 'Mine'): '""'})

    def test_rmg_keeps_everything_in_the_launcher(self):
        with tempfile.TemporaryDirectory() as tmp:
            storage = EMULATORS['rmg'].storage(Path(tmp))
            for key in ('SaveStatePath', 'SaveSRAMPath', 'ScreenshotPath'):
                self.assertTrue(storage['ini'][('Core', key)].startswith(f'"{Path(tmp).resolve()}/saves/rmg/'))
            self.assertEqual(storage['ini'][('Core', 'SaveStatePath')], storage['ini'][('Core', 'SaveSRAMPath')])

    def test_rmg_controller_and_accessory(self):
        rmg = EMULATORS['rmg']
        opts = {'pad_swap': False, 'pad_rumble': True}
        ini = rmg.controller_files(['A', 'B', 'C'], opts)['mupen64plus.cfg']
        first = "Rosalie's Mupen GUI - Input Plugin Profile 0"
        self.assertIs(ini[(first, 'PluggedIn')], True)
        self.assertEqual(ini[(first, 'Sensitivity')], 100)
        self.assertEqual(ini[(first, 'A_Data')], '"0"')
        self.assertIs(ini[(first[:-1] + '2', 'PluggedIn')], True)
        self.assertIs(ini[(first[:-1] + '3', 'PluggedIn')], False)     # no fourth pad
        self.assertEqual(rmg.ini_values(rmg.values({'pak': 1}), True)[(first, 'Pak')], 1)

    def test_rmg_video_options_go_to_the_video_plugin(self):
        rmg = EMULATORS['rmg']
        values = rmg.values({'scale': 3, 'aspect': 2, 'fps': True, 'vsync': False})
        video = rmg.setting_files(values, True)['GLideN64.ini']
        self.assertEqual(video[('User', 'frameBufferEmulation\\nativeResFactor')], 3)
        self.assertEqual(video[('User', 'frameBufferEmulation\\aspect')], 2)
        self.assertEqual(repr(video[('User', 'onScreenDisplay\\showFPS')]), '1')      # it reads numbers only
        self.assertEqual(repr(video[('User', 'video\\verticalSync')]), '0')
        self.assertTrue(video[('User', 'font\\name')].startswith('/usr/share/fonts/'))
        self.assertNotIn('Video-GLideN64', {s for s, _ in rmg.ini_values(values, True)})

    def test_cover_found_with_the_words_in_another_order(self):
        with tempfile.TemporaryDirectory() as tmp:
            covers = Covers(tmp)
            covers._index['Nintendo - Nintendo 64'] = ['GoldenEye 007 (Europe)', 'GoldenEye 007 (USA)', 'Banjo-Tooie (USA)']
            game = {'emu': 'rmg', 'raw': '007 - GoldenEye (Europe)', 'title': '007 - GoldenEye', 'region': 'EN'}
            self.assertIn('GoldenEye%20007%20%28Europe%29', covers._libretro_urls(game)[1])

    def test_cover_search_ranks_what_was_typed(self):
        names = ['1080 Snowboarding (Japan, USA)', '1080 Snowboarding (Europe)', 'Banjo-Kazooie (Europe)',
                 'Banjo-Tooie (Europe)', 'Banjo-Kazooie (USA) (Beta)', 'Pokémon Stadium (Europe)']
        self.assertEqual(rank(names, 'banjo kazooie', 'EN'),
                         ['Banjo-Kazooie (Europe)', 'Banjo-Kazooie (USA) (Beta)'])
        self.assertEqual(rank(names, 'banjo')[-1], 'Banjo-Kazooie (USA) (Beta)')
        self.assertEqual(rank(names, 'pokemon'), ['Pokémon Stadium (Europe)'])
        self.assertEqual(rank(names, '1080 teneighty', 'EN')[0], '1080 Snowboarding (Europe)')   # one word is wrong
        self.assertEqual(rank(names, 'zelda'), [])
        zelda = ['Zelda Chuanshuo (China)', 'Legend of Zelda, The - Ocarina of Time (Europe)']
        self.assertEqual(rank(zelda, 'zelda', 'EN')[0], zelda[1])           # the region before the first word
        self.assertEqual(rank(names, '  '), [])

    def test_cover_search_looks_in_both_consoles_of_dolphin(self):
        with tempfile.TemporaryDirectory() as tmp:
            covers = Covers(tmp)
            covers._index['Nintendo - GameCube'] = ['Metroid Prime (Europe)']
            covers._index['Nintendo - Wii'] = ['Metroid - Other M (Europe)']
            found = covers.search({'emu': 'dolphin'}, 'metroid')
            self.assertEqual(len(found), 2)
            self.assertIn('Nintendo_-_Wii/master/Named_Boxarts/Metroid%20-%20Other%20M', dict(found)['Metroid - Other M (Europe)'])

    def test_chosen_cover_wins_until_it_is_looked_for_again(self):
        with tempfile.TemporaryDirectory() as tmp:
            covers = Covers(tmp)
            rom = Path(tmp) / 'Game.z64'
            rom.write_bytes(b'x')
            rom.with_suffix('.png').write_bytes(b'\x89PNG\r\n\x1a\n beside')
            game = {'emu': 'rmg', 'raw': 'Game', 'path': str(rom)}
            file = covers.choose(game, b'\x89PNG\r\n\x1a\n chosen')
            self.assertEqual(covers.local(game), file)
            self.assertIsNone(covers.choose(game, b'not a picture'))
            self.assertEqual(covers.local(game), file)
            covers._index['Nintendo - Nintendo 64'] = []
            again = dict(game, again=True)
            with mock.patch('modules.games.covers.requests.get', side_effect=requests.ConnectionError):
                self.assertIsNone(covers.fetch(again))
            self.assertEqual(covers.local(game), file)          # no network: it stays
            covers._missed(covers._key(game), remember=True)    # looked for all the same
            with mock.patch.object(Covers, '_get', return_value=b'\x89PNG\r\n\x1a\n new'):
                self.assertTrue(covers.fetch(again))
            self.assertEqual(covers.local(game), str(rom.with_suffix('.png')))

    def test_cover_picked_while_another_is_looked_for_stays(self):
        with tempfile.TemporaryDirectory() as tmp:
            covers = Covers(tmp)
            covers._index['Nintendo - Nintendo 64'] = []
            game = {'emu': 'rmg', 'raw': 'Game', 'path': str(Path(tmp) / 'Game.z64')}
            file = Path(covers.choose(game, b'\x89PNG\r\n\x1a\n first'))
            os.utime(file, (1, 1))

            def get(url):
                covers.choose(game, b'\x89PNG\r\n\x1a\n second')
                return b'\x89PNG\r\n\x1a\n found'
            with mock.patch.object(Covers, '_get', side_effect=get):
                covers.fetch(dict(game, again=True))
            self.assertEqual(covers.local(game), str(file))
            self.assertTrue(file.read_bytes().endswith(b'second'))

    def test_a_mouse_is_no_controller(self):
        with tempfile.TemporaryDirectory() as tmp:
            for js, name, keys in (('js0', 'Gaming Mouse', 'ffffffff0000 0 0 0 0'),
                                   ('js1', 'Gamepad', '7cdb000000000000 0 0 0 0'), ('js2', 'Unknown', None)):
                device = Path(tmp) / js / 'device'
                (device / 'capabilities').mkdir(parents=True)
                (device / 'name').write_text(name + '\n')
                if keys:
                    (device / 'capabilities/key').write_text(keys + '\n')
            with mock.patch.object(controllers, '_pads', None), \
                    mock.patch.object(controllers, 'Path', lambda _: Path(tmp)):
                self.assertEqual(controllers.pads(), ['Gamepad', 'Unknown'])

    def test_cover_that_names_another_file(self):
        png = b'\x89PNG\r\n\x1a\n data'

        class Answer:
            status_code = 200

            def __init__(self, content):
                self.content = content

        with mock.patch('modules.games.covers.requests.get',
                        side_effect=lambda url, **kw: Answer(png if url.endswith('/Real%20Game.png') else b'Real Game.png')):
            self.assertEqual(Covers._get('https://host/boxarts/Alias.png'), png)

    def test_duckstation_folder_keys(self):
        ini = EMULATORS['duckstation'].storage(Path('/x'))['ini']
        self.assertEqual(set(ini), {('BIOS', 'SearchDirectory'), ('Folders', 'SaveStates'),
                                    ('MemoryCards', 'Directory')})

class BrokenGameTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir = Path(tmp.name)

    def file(self, name, data):
        path = self.dir / name
        path.write_bytes(data)
        return path

    def test_images_are_recognised_by_how_they_start(self):
        gc_image(self.dir / 'good.iso')
        self.assertIsNone(check.problem(self.dir / 'good.iso', 'dolphin'))
        sony_image(self.dir / 'ps.iso', 'cdrom0:\\SLES_500.00;1')
        self.assertIsNone(check.problem(self.dir / 'ps.iso', 'pcsx2'))
        self.assertIsNone(check.problem(self.file('a.z64', b'\x80\x37\x12\x40' + bytes(60)), 'rmg'))
        self.assertIsNone(check.problem(self.file('a.chd', b'MComprHD' + bytes(60)), 'duckstation'))
        for name, emu in (('b.iso', 'dolphin'), ('c.iso', 'pcsx2'), ('b.z64', 'rmg'), ('b.chd', 'flycast')):
            self.assertIsNotNone(check.problem(self.file(name, bytes(0x9400)), emu), name)
        self.assertIsNotNone(check.problem(self.file('empty.cdi', b''), 'flycast'))

    def test_a_list_of_discs_full_of_zeros_is_damaged(self):
        self.assertEqual(check.problem(self.file('g.m3u', bytes(64)), 'duckstation'),
                         ('Damaged or unsupported file', None))

    def test_a_cue_needs_every_file_it_names(self):
        cue = self.file('g.cue', b'FILE "g (Track 1).bin" BINARY\r\n  TRACK 01 MODE2/2352\r\n')
        self.assertEqual(check.problem(cue, 'duckstation'), ('Missing file: {0}', 'g (Track 1).bin'))
        self.file('g (Track 1).bin', b'x')
        self.assertIsNone(check.problem(cue, 'duckstation'))

    def test_gdi_and_playlists(self):
        gdi = self.file('g.gdi', b'2\n1 0 4 2352 "track 01.bin" 0\n2 600 0 2352 track02.raw 0\n')
        self.file('track 01.bin', b'x')
        self.assertEqual(check.problem(gdi, 'flycast'), ('Missing file: {0}', 'track02.raw'))
        self.file('track02.raw', b'x')
        self.assertIsNone(check.problem(gdi, 'flycast'))
        m3u = self.file('g.m3u', b'g.gdi\ndisc2.chd\n')
        self.assertEqual(check.problem(m3u, 'flycast'), ('Missing file: {0}', 'disc2.chd'))

    def watch(self, emu):
        log = self.file('out.log', b'')
        return health.Watch(EMULATORS[emu], log), log

    def test_an_error_in_the_output_is_seen_even_in_two_pieces(self):
        watch, log = self.watch('rmg')
        log.write_bytes(b'[CORE]  open_rom(): not a va')
        self.assertFalse(watch.failed())
        with open(log, 'ab') as f:
            f.write(b'lid ROM image\n')
        self.assertTrue(watch.failed())

    def test_a_disc_never_loaded_is_a_failure(self):
        watch, log = self.watch('duckstation')
        with mock.patch.object(health.time, 'monotonic', return_value=100.0):
            log.write_bytes(b"I/System: Loading CD image 'a.cue'...\n")
            self.assertFalse(watch.failed())
        with mock.patch.object(health.time, 'monotonic', return_value=113.0):
            self.assertTrue(watch.failed())

    def test_a_loaded_disc_is_not(self):
        watch, log = self.watch('duckstation')
        log.write_bytes(b"I/System: Loading CD image 'a.cue'...\nI/System: Console Region: PAL\n")
        self.assertFalse(watch.failed())
        with mock.patch.object(health.time, 'monotonic', return_value=watch.started + 60):
            self.assertFalse(watch.failed())


if __name__ == '__main__':
    unittest.main()
