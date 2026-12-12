import os
import unittest

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

from modules import cards
from modules.atv.art import ArtCache

APPS = {
    'dolphin': {'name': 'Dolphin Emulator', 'desktop_id': 'org.DolphinEmu.dolphin-emu.desktop'},
    'pcsx2': {'name': 'PCSX2', 'path': '/usr/bin/flatpak run net.pcsx2.PCSX2'},
    'duck': {'name': 'DuckStation', 'desktop_id': 'org.duckstation.DuckStation.desktop'},
    'fly': {'name': 'Flycast', 'desktop_id': 'org.flycast.Flycast.desktop'},
    'n64': {'name': 'Mupen', 'path': 'flatpak run com.github.Rosalie241.RMG'},
    'yt': {'name': 'YouTube', 'path': 'flatpak run rocks.shy.VacuumTube'},
}


class CardsTest(unittest.TestCase):
    def test_every_known_app_has_a_sealed_card(self):
        for app in APPS.values():
            data = cards.card(app)
            self.assertTrue(data.startswith(b'\x89PNG'), app['name'])
        for ident in cards.IDS:
            raw = (cards.DIR / f'{cards.stem(ident)}.dat').read_bytes()
            self.assertFalse(raw.startswith(b'\x89PNG'))

    def test_other_apps_and_builtins_have_none(self):
        self.assertEqual(cards.card({'name': 'Firefox', 'path': '/snap/bin/firefox'}), b'')
        self.assertEqual(cards.card({'name': 'x', 'path': 'org.flycast.Flycast', 'builtin': 'games'}), b'')

    def test_card_beats_a_downloaded_cover_but_not_a_picked_image(self):
        import tempfile
        from pathlib import Path
        with tempfile.TemporaryDirectory() as tmp:
            tiles = Path(tmp) / 'tiles'
            tiles.mkdir()
            cover = tiles / 'PCSX2.png'
            cover.write_bytes(b'x')
            art = ArtCache(tiles)
            app = dict(APPS['pcsx2'], icon=str(cover))
            self.assertTrue(art.art_path(app).startswith('card:'))
            mine = Path(tmp) / 'mine.png'
            mine.write_bytes(b'x')
            self.assertEqual(art.art_path(dict(app, icon=str(mine))), str(mine))


if __name__ == '__main__':
    unittest.main()
