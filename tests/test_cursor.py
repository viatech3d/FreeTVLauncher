import json
import os
import tempfile
import unittest
from unittest import mock

from modules import cursor


class CursorTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = tmp.name
        self.calls = []
        self.values = {}

    def run_fake(self, *cmd):
        self.calls.append(cmd)
        if 'kreadconfig' in cmd[0]:
            return self.values.get(cmd[-1], '')
        if cmd[:2] == ('hyprctl', '-j'):
            return json.dumps({'option': cmd[-1], 'float': 0.0})
        return ''

    def hider(self, env):
        for patch in (mock.patch.dict(os.environ, env, clear=True),
                      mock.patch.object(cursor.shutil, 'which', lambda name: name),
                      mock.patch.object(cursor, '_run', self.run_fake)):
            patch.start()
            self.addCleanup(patch.stop)
        return cursor.CursorHider(self.tmp)

    def test_picks_whoever_draws_the_screen(self):
        wayland = {'WAYLAND_DISPLAY': 'wayland-0', 'DISPLAY': ':0'}
        for env, expected in (({**wayland, 'XDG_CURRENT_DESKTOP': 'KDE'}, cursor._Plasma),
                              ({**wayland, 'SWAYSOCK': '/s'}, cursor._Sway),
                              ({**wayland, 'HYPRLAND_INSTANCE_SIGNATURE': 'x'}, cursor._Hyprland),
                              ({'DISPLAY': ':0', 'XDG_CURRENT_DESKTOP': 'XFCE'}, cursor._X11),
                              ({'DISPLAY': ':0', 'XDG_CURRENT_DESKTOP': 'KDE'}, cursor._X11)):
            with mock.patch.object(cursor.ctypes.util, 'find_library', lambda name: name):
                self.assertIsInstance(self.hider(env).backend, expected, env)
        self.assertIsNone(self.hider({**wayland, 'XDG_CURRENT_DESKTOP': 'COSMIC'}).backend)

    def test_kde_effect_on_and_given_back(self):
        hider = self.hider({'WAYLAND_DISPLAY': 'w', 'XDG_CURRENT_DESKTOP': 'KDE'})
        hider.start(3)
        self.assertTrue(any(c[0] == 'kwriteconfig6' and c[-1] == '3' for c in self.calls))
        self.assertTrue(any('loadEffect' in c for c in self.calls))
        self.calls.clear()
        hider.close()
        self.assertEqual(sum('--delete' in c for c in self.calls), 2)
        self.assertTrue(any('unloadEffect' in c for c in self.calls))
        self.assertFalse(hider.saved.exists())

    def test_sway_and_hyprland(self):
        for env, on, off in (({'SWAYSOCK': '/s'}, '3000', '0'),
                             ({'HYPRLAND_INSTANCE_SIGNATURE': 'x'}, '3', '0.0')):
            hider = self.hider({'WAYLAND_DISPLAY': 'w', **env})
            hider.start(3)
            self.assertEqual(self.calls[-1][-1], on)
            hider.close()
            self.assertEqual(self.calls[-1][-1], off)

    def test_zero_leaves_the_desktop_alone(self):
        self.hider({'WAYLAND_DISPLAY': 'w', 'SWAYSOCK': '/s'}).start(0)
        self.assertEqual(self.calls, [])


if __name__ == '__main__':
    unittest.main()
