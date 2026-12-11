import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from modules.keyboard import request

APP_DIR = Path(__file__).resolve().parent.parent
# a keyboard that only waits for one request
WAITING = '''
import os, select
from modules.keyboard import request
fd = request.listen()
print('ready', flush=True)
print('asked' if select.select([fd], [], [], 10)[0] else 'nothing', flush=True)
'''


class RequestTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        env = mock.patch.dict(os.environ, {'XDG_RUNTIME_DIR': tmp.name})
        env.start()
        self.addCleanup(env.stop)

    def test_reaches_the_running_keyboard(self):
        with subprocess.Popen([sys.executable, '-c', WAITING], cwd=APP_DIR, stdout=subprocess.PIPE,
                              text=True) as keyboard:
            self.assertEqual(keyboard.stdout.readline(), 'ready\n')
            self.assertTrue(request.send())
            self.assertEqual(keyboard.stdout.readline(), 'asked\n')

    def test_without_a_keyboard(self):
        self.assertFalse(request.send())
        request.pid_file().write_text(str(os.getpid()))     # another program
        self.assertFalse(request.send())
