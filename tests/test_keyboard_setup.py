import os
import stat
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from modules.keyboard import setup

# stands for kreadconfig6 and kwriteconfig6: the value lives in $FAKE_VALUE
FAKE = '''#!/bin/sh
case "$0" in
  *kreadconfig*) cat "$FAKE_VALUE" 2>/dev/null; exit 0 ;;
esac
for last; do :; done
if [ "$last" = --delete ]; then rm -f "$FAKE_VALUE"; else printf %s "$last" > "$FAKE_VALUE"; fi
'''


class SetupTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = Path(tmp.name)
        for name in ('kreadconfig6', 'kwriteconfig6'):
            tool = self.tmp / name
            tool.write_text(FAKE)
            tool.chmod(tool.stat().st_mode | stat.S_IXUSR)
        self.value = self.tmp / 'value'
        env = mock.patch.dict(os.environ, {
            'PATH': f'{self.tmp}:{os.environ["PATH"]}', 'FAKE_VALUE': str(self.value),
            'XDG_CONFIG_HOME': str(self.tmp / 'config'), 'XDG_DATA_HOME': str(self.tmp / 'data'),
            'XDG_CURRENT_DESKTOP': 'KDE', 'XDG_SESSION_TYPE': 'wayland', 'KDE_SESSION_VERSION': '6'})
        env.start()
        self.addCleanup(env.stop)

    def test_only_on_plasma_wayland(self):
        self.assertTrue(setup.supported())
        for name, value in (('XDG_CURRENT_DESKTOP', 'GNOME'), ('XDG_SESSION_TYPE', 'x11')):
            with mock.patch.dict(os.environ, {name: value}):
                self.assertFalse(setup.supported())

    def test_enable_and_disable(self):
        self.assertFalse(setup.enabled())
        setup.enable()
        self.assertTrue(setup.enabled())
        self.assertIn('X-KDE-Wayland-VirtualKeyboard=true', setup.desktop_file().read_text())
        self.assertIn('KWIN_IM_SHOW_ALWAYS=1', setup.env_file().read_text())
        setup.disable()
        self.assertFalse(setup.enabled())
        self.assertFalse(self.value.exists())
        self.assertFalse(setup.env_file().exists())

    def test_gives_back_the_previous_keyboard(self):
        self.value.write_text('/usr/share/applications/other.desktop')
        setup.enable()
        setup.enable()
        setup.disable()
        self.assertEqual(self.value.read_text(), '/usr/share/applications/other.desktop')
