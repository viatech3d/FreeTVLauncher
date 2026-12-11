import io
import os
import tempfile
import unittest
from unittest import mock

from modules import store

XML = b'''<components>
<component type="desktop-application"><id>a.b.Player</id><name>Player</name><name xml:lang="es">Reproductor</name>
<summary>Plays</summary><categories><category>AudioVideo</category><category>Video</category></categories>
<bundle type="flatpak">app/a.b.Player/x86_64/stable</bundle></component>
<component type="desktop-application"><id>a.b.Editor</id><name>Editor</name>
<categories><category>Office</category></categories><bundle type="flatpak">app/a.b.Editor/x86_64/stable</bundle></component>
<component type="addon"><id>a.b.Plugin</id><categories><category>Game</category></categories>
<bundle type="flatpak">runtime/a.b.Plugin/x86_64/stable</bundle></component>
</components>'''


class StoreTest(unittest.TestCase):
    def test_catalog(self):
        apps = store.parse_catalog(io.BytesIO(XML), 'es')
        self.assertEqual(list(apps), ['a.b.Player'])
        self.assertEqual(apps['a.b.Player']['name'], 'Reproductor')
        self.assertEqual(apps['a.b.Player']['summary'], 'Plays')

    def test_sections(self):
        self.assertEqual(store.section_of(['AudioVideo', 'Audio']), 'music')
        self.assertEqual(store.section_of(['AudioVideo']), 'video')
        self.assertEqual(store.section_of(['AudioVideo', 'Game']), 'games')

    def test_order(self):
        apps = {i: {'id': i, 'name': i, 'section': 'video'} for i in ('b', 'a', 'c')}
        self.assertEqual([a['id'] for a in store.ordered(apps, {'c': 5})], ['c', 'a', 'b'])

    def test_integrated(self):
        apps = {i: {'id': i} for i in ('org.flycast.Flycast', 'a.b.Player', store.VACUUMTUBE)}
        self.assertEqual([a['id'] for a in store.integrated(apps)], [store.VACUUMTUBE, 'org.flycast.Flycast'])

    def test_vacuumtube_from_its_releases_only_when_missing(self):
        self.assertEqual(store.with_vacuumtube({}, 'x86_64')[store.VACUUMTUBE]['source'], 'release')
        listed = {store.VACUUMTUBE: {'source': store.REMOTE}}
        self.assertEqual(store.with_vacuumtube(listed, 'x86_64')[store.VACUUMTUBE]['source'], store.REMOTE)
        self.assertEqual(store.with_vacuumtube({}, 'riscv64'), {})

    def test_wrong_checksum_installs_nothing(self):
        release = (b'{"assets": [{"name": "VacuumTube-x86_64.AppImage", "size": 4,'
                   b' "digest": "sha256:00", "browser_download_url": "u"}]}')
        with tempfile.TemporaryDirectory() as tmp, mock.patch.dict(os.environ, XDG_DATA_HOME=tmp), \
                mock.patch.object(store, '_open', side_effect=[io.BytesIO(release), io.BytesIO(b'data')]):
            self.assertFalse(store._install_release(lambda p: None, 'x86_64'))
            self.assertFalse(store.appimage_path().exists())
            self.assertFalse(store.desktop_path().exists())


if __name__ == '__main__':
    unittest.main()
