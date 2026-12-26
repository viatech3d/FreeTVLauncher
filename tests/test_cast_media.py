import os
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from PyQt6.QtCore import QEvent, Qt
from PyQt6.QtGui import QKeyEvent
from PyQt6.QtWidgets import QApplication, QWidget

import FreeTVLauncher as main
from FreeTVLauncher import FreeTVLauncher as Launcher
from modules.atv import cast_settings, system_settings, theme
from modules.cast import dlna, firewall
from modules.cast.player import Player

app = QApplication.instance() or QApplication([])
SCRIPT = firewall.SCRIPT


class PlayerTest(unittest.TestCase):
    """Without libmpv: what it is told, and what it tells."""

    def setUp(self):
        self.parent = QWidget()
        self.parent.resize(1280, 720)
        self.player = Player(self.parent, theme.Scale(1280, 720))
        self.mpv = mock.MagicMock(duration=60.0, video_format='h264', media_title='v.mp4')

        def start():
            self.player.mpv = self.mpv
            return True
        self.player._start = start
        self.closed = mock.Mock()
        self.player.closed.connect(self.closed)
        self.player.open('http://x/v.mp4')
        self.player._tick.stop()

    def seen(self, **values):
        self.player._seen.update({k.replace('_', '-'): v for k, v in values.items()})
        self.player._read()

    def key(self, key):
        self.player.keyPressEvent(QKeyEvent(QEvent.Type.KeyPress, key, Qt.KeyboardModifier.NoModifier))

    def test_states(self):
        self.mpv.command.assert_called_with('loadfile', 'http://x/v.mp4', 'replace')
        self.assertEqual((self.player.state, self.player.playing), ('loading', True))
        self.player._on_end(self.player._number, 'loaded')
        self.seen(time_pos=1.0)
        self.assertEqual((self.player.state, self.player.kind, self.player.title, self.player.duration),
                         ('playing', 'video', 'v.mp4', 60.0))
        self.seen(paused_for_cache=True)
        self.assertEqual(self.player.state, 'loading')
        self.seen(paused_for_cache=False, pause=True)
        self.assertEqual((self.player.state, self.player.playing), ('paused', False))

    def test_keys(self):
        self.seen(time_pos=20.0, duration=60.0)
        self.key(Qt.Key.Key_Return)
        self.assertTrue(self.mpv.pause)
        self.key(Qt.Key.Key_Left)
        self.mpv.command.assert_called_with('seek', 10.0, 'absolute')
        for _ in range(9):
            self.key(Qt.Key.Key_Right)
        self.mpv.command.assert_called_with('seek', 59.0, 'absolute')       # never past the end
        self.key(Qt.Key.Key_Escape)
        self.mpv.command.assert_called_with('stop')
        self.closed.assert_called_once()
        self.assertTrue(self.player.isHidden())

    def test_the_end_waits_for_the_next(self):
        failed = mock.Mock()
        self.player.failed.connect(failed)
        self.player._on_end(self.player._number - 1, 'eof')     # of another one
        self.assertEqual(self.player.state, 'loading')
        self.player._on_end(self.player._number, 'eof')
        self.assertEqual(self.player.state, 'stopped')
        self.assertTrue(self.player._leave.isActive())
        self.player.open('http://x/next.mp4')
        self.assertFalse(self.player._leave.isActive())
        failed.assert_not_called()
        with mock.patch('builtins.print'):
            self.player._on_end(self.player._number, 'error')
        failed.assert_called_once()

    def test_a_photo_does_not_keep_the_tv_awake(self):
        self.player.open('http://x/p.jpg', kind='image')
        self.assertFalse(self.player.playing)


