"""Closing an app asks the app itself, never what holds it."""
import signal
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

from modules import running

# saves when asked to close, slowly, as a browser does
APP = '''import signal, sys, time
def save(*_):
    time.sleep(0.3)
    open(sys.argv[1], 'w').write('saved')
    sys.exit(0)
signal.signal(signal.SIGTERM, save)
open(sys.argv[1] + '.up', 'w')
time.sleep(30)
'''


class CloseGentlyTest(unittest.TestCase):
    def test_the_shell_around_the_app_is_left_alone(self):
        tmp = Path(tempfile.mkdtemp())
        (tmp / 'app.py').write_text(APP)
        out = tmp / 'out'
        proc = subprocess.Popen(f'{sys.executable} {tmp / "app.py"} {out}; echo $? > {tmp / "status"}', shell=True,
                                start_new_session=True)
        self.addCleanup(proc.kill)
        for _ in range(100):
            if Path(f'{out}.up').exists():
                break
            time.sleep(0.05)
        force = running.terminate(proc.pid, {'path': 'app'})
        proc.wait(5)
        force()
        self.assertEqual(out.read_text(), 'saved')
        self.assertNotEqual(proc.returncode, -signal.SIGTERM)       # the shell ended on its own

    def test_force_kills_what_does_not_listen(self):
        code = 'import signal,time; signal.signal(signal.SIGTERM, signal.SIG_IGN); print(flush=True); time.sleep(30)'
        proc = subprocess.Popen([sys.executable, '-c', code], stdout=subprocess.PIPE, start_new_session=True)
        self.addCleanup(proc.stdout.close)
        proc.stdout.readline()
        running.terminate(proc.pid, {'path': 'app'})()
        self.assertEqual(proc.wait(5), -signal.SIGKILL)


if __name__ == '__main__':
    unittest.main()
