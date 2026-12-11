import os
import subprocess
import sys
import unittest
from pathlib import Path

APP_DIR = Path(__file__).resolve().parent.parent


class OverlayProcessTest(unittest.TestCase):
    def test_takes_levels_and_quits_with_the_launcher(self):
        env = {**os.environ, 'QT_QPA_PLATFORM': 'offscreen'}
        done = subprocess.run([sys.executable, '-m', 'modules.atv.osd_overlay'], cwd=APP_DIR, env=env,
                              input='40 0\n45 1\n', capture_output=True, text=True, timeout=20)
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertNotIn('Traceback', done.stderr)