class LauncherTest(unittest.TestCase):
    ITEM = {'url': 'http://x', 'title': 't', 'artist': '', 'kind': 'video'}

    def setUp(self):
        self.L = mock.MagicMock(can_cast=True, inputs_enabled=True, desktop_open=False)
        self.L._cast_on_screen.return_value = False
        self.L.player.isVisible.return_value = False
        for patch in (mock.patch.object(main.kiosk, 'password_prompt', return_value=False), mock.patch('builtins.print'),
                      mock.patch.object(main.window, 'bring_back')):
            patch.start()
            self.addCleanup(patch.stop)

    def test_plays(self):
        Launcher.cast_media(self.L, self.ITEM)
        self.L.player.open.assert_called_once_with('http://x', 't', '', 'video')
        self.L._suspend_apps.assert_not_called()

    def test_refused_the_phone_is_told(self):
        self.L.can_cast = False
        Launcher.cast_media(self.L, self.ITEM)
        self.L.player.open.assert_not_called()
        self.L.cast.transport.update.assert_called_once_with(dlna.STOPPED)

    def test_over_an_app(self):
        self.L.inputs_enabled = False
        Launcher.cast_media(self.L, self.ITEM)
        self.L._suspend_apps.assert_called_once()
        self.L._cast_on_screen.return_value = True          # YouTube of a phone: closed
        Launcher.cast_media(self.L, self.ITEM)
        self.L.stop_cast_youtube.assert_called_once()
        self.L._suspend_apps.assert_called_once()

    def test_awake_while_it_plays(self):
        self.L._downloading.return_value = False
        for playing in (True, False):
            self.L.player.playing = playing
            self.assertEqual(Launcher._working(self.L), playing)

    def test_only_what_settings_say(self):
        self.L.config_data = {'cast_uuid': '3f0ca8b0-eb74-4916-a6fb-fa32e415d30a'}
        with mock.patch.object(main, '_bg'):
            Launcher.start_cast(self.L)
            self.L.cast.start.assert_not_called()
            self.L.cast.stop.assert_called_once()
            self.L.config_data['cast_media'] = True
            Launcher.start_cast(self.L)
        self.assertEqual(self.L.cast.start.call_args.args[2], ['media'])
        self.L._cast_retry.start.assert_not_called()

    def test_a_busy_port_is_tried_again(self):
        self.L.config_data = {'cast_youtube': True}
        self.L.cast.start.return_value = False
        with mock.patch.object(main, '_bg'):
            Launcher.start_cast(self.L)
        self.L._cast_retry.start.assert_called_once()


class SettingsTest(unittest.TestCase):
    def setUp(self):
        self.L = mock.MagicMock(config_data={})
        self.L.cast.error, self.L.cast.active = '', False
        self.L.cast_name.return_value = 'Salón'
        self.L.parental_control.is_enabled = False
        patch = mock.patch.object(firewall, 'on', return_value=False)
        self.firewall = patch.start()
        self.addCleanup(patch.stop)
        patch = mock.patch.object(system_settings, '_bg', lambda work, done: done(work()))
        patch.start()
        self.addCleanup(patch.stop)

    def items(self):
        return {i.icon: i for i in cast_settings.cast_page(self.L).items if i.kind != 'note'}

    def test_off_until_asked(self):
        item = self.items()['smart_display']
        self.assertFalse(item.state())
        item.on()
        self.L.set_option.assert_called_once_with('cast_youtube', True)

    def test_the_pin_comes_first(self):
        self.L.parental_control.is_enabled = True
        self.items()['smart_display'].on()
        self.L.set_option.assert_not_called()
        self.L.panel.push.assert_called_once()

    def test_firewall_only_if_there_is_one(self):
        self.L.cast.active = True
        self.assertNotIn('security', self.items())
        self.firewall.return_value = True
        self.assertIn('security', self.items())

    def test_missing_youtube(self):
        self.L.config_data['cast_youtube'] = True
        self.assertNotIn('download', self.items())
        self.L.youtube_app.return_value = None
        self.assertIn('download', self.items())


class FirewallTest(unittest.TestCase):
    def run_script(self, enabled, *args):
        with tempfile.TemporaryDirectory() as tmp:
            log, conf = Path(tmp) / 'log', Path(tmp) / 'ufw.conf'
            conf.write_text(f'ENABLED={enabled}\n')
            for name, body in (('ufw', f'echo "$@" >> {log}'), ('firewall-cmd', 'exit 1')):
                (Path(tmp) / name).write_text(f'#!/bin/sh\n{body}\n')
                (Path(tmp) / name).chmod(0o755)
            done = subprocess.run(['bash', str(SCRIPT), *args], capture_output=True, text=True,
                                  env={'PATH': f'{tmp}:{os.environ["PATH"]}', 'UFW_CONF': str(conf)})
            return done.returncode, log.read_text().splitlines() if log.exists() else []

    def test_only_the_home_network(self):
        code, rules = self.run_script('yes', 'allow')
        self.assertEqual(code, 0)
        self.assertEqual(rules, [f'allow proto tcp from {net} to any port 48010'
                                 for net in ('10.0.0.0/8', '172.16.0.0/12', '192.168.0.0/16')])
        self.assertTrue(all(r.startswith('delete allow') for r in self.run_script('yes', 'remove')[1]))

    def test_untouched_if_off(self):
        self.assertEqual(self.run_script('no', 'allow'), (0, []))
        self.assertEqual(self.run_script('yes')[0], 2)


if __name__ == '__main__':
    unittest.main()
