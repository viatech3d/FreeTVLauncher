import json
import os
import stat
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from modules.system_osd import VolumeOsdSwitch

GNOME = 'org.gnome.settings-daemon.plugins.media-keys'
CINNAMON = 'org.cinnamon.desktop.keybindings.media-keys'
MATE = 'org.mate.SettingsDaemon.plugins.media-keys'
SCHEMAS = {
    GNOME: {'volume-up': "['']", 'volume-up-static': "['XF86AudioRaiseVolume']", 'www': "['']"},
    CINNAMON: {'volume-down': "['XF86AudioLowerVolume']"},
    MATE: {'volume-mute': "'XF86AudioMute'"},
}

GSETTINGS = '''#!/usr/bin/env python3
import json, os, sys
path = os.environ['FAKE_DB']
db = json.load(open(path))
cmd, schema = sys.argv[1], sys.argv[2]
if schema not in db:
    sys.exit(1)
if cmd == 'list-keys':
    print('\\n'.join(db[schema]))
elif cmd == 'get':
    print(db[schema][sys.argv[3]])
else:
    db[schema][sys.argv[3]] = sys.argv[4]
    json.dump(db, open(path, 'w'))
'''
# kreadconfig6 and kwriteconfig6: the value lives in $FAKE_VALUE
KCONFIG = '''#!/bin/sh
case "$0" in
  *kreadconfig*) cat "$FAKE_VALUE" 2>/dev/null; exit 0 ;;
esac
for last; do :; done
case " $* " in
  *" --delete "*) rm -f "$FAKE_VALUE" ;;
  *) printf %s "$last" > "$FAKE_VALUE" ;;
esac
'''


class SwitchTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = Path(tmp.name)
        for name, code in (('gsettings', GSETTINGS), ('kreadconfig6', KCONFIG), ('kwriteconfig6', KCONFIG)):
            tool = self.tmp / name
            tool.write_text(code)
            tool.chmod(tool.stat().st_mode | stat.S_IXUSR)
        self.db = self.tmp / 'db.json'
        self.db.write_text(json.dumps(SCHEMAS))
        self.value = self.tmp / 'value'
        env = mock.patch.dict(os.environ, {
            'PATH': f'{self.tmp}:{os.environ["PATH"]}', 'FAKE_DB': str(self.db),
            'FAKE_VALUE': str(self.value), 'KDE_SESSION_VERSION': '6'})
        env.start()
        self.addCleanup(env.stop)

    def switch(self, desktop):
        os.environ['XDG_CURRENT_DESKTOP'] = desktop
        return VolumeOsdSwitch(self.tmp)

    def changed(self):
        now = json.loads(self.db.read_text())
        return {k: v for s in now for k, v in now[s].items() if v != SCHEMAS[s][k]}

    def test_releases_only_the_volume_shortcuts(self):
        for desktop, expected in (('ubuntu:GNOME', {'volume-up': '[]', 'volume-up-static': '[]'}),
                                  ('X-Cinnamon', {'volume-down': '[]'}),
                                  ('MATE', {'volume-mute': "''"})):
            with self.subTest(desktop):
                switch = self.switch(desktop)
                self.assertTrue(switch.hide())
                self.assertFalse(switch.keeps_keys)
                self.assertEqual(self.changed(), expected)
                switch.restore()
                self.assertEqual(self.changed(), {})

    def test_restores_after_a_crash(self):
        self.switch('GNOME').hide()
        self.switch('GNOME').hide()     # must not save the released value
        self.switch('GNOME').restore()
        self.assertEqual(self.changed(), {})

    def test_plasma_gives_back_the_previous_value(self):
        for before in (None, 'true'):
            with self.subTest(before=before):
                if before:
                    self.value.write_text(before)
                switch = self.switch('KDE')
                self.assertTrue(switch.hide())
                self.assertTrue(switch.keeps_keys)
                self.assertEqual(self.value.read_text(), 'false')
                switch.restore()
                self.assertEqual(self.value.read_text() if self.value.exists() else None, before)

    def test_closed_stays_restored(self):
        switch = self.switch('KDE')
        switch.hide()
        switch.close()
        self.assertTrue(switch.closed)
        self.assertFalse(self.value.exists())

    def test_other_desktops_are_not_touched(self):
        for desktop in ('XFCE', 'sway', ''):
            with self.subTest(desktop):
                switch = self.switch(desktop)
                self.assertFalse(switch.hide())
                self.assertEqual(self.changed(), {})
                self.assertFalse(self.value.exists())
