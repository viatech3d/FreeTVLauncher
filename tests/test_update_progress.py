import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from modules import update_progress as up


class ProgressTest(unittest.TestCase):
    def test_last_line_wins(self):
        text = ('dlstatus:1:0.0000:Retrieving file 1 of 3\n'
                'dlstatus:3:100:Retrieving file 3 of 3\n'
                'pmstatus:libc6:amd64:12.5000:Unpacking libc6\n'
                'pmerror:foo:50:something\n')
        self.assertEqual(up.parse(text), ('install', 12))
        self.assertEqual(up.parse('dlstatus:2:33.3:x'), ('download', 33))
        self.assertIsNone(up.parse('nothing here'))

    def test_reads_the_end_of_the_file(self):
        with tempfile.TemporaryDirectory() as tmp:
            f = Path(tmp) / 'status'
            f.write_text('pmstatus:a:1:x\n' * 2000 + 'pmstatus:z:99:x\n')
            self.assertEqual(up.read(f), ('install', 99))
            self.assertIsNone(up.read(Path(tmp) / 'missing'))

    def test_time_left(self):
        eta = up.Estimator()
        self.assertIsNone(eta.minutes('install', 0, now=0))
        self.assertIsNone(eta.minutes('install', 5, now=30))
        self.assertEqual(eta.minutes('install', 20, now=120), 8)

    def test_a_new_phase_starts_again(self):
        eta = up.Estimator()
        eta.minutes('download', 0, now=0)
        self.assertIsNone(eta.minutes('install', 50, now=100))

    # captured from flatpak 1.16
    FLATPAK = ('\x1b[?25l\x1b[6n\rInstalling 1/2\u2026 \x1b[2m\u2588\u2588\x1b[22m 100%\x1b[6n'
               '\rInstalling 2/2\u2026 \x1b[2m \x1b[22m          40%  0 bytes/s\x1b[6n')

    def test_flatpak(self):
        self.assertEqual(up.parse_flatpak(self.FLATPAK), 70)
        self.assertEqual(up.parse_flatpak('Updating\u2026 ## 25%'), 25)
        self.assertIsNone(up.parse_flatpak('Looking for matches\u2026'))

    def test_flatpak_keeps_the_languages_of_the_user(self):
        user = {'LANG': 'es_ES.UTF-8', 'LC_TIME': 'fr_FR.UTF-8', 'LANGUAGE': 'ca:es', 'LC_NAME': 'C.UTF-8'}
        with mock.patch.dict(os.environ, user, clear=True):
            env = up.flatpak_env()
        self.assertEqual(env['LC_ALL'], 'C.UTF-8')              # its messages are read in English
        langs = env['LANGUAGE'].split(':')
        self.assertEqual(langs[0], 'en')
        self.assertEqual(set(langs), {'en', 'es', 'fr', 'ca'})

    def test_installer_steps_match_the_script(self):
        script = (Path(__file__).parents[1] / 'scripts' / 'install.sh').read_text()
        for step in up.INSTALL_STEPS:
            self.assertIn(f'echo "{step}"', script)

    def test_job_never_goes_back(self):
        job = up.Job()
        self.assertIsNone(job.minutes())
        job.set(40)
        job.set(10)
        self.assertEqual(job.percent, 40)

    def test_run_reads_as_it_writes(self):
        for terminal in (False, True):
            code = 'import sys; print("Python"); print(sys.stdout.isatty())'
            seen = []
            rc, out = up.run([sys.executable, '-c', code], seen.append, 30, terminal=terminal)
            self.assertEqual(rc, 0)
            self.assertIn(str(terminal), out)
            self.assertTrue(seen)
