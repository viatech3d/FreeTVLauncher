import os
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

from modules import kiosk


class KioskTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir = Path(tmp.name)
        patch = mock.patch.object(kiosk, 'runtime_dir', lambda: self.dir)
        patch.start()
        self.addCleanup(patch.stop)

    def test_asking_and_stopping(self):
        kiosk.ask(True)
        self.assertTrue(kiosk.request_file().exists())
        kiosk.ask(False)
        kiosk.ask(False)
        self.assertFalse(kiosk.request_file().exists())

    def test_available_while_the_service_says_so(self):
        status = self.dir / 'freetvlauncher-keylock-status'
        self.assertFalse(kiosk.available())
        status.write_text('ok\n')
        self.assertTrue(kiosk.available())
        os.utime(status, (time.time() - 300,) * 2)
        self.assertFalse(kiosk.available())
        status.write_text('no-uinput\n')
        self.assertFalse(kiosk.available())


class CornersTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir = Path(tmp.name)
        self.config = {('Effect-overview', 'BorderActivate'): '7'}
        patch = mock.patch.object(kiosk.ScreenCorners, 'tools', staticmethod(lambda: ('read', 'write')))
        patch.start()
        self.addCleanup(patch.stop)

    def run_command(self, command):
        if command[0] == 'busctl':
            return ''
        key = command[4], command[6]
        if command[0] == 'read':
            return self.config.get(key, '')
        if command[7] == '--delete':
            self.config.pop(key, None)
        else:
            self.config[key] = command[7]
        return ''

    def test_off_and_back_as_they_were(self):
        before = dict(self.config)
        corners = kiosk.ScreenCorners(self.dir, self.run_command)
        corners.set(True)
        self.assertEqual(self.config[('Effect-overview', 'BorderActivate')], '9')
        corners.set(False)
        self.assertEqual(self.config, before)

    def test_put_back_after_the_launcher_died(self):
        before = dict(self.config)
        kiosk.ScreenCorners(self.dir, self.run_command).set(True)
        again = kiosk.ScreenCorners(self.dir, self.run_command)
        again.set(True)             # must not take its own values for the user's
        again.set(False)
        self.assertEqual(self.config, before)


if __name__ == '__main__':
    unittest.main()
