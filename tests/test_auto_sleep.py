import importlib.util
import os
import subprocess
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

from PyQt6.QtCore import QCoreApplication

from modules import auto_sleep, desktop_settings

LISTENER = Path(__file__).resolve().parent.parent / 'system' / 'bin' / 'freetvlauncher-home-listener.py'
spec = importlib.util.spec_from_file_location('listener', LISTENER)
listener = importlib.util.module_from_spec(spec)
spec.loader.exec_module(listener)

STREAMS = '''Sink Input #1
\tCorked: no
\t\tapplication.process.id = "100"
Sink Input #2
\tCorked: yes
\t\tapplication.process.id = "200"
'''


class _Runtime(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = Path(tmp.name)
        env = mock.patch.dict(os.environ, {'XDG_RUNTIME_DIR': tmp.name, 'XDG_CURRENT_DESKTOP': ''})
        env.start()
        self.addCleanup(env.stop)


class ListenerTest(_Runtime):
    def test_the_launcher_reads_what_the_service_writes(self):
        listener.Activity().seen()
        self.assertAlmostEqual(auto_sleep.last_input(), time.monotonic(), delta=2)

    def test_a_stopped_service_is_not_trusted(self):
        listener.Activity().flush()
        old = time.time() - auto_sleep.STALE_S - 1
        os.utime(auto_sleep.activity_file(), (old, old))
        self.assertIsNone(auto_sleep.last_input())

    def test_a_stick_at_rest_is_not_activity(self):
        axes = listener.Axes(lambda code: (0, -32768, 32767))
        self.assertFalse(listener.is_activity(listener.EV_ABS, 0, 900, axes))
        self.assertTrue(listener.is_activity(listener.EV_ABS, 0, 20000, axes))
        self.assertFalse(listener.is_activity(listener.EV_ABS, 0, 20500, axes))

    def test_keys_mouse_and_hat_are_activity(self):
        axes = listener.Axes(lambda code: (0, -1, 1))
        self.assertTrue(listener.is_activity(listener.EV_KEY, 30, 1, axes))
        self.assertTrue(listener.is_activity(listener.EV_REL, 0, -2, axes))
        self.assertTrue(listener.is_activity(listener.EV_ABS, 16, 1, axes))
        self.assertFalse(listener.is_activity(0, 0, 0, axes))


class SignalsTest(unittest.TestCase):
    def test_paused_and_ignored_streams_are_silence(self):
        with mock.patch.object(auto_sleep, '_run', return_value=STREAMS):
            with mock.patch.object(auto_sleep, '_silent', return_value=False):
                self.assertTrue(auto_sleep.sound_playing())
                self.assertFalse(auto_sleep.sound_playing({100}))
            with mock.patch.object(auto_sleep, '_silent', return_value=True) as silent:
                self.assertFalse(auto_sleep.sound_playing())
                silent.assert_called_once_with('1')
        with mock.patch.object(auto_sleep, '_run', return_value=STREAMS.replace('Corked: no', 'Corked: no\n\tMute: yes')):
            self.assertTrue(auto_sleep.sound_playing())

    def listen(self, script):
        with tempfile.TemporaryDirectory() as tmp:
            fake = Path(tmp, 'parec')
            fake.write_text('#!/bin/sh\n' + script)
            fake.chmod(0o755)
            with mock.patch.dict(os.environ, {'PATH': f'{tmp}:{os.environ["PATH"]}'}):
                return auto_sleep._silent('7')

    def test_silence_is_told_from_sound(self):
        self.assertTrue(self.listen('exec cat /dev/zero'))
        self.assertFalse(self.listen('exec yes'))
        with mock.patch.object(auto_sleep, 'LISTEN_S', 0.1):
            self.assertTrue(self.listen('exec sleep 5'))    # open, and nothing is sent
        self.assertFalse(self.listen('exit 1'))             # cannot be told
        with mock.patch.dict(os.environ, {'PATH': '/nowhere'}):
            self.assertFalse(auto_sleep._silent('7'))

    def test_unknown_sound_counts_as_playing(self):
        with mock.patch.object(auto_sleep, '_run', side_effect=subprocess.TimeoutExpired('pactl', 3)):
            self.assertTrue(auto_sleep.sound_playing())

    def test_without_a_sound_server_the_kernel_is_asked(self):
        with tempfile.TemporaryDirectory() as tmp:
            sub = Path(tmp, 'card0', 'pcm0p', 'sub0')
            sub.mkdir(parents=True)
            (sub / 'status').write_text('closed\n')
            self.assertFalse(auto_sleep._alsa_playing(tmp))
            (sub / 'status').write_text('state: RUNNING\n')
            self.assertTrue(auto_sleep._alsa_playing(tmp))

    def test_an_app_asking_to_stay_awake_counts(self):
        for method, reply in (('HasInhibit', [True]), ('HasInhibition', [True]), ('IsInhibited', [True])):
            with mock.patch.object(auto_sleep, '_bus', lambda *a: reply if method in a else None):
                self.assertTrue(auto_sleep.desktop_inhibited(), method)
        with mock.patch.object(auto_sleep, '_bus', return_value=None):
            self.assertFalse(auto_sleep.desktop_inhibited())

    def test_only_blocking_sleep_inhibitors_count(self):
        def reply(what, mode):
            return [[[what, 'who', 'why', mode, 1000, 5]]]

        for what, mode, expected in (('sleep', 'block', True), ('idle:shutdown', 'block', True),
                                     ('sleep', 'delay', False), ('handle-suspend-key', 'block', False)):
            with mock.patch.object(auto_sleep, '_bus', return_value=reply(what, mode)):
                self.assertEqual(auto_sleep.inhibited(), expected, (what, mode))


class AutoSleepTest(_Runtime):
    @classmethod
    def setUpClass(cls):
        cls.app = QCoreApplication.instance() or QCoreApplication([])

    def make(self, idle, working=False, saver=0):
        self.slept, self.saved = [], []
        sleeper = auto_sleep.AutoSleep(None, self.tmp, lambda: self.slept.append(1), lambda: working, lambda: [],
                                       lambda: saver, lambda: self.saved.append(1))
        self.addCleanup(sleeper.close)
        sleeper.set_minutes(15)
        sleeper.used -= idle
        auto_sleep.activity_file().write_text(str(time.monotonic() - idle))
        return sleeper

    def test_sleeps_once_after_the_time(self):
        sleeper = self.make(16 * 60)
        sleeper._decide(None)
        sleeper._decide(None)
        self.assertEqual(len(self.slept), 1)

    def test_stays_awake(self):
        for idle, reason, working in ((60, None, False), (3600, 'media', False), (3600, None, True)):
            self.make(idle, working)._decide(reason)
            self.assertEqual(self.slept, [], (idle, reason, working))

    def test_off_or_without_service_never_sleeps(self):
        sleeper = self.make(3600)
        sleeper.set_minutes(0)
        sleeper._decide(None)
        sleeper = self.make(3600)
        auto_sleep.activity_file().unlink()
        sleeper._decide(None)
        self.assertEqual(self.slept, [])

    def test_screensaver_first_and_sleep_later(self):
        self.make(6 * 60, saver=5)._decide(None)
        self.assertEqual((self.saved, self.slept), ([1], []))
        self.make(19 * 60, saver=5)._decide(None)
        self.assertEqual(self.slept, [])
        self.make(21 * 60, saver=5)._decide(None)
        self.assertEqual(self.slept, [1])

    def test_no_screensaver_while_something_plays(self):
        self.make(3600, saver=5)._decide('sound')
        self.assertEqual((self.saved, self.slept), ([], []))

    def test_counts_from_zero_after_resuming(self):
        sleeper = self.make(3600)
        sleeper.minutes = 0
        seen = []
        sleeper.resumed.connect(lambda: seen.append(1))
        sleeper._asleep -= 100
        sleeper.tick()
        self.assertEqual(seen, [1])
        self.assertLess(sleeper.idle_seconds(), 5)


class DesktopFollowsServiceTest(AutoSleepTest):
    def test_desktop_sleep_stays_without_the_service(self):
        sleeper = auto_sleep.AutoSleep(None, self.tmp, lambda: None, lambda: False, lambda: [])
        self.addCleanup(sleeper.close)
        sleeper.desktop = mock.Mock()
        sleeper.set_minutes(30)
        sleeper.desktop.disable.assert_not_called()
        auto_sleep.activity_file().write_text(str(time.monotonic()))
        sleeper.tick()
        sleeper.desktop.disable.assert_called_once()
        sleeper.set_minutes(0)
        sleeper.desktop.restore.assert_called_once()


class DesktopSleepTest(_Runtime):
    def test_turned_off_and_given_back(self):
        values = {'a': '1', 'b': ''}

        class Fake:
            def read(self):
                return dict(values)

            def disable(self, old):
                values.update(dict.fromkeys(old, '0'))

            def restore(self, old):
                values.update(old)

        desktop = auto_sleep.DesktopSleep(self.tmp)
        desktop.backend = Fake()
        desktop.disable()
        desktop.disable()                       # keeps the original values
        self.assertEqual(values, {'a': '0', 'b': '0'})
        desktop.restore()
        self.assertEqual(values, {'a': '1', 'b': ''})
        self.assertFalse(desktop.saved.exists())


class DesktopLockTest(_Runtime):
    def plasma(self):
        store = self.tmp / 'values'
        store.mkdir()
        # a value is filed under its file's groups and key, but the screen lock's under the key
        parse = ('while [ $# -gt 0 ]; do case "$1" in --file) f=$2; shift 2;; --group) g="$g$2."; shift 2;; '
                 '--key) k=$2; shift 2;; *) v=$1; shift;; esac; done; [ "$f" = kscreenlockerrc ] || k="$g$k"; ')
        for name, body in (('kreadconfig6', parse + f'cat "{store}/$k" 2>/dev/null; true'),
                           ('kwriteconfig6', parse + f'if [ "$v" = --delete ]; then rm -f "{store}/$k"; else echo "$v" > "{store}/$k"; fi'),
                           ('busctl', f'echo "$@" >> "{self.tmp}/calls"')):
            f = self.tmp / name
            f.write_text('#!/bin/sh\n' + body + '\n')
            f.chmod(0o755)
        env = mock.patch.dict(os.environ, {'XDG_CURRENT_DESKTOP': 'KDE', 'KDE_SESSION_VERSION': '6',
                                           'PATH': f'{self.tmp}:{os.environ["PATH"]}'})
        env.start()
        self.addCleanup(env.stop)
        return store

    def test_never_asks_for_a_password_while_the_launcher_runs(self):
        store = self.plasma()
        (store / 'LockOnResume').write_text('true\n')
        sleeper = auto_sleep.AutoSleep(None, self.tmp, lambda: None, lambda: False, lambda: [])
        for key in ('Autolock', 'LockOnResume'):        # without the input service, and with auto sleep off
            self.assertEqual((store / key).read_text(), 'false\n')
        self.assertIn('org.kde.screensaver configure', (self.tmp / 'calls').read_text())
        sleeper.close()
        self.assertEqual([(f.name, f.read_text()) for f in store.iterdir()], [('LockOnResume', 'true\n')])

    def test_the_power_button_suspends_while_the_launcher_runs(self):
        store = self.plasma()
        mains = store / 'AC.SuspendAndShutdown.PowerButtonAction'
        mains.write_text('16\n')                       # the logout screen, the user's own
        sleeper = auto_sleep.AutoSleep(None, self.tmp, lambda: None, lambda: False, lambda: [])
        for profile in ('AC', 'Battery', 'LowBattery'):
            self.assertEqual((store / f'{profile}.SuspendAndShutdown.PowerButtonAction').read_text(), '1\n')
        sleeper.close()
        self.assertEqual([(f.name, f.read_text()) for f in store.iterdir()], [(mains.name, '16\n')])

    def test_gnome_keys_of_other_versions_are_left_out(self):
        with mock.patch.object(desktop_settings, 'attempt', return_value='idle-activation-enabled\nlock-enabled\n'), \
                mock.patch.object(desktop_settings.shutil, 'which', return_value='/usr/bin/gsettings'), \
                mock.patch.object(desktop_settings, 'run', return_value='true\n') as run, \
                mock.patch.dict(os.environ, {'XDG_CURRENT_DESKTOP': 'ubuntu:GNOME'}):
            auto_sleep.DesktopLock(self.tmp).disable()
        self.assertEqual([c.args[1:] for c in run.call_args_list],
                         [('get', 'org.gnome.desktop.screensaver', 'lock-enabled'),
                          ('set', 'org.gnome.desktop.screensaver', 'lock-enabled', 'false')])


if __name__ == '__main__':
    unittest.main()
