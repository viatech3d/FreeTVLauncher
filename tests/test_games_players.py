import tempfile
import unittest
from pathlib import Path
from unittest import mock

from modules.games import sealed
from modules.games import covers, playtime
from modules.games.emulators import EMULATORS
from modules.games.store import Store

OPTS = {'pad_swap': False, 'pad_rumble': True, 'pause_button': 'start+select'}


def ports(emu_id, pads):
    emu = EMULATORS[emu_id]
    return emu.controller_files(pads, OPTS), emu.controller_args(pads, OPTS)


class PortsTest(unittest.TestCase):
    def test_controllers_of_each_console(self):
        self.assertEqual({e.id: e.players for e in EMULATORS.values()},
                         {'dolphin': 4, 'pcsx2': 2, 'duckstation': 2, 'flycast': 4, 'rmg': 4})

    def test_dolphin_numbers_each_name_apart(self):
        files, args = ports('dolphin', ['Pad A', 'Pad B', 'Pad A'])
        ini = files['GCPadNew.ini']
        self.assertEqual([ini[(f'GCPad{n}', 'Device')] for n in (1, 2, 3)],
                         ['SDL/0/Pad A', 'SDL/0/Pad B', 'SDL/1/Pad A'])
        self.assertTrue(EMULATORS['dolphin'].needs_mappings)       # else its names differ from ours
        self.assertEqual([a.split('=')[1] for a in args[1::2]], ['6', '6', '6', '0'])

    def test_sony_leaves_the_second_port_empty_with_one_pad(self):
        for eid in ('pcsx2', 'duckstation'):
            ini = ports(eid, ['P'])[0][EMULATORS[eid].ini]
            self.assertEqual(ini[('Pad2', 'Type')], 'None')
            self.assertNotIn(('Pad2', 'Cross'), ini)
            ini = ports(eid, ['P', 'P'])[0][EMULATORS[eid].ini]
            self.assertEqual(ini[('Pad2', 'Cross')], 'SDL-1/A')

    def test_flycast_plugs_one_controller_per_pad(self):
        args = ports('flycast', ['P', 'P'])[1]
        self.assertEqual(set(args[::2]), {'-config'})
        values = dict(a.split(':', 1)[1].split('=') for a in args[1::2])
        self.assertEqual([values[f'device{n}'] for n in (1, 2, 3, 4)], ['0', '0', '10', '10'])
        self.assertEqual((values['device2.1'], values['device3.1']), ('1', '10'))
        self.assertEqual((values['maple_sdl_joystick_0'], values['maple_sdl_joystick_1']), ('0', '1'))
        self.assertNotIn('maple_sdl_joystick_2', values)

    def test_rmg_has_four_ports(self):
        ini = ports('rmg', ['P'] * 4)[0]['mupen64plus.cfg']
        for n in range(4):
            self.assertIs(ini[(f"Rosalie's Mupen GUI - Input Plugin Profile {n}", 'PluggedIn')], True)

    def test_pads_beyond_the_console_are_ignored(self):
        for emu in EMULATORS.values():
            self.assertEqual(ports(emu.id, ['P'] * emu.players), ports(emu.id, ['P'] * 9))
            self.assertEqual(emu.pads_used(['P'] * 9), emu.players)


class ContractTest(unittest.TestCase):
    """What every system must have; see modules/games/README.md."""

    def test_cover_shape(self):
        for emu in EMULATORS.values():
            w, h = emu.cover_size
            self.assertTrue(150 <= w <= 360 and 150 <= h <= 320, emu.id)

    def test_console_photo(self):
        photos = Path(__file__).resolve().parents[1] / 'assets' / 'games'
        for emu in EMULATORS.values():
            data = sealed.read(photos / f'{emu.photo}.dat')
            self.assertEqual(data[8:12], b'WEBP', emu.id)

    def test_every_emulator_is_complete(self):
        for emu in EMULATORS.values():
            with self.subTest(emu.id):
                for value in (emu.name, emu.platform, emu.flatpak, emu.extensions, emu.systems,
                              emu.accepts, emu.folder_hints):
                    self.assertTrue(value)
                self.assertIn(emu.id, covers.SYSTEMS)
                self.assertGreaterEqual(emu.players, 1)
                self.assertEqual(emu.slots, 8)
                for slot in range(1, emu.slots + 1):
                    self.assertTrue(emu.state_script('save', slot, 1))
                    self.assertTrue(emu.state_script('load', slot, 1))

    def test_every_port_gets_its_own_setup(self):
        for emu in EMULATORS.values():
            setups = [repr(ports(emu.id, ['P'] * n)) for n in range(1, emu.players + 1)]
            with self.subTest(emu.id):
                self.assertEqual(len(set(setups)), emu.players)


class PlayTimeTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.store = Store(self.tmp.name)
        self.now = 1000.0
        clock = mock.patch.object(playtime.time, 'monotonic', side_effect=lambda: self.now)
        clock.start()
        self.addCleanup(clock.stop)
        self.addCleanup(self.tmp.cleanup)

    def run_for(self, clock, seconds, playing=True):
        clock.tick(playing)
        self.now += seconds
        clock.tick(playing)

    def test_only_time_played_counts(self):
        clock = playtime.Clock(self.store, '/g')
        self.run_for(clock, 100)
        self.run_for(clock, 500, playing=False)         # paused
        self.run_for(clock, 20)
        clock.stop()
        self.assertEqual(Store(self.tmp.name).played('/g'), 120)

    def test_saved_while_playing(self):
        clock = playtime.Clock(self.store, '/g')
        for _ in range(90):
            self.run_for(clock, 1)
        self.assertEqual(Store(self.tmp.name).played('/g'), 60)

    def test_times_played(self):
        self.assertEqual(self.store.plays('/g'), 0)
        self.store.started('/g')
        self.store.count_play('/g')
        self.store.count_play('/g')
        self.assertEqual(Store(self.tmp.name).plays('/g'), 2)
        self.store.count_play('/g', -1)
        self.assertEqual(self.store.plays('/g'), 1)

    def test_games_played_before_the_count_have_one(self):
        self.store.add_time('/old', 300)
        self.assertEqual(self.store.plays('/old'), 1)
        self.store.count_play('/old')
        self.assertEqual(self.store.plays('/old'), 2)

    def test_texts(self):
        from modules.i18n import tr
        self.assertEqual(playtime.duration_text(30), tr('Less than 1 min'))
        self.assertEqual(playtime.duration_text(3900), tr('{0} h {1} min').format(1, 5))
        self.assertEqual(playtime.summary(self.store, '/g'), tr('Never played'))


if __name__ == '__main__':
    unittest.main()
