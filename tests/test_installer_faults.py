import configparser
import fcntl
import os
import shlex
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


class InstallerTest(unittest.TestCase):
    """install.sh in a copy of the app, with made up commands that note how they are called."""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = Path(tmp.name)
        self.bin, self.log = self.tmp / 'bin', self.tmp / 'log'
        self.bin.mkdir()
        self.log.touch()
        for name in ('systemctl', 'flatpak', 'pkill', 'pactl', 'dnf', 'sudo', 'apt-get'):
            self.command(name)
        self.command('ldconfig', 'echo libmpv.so.2 libxcb-cursor.so.0')
        # what root would run, kept
        self.command('pkexec', f'cp "$2" "{self.tmp}/root.sh"')

    def command(self, name, body=''):
        path = self.bin / name
        path.write_text(f'#!/bin/bash\necho "{name} $*" >> "{self.log}"\n{body}\n')
        path.chmod(0o755)

    def make_app(self, name='app', home='home'):
        self.app, self.home = self.tmp / name, self.tmp / home
        self.app.mkdir()
        self.home.mkdir()
        for folder in ('scripts', 'system'):
            shutil.copytree(ROOT / folder, self.app / folder)
        shutil.copy(ROOT / 'version.json', self.app)
        (self.app / 'requirements.txt').touch()
        python = self.app / 'venv' / 'bin' / 'python'
        python.parent.mkdir(parents=True)
        python.write_text('#!/bin/sh\nexit 0\n')
        python.chmod(0o755)

    def install(self, *args, **env):
        env = dict(os.environ, HOME=str(self.home), PATH=f'{self.bin}:{os.environ["PATH"]}', **env)
        for name in ('XDG_CONFIG_HOME', 'XDG_DATA_HOME'):
            env.pop(name, None)
        return subprocess.run(['bash', str(self.app / 'scripts' / 'install.sh'), *args], capture_output=True,
                              text=True, env=env, stdin=subprocess.DEVNULL, timeout=60)

    def unit(self):
        return (self.home / '.config/systemd/user/freetvlauncher.service').read_text()

    def test_odd_folder_names(self):
        for i, name in enumerate(('my app', 'Music & TV', "Ana's | TV", 'a\\b')):
            with self.subTest(name=name):
                self.make_app(name, f'home {i} & co')
                r = self.install('--kiosk')
                self.assertEqual(r.returncode, 0, r.stderr)
                self.assertIn(f'WorkingDirectory={self.app}\n', self.unit())
                desktop = (self.home / '.local/share/applications/freetvlauncher.desktop').read_text()
                self.assertIn(f'Exec="{self.app}/scripts/launcher.sh"', desktop)

    def test_percent_in_a_unit(self):
        self.make_app('100% TV')
        self.assertEqual(self.install('--kiosk').returncode, 0)
        self.assertIn('100%% TV\n', self.unit())
        self.assertIn('/100% TV/', (self.home / '.local/share/applications/freetvlauncher.desktop').read_text())

    def test_root_script_with_a_quote_in_the_names(self):
        self.make_app("Ana's TV", "ana's home")
        r = self.install('--system')
        self.assertEqual(r.returncode, 0, r.stderr)
        script = (self.tmp / 'root.sh').read_text()
        self.assertEqual(subprocess.run(['sh', '-n'], input=script, text=True).returncode, 0)
        updates = [line for line in script.splitlines() if line.startswith('APPDIR=')]
        self.assertTrue(updates)
        words = shlex.split(updates[0])
        self.assertEqual(words[0], f'APPDIR={self.app}')
        self.assertEqual(words[2], f'TARGET_HOME={self.home}')

    def test_root_script_makes_the_folders_it_writes_to(self):
        """Old polkit has no rules.d: it stopped there, before the services were on."""
        self.make_app()
        self.assertEqual(self.install('--system').returncode, 0)
        lines = (self.tmp / 'root.sh').read_text().splitlines()
        made = next(i for i, line in enumerate(lines) if line.startswith('mkdir -p'))
        first = next(i for i, line in enumerate(lines) if 'rules.d/' in line and line.startswith('install'))
        self.assertLess(made, first)
        for folder in ('/etc/polkit-1/rules.d', '/etc/udev/rules.d', '/etc/modules-load.d'):
            self.assertIn(folder, lines[made])

    def test_a_broken_repository(self):
        self.make_app()
        (self.bin / 'ldconfig').write_text('#!/bin/sh\n')
        self.command('sudo', '[ "$2" != update ]')
        r = self.install()
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn('sudo apt-get install -y libmpv2', self.log.read_text())

    def test_one_at_a_time(self):
        self.make_app()
        fd = os.open(self.app, os.O_RDONLY)
        self.addCleanup(os.close, fd)
        fcntl.flock(fd, fcntl.LOCK_EX)
        r = self.install('--kiosk')
        self.assertEqual(r.returncode, 1)
        self.assertIn('another installation', r.stderr)
        self.assertEqual(self.log.read_text(), '')

    def test_the_lock_of_the_updater(self):
        self.make_app()
        fd = os.open(self.app, os.O_RDONLY)
        self.addCleanup(os.close, fd)
        fcntl.flock(fd, fcntl.LOCK_EX)
        env = dict(os.environ, HOME=str(self.home), PATH=f'{self.bin}:{os.environ["PATH"]}',
                   FREETVLAUNCHER_LOCK=str(fd))
        r = subprocess.run(['bash', str(self.app / 'scripts' / 'install.sh')], capture_output=True, text=True,
                           env=env, stdin=subprocess.DEVNULL, timeout=60, pass_fds=(fd,))
        self.assertEqual(r.returncode, 0, r.stderr)

    def test_the_lock_ends_with_it(self):
        """Something flatpak left running must not block the next update."""
        self.make_app()
        self.command('flatpak', 'sleep 20 >/dev/null 2>&1 &\necho $! >> "' + str(self.tmp / 'pid') + '"')
        self.addCleanup(lambda: [os.kill(int(p), 9) for p in (self.tmp / 'pid').read_text().split()])
        self.assertEqual(self.install().returncode, 0)
        r = self.install()
        self.assertEqual(r.returncode, 0, r.stderr)

    def test_a_finished_update_is_not_undone(self):
        self.make_app()
        state = self.app / '.update'
        (state / 'old').mkdir(parents=True)
        (state / 'added').touch()
        (state / 'ready').touch()
        shutil.copy(self.app / 'version.json', state / 'new-version.json')
        fd = os.open(self.app, os.O_RDONLY)
        self.addCleanup(os.close, fd)
        r = subprocess.run(['bash', str(self.app / 'scripts' / 'install.sh')], capture_output=True, text=True,
                           env=dict(os.environ, HOME=str(self.home), PATH=f'{self.bin}:{os.environ["PATH"]}',
                                    FREETVLAUNCHER_LOCK=str(fd)),
                           stdin=subprocess.DEVNULL, timeout=60, pass_fds=(fd,))
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertFalse(state.exists())

    def test_play_pause_without_kde(self):
        self.command('busctl', 'case "$*" in *list*) echo "org.mpris.MediaPlayer2.vlc 12 vlc ana :1.5 - - -";'
                               ' echo "org.gnome.Shell 1 x ana :1.1 - - -";; esac')
        subprocess.run(['bash', str(ROOT / 'system/bin/freetvlauncher-mediakey.sh'), 'Next'], check=True,
                       env=dict(os.environ, PATH=f'{self.bin}:{os.environ["PATH"]}'))
        calls = [line for line in self.log.read_text().splitlines() if ' call ' in line]
        self.assertEqual(calls, ['busctl --user call org.mpris.MediaPlayer2.vlc /org/mpris/MediaPlayer2 '
                                 'org.mpris.MediaPlayer2.Player Next'])


