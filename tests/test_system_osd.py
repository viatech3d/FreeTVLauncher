import json
import os
import stat
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from modules.system_osd import ShellOsdSwitch, VolumeOsdSwitch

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
# kreadconfig6 and kwriteconfig6: one file per key in $FAKE_CONFIG
KCONFIG = '''#!/bin/sh
args="$*"
for last; do :; done
while [ $# -gt 0 ]; do [ "$1" = --key ] && key=$2; shift; done
case "$0" in
  *kreadconfig*) cat "$FAKE_CONFIG/$key" 2>/dev/null; exit 0 ;;
esac
echo "$args" >> "$FAKE_CONFIG/log"
case " $args " in
  *" --delete "*) rm -f "$FAKE_CONFIG/$key" ;;
  *) printf %s "$last" > "$FAKE_CONFIG/$key" ;;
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
        self.config = self.tmp / 'config'
        self.config.mkdir()
        env = mock.patch.dict(os.environ, {
            'PATH': f'{self.tmp}:{os.environ["PATH"]}', 'FAKE_DB': str(self.db),
            'FAKE_CONFIG': str(self.config), 'KDE_SESSION_VERSION': '6'})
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

    def values(self):
        return {p.name: p.read_text() for p in self.config.iterdir() if p.name != 'log'}

    def test_plasma_gives_back_the_previous_value(self):
        for before in ({}, {'VolumeOsd': 'true', 'MuteOsd': 'true'}):
            with self.subTest(before=before):
                for key, value in before.items():
                    (self.config / key).write_text(value)
                switch = self.switch('KDE')
                self.assertTrue(switch.hide())
                self.assertTrue(switch.keeps_keys)
                self.assertEqual(self.values(), {'VolumeOsd': 'false', 'MuteOsd': 'false'})
                switch.restore()
                self.assertEqual(self.values(), before)

    def test_saved_by_an_older_version(self):
        (self.config / 'VolumeOsd').write_text('false')
        (self.tmp / 'volume_osd.json').write_text('{"VolumeOsd": "true"}')
        switch = self.switch('KDE')
        switch.hide()
        switch.restore()
        self.assertEqual(self.values(), {'VolumeOsd': 'true'})

    def test_shell_popups(self):
        os.environ['XDG_CURRENT_DESKTOP'] = 'KDE'
        switch = ShellOsdSwitch(self.tmp)
        self.assertTrue(switch.hide())
        self.assertEqual(self.values(), {'Enabled': 'false'})
        switch.restore()
        self.assertEqual(self.values(), {})
        os.environ['XDG_CURRENT_DESKTOP'] = 'GNOME'
        self.assertFalse(ShellOsdSwitch(self.tmp).hide())

    def test_refresh_announces_the_change_again(self):
        switch = self.switch('KDE')
        switch.refresh()                        # nothing hidden, nothing sent
        self.assertFalse((self.config / 'log').exists())
        switch.hide()
        (self.config / 'log').unlink()
        switch.refresh()
        sent = (self.config / 'log').read_text()
        self.assertEqual(sent.count('--notify'), 4)     # removed and set, both keys
        self.assertEqual(self.values(), {'VolumeOsd': 'false', 'MuteOsd': 'false'})
        switch.restore()
        self.assertEqual(self.values(), {})

    def test_closed_stays_restored(self):
        switch = self.switch('KDE')
        switch.hide()
        switch.close()
        self.assertTrue(switch.closed)
        self.assertEqual(self.values(), {})

    def test_other_desktops_are_not_touched(self):
        for desktop in ('XFCE', 'sway', ''):
            with self.subTest(desktop):
                switch = self.switch(desktop)
                self.assertFalse(switch.hide())
                self.assertEqual(self.changed(), {})
                self.assertEqual(self.values(), {})
