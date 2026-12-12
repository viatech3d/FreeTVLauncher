import os
import re
import subprocess
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
THEME = ROOT / 'system' / 'boot-splash' / 'plymouth'
SPLASH = ROOT / 'system' / 'boot-splash' / 'ksplash' / 'contents' / 'splash' / 'Splash.qml'


class BootSplashTest(unittest.TestCase):
    def test_every_image_is_there_and_has_a_place(self):
        script = (THEME / 'freetvlauncher.script').read_text()
        for name in ('intro', 'off', 'loop'):
            count = int(re.search(rf'{name}_count = (\d+);', script)[1])
            self.assertGreater(count, 0)
            self.assertEqual({f.name for f in THEME.glob(f'{name}-*.png')}, {f'{name}-{i}.png' for i in range(count)})
            if name != 'loop':
                self.assertEqual(len(re.findall(rf'{name}_x\[\d+\] = ', script)), count)
        self.assertTrue((THEME / 'logo.png').exists())
        loops = re.search(r'loop_count = (\d+);', script)[1]
        self.assertIn(f'loopCount: {loops}\n', SPLASH.read_text())

    def run_update(self, boot_code):
        """The update script, with a boot-splash.sh and a runuser that only take note."""
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        app, log = Path(tmp.name) / 'my app', Path(tmp.name) / 'log'
        (app / 'scripts').mkdir(parents=True)
        (app / 'bin').mkdir()
        (app / 'scripts' / 'boot-splash.sh').write_text(
            f'echo "$1 $HOME" >> "{log}"\n[ "$1" != boot ] || exit {boot_code}\n')
        runuser = app / 'bin' / 'runuser'
        runuser.write_text('#!/bin/sh\nshift 3\nexec "$@"\n')
        runuser.chmod(0o755)
        env = dict(os.environ, APPDIR=str(app), TARGET_USER='root', TARGET_HOME='/home/tv', HOME='/root',
                   PATH=f'{app / "bin"}:{os.environ["PATH"]}')
        r = subprocess.run(['bash', str(ROOT / 'system' / 'updates' / '001-boot-splash.sh')], env=env,
                           capture_output=True, text=True)
        return r.returncode, log.read_text().splitlines()

    def test_installs_the_boot_as_root_and_the_desktop_as_the_user(self):
        self.assertEqual(self.run_update(0), (0, ['boot /root', 'desktop /home/tv']))

    def test_the_installer_goes_on_where_it_cannot_be(self):
        self.assertEqual(self.run_update(1), (0, ['boot /root']))


if __name__ == '__main__':
    unittest.main()