class UnitsTest(unittest.TestCase):
    def read(self, name):
        class Many(dict):
            def __setitem__(self, key, value):
                if key in self and isinstance(value, list):
                    value = self[key] + value
                super().__setitem__(key, value)
        unit = configparser.RawConfigParser(strict=False, dict_type=Many)
        unit.optionxform = str
        unit.read(ROOT / 'system' / 'systemd' / name)
        return unit

    def test_time_to_close_the_games(self):
        """Leaving waits some 8 s for the games and a few more for the windows."""
        unit = self.read('user/freetvlauncher.service')
        self.assertGreaterEqual(int(unit['Service']['TimeoutStopSec']), 20)
        self.assertGreater(int(unit['Service']['WatchdogSec']), 60)

    def test_one_that_cannot_start_is_tried_less_often(self):
        """Never given up, as a remote cannot start it, nor kept waiting for long."""
        unit = self.read('user/freetvlauncher.service')
        self.assertEqual(unit['Unit']['StartLimitIntervalSec'], '0')
        service = unit['Service']
        self.assertGreater(int(service['RestartSteps']), 0)
        self.assertGreater(int(service['RestartMaxDelaySec']), int(service['RestartSec']))
        self.assertLessEqual(int(service['RestartMaxDelaySec']), 30)
        # the panels are back before the wait, not when it is stopped by hand only
        self.assertIn('show-panels', service['ExecStopPost'])

    def test_an_interrupted_upgrade_is_finished_first(self):
        text = (ROOT / 'system/systemd/system/freetvlauncher-system-update.service').read_text()
        first = next(line for line in text.splitlines() if line.startswith('ExecStart='))
        self.assertRegex(first, r'^ExecStart=-/usr/bin/dpkg .*--configure -a$')

    def test_a_home_with_spaces(self):
        text = (ROOT / 'system/systemd/system/freetvlauncher-remote-home.service').read_text()
        self.assertIn('"@HOME@/.local/bin/freetvlauncher-home-listener.py"', text)
