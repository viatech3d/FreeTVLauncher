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


class PasswordPromptTest(unittest.TestCase):
    def running(self, *names):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        for pid, name in enumerate(names, 100):
            folder = Path(tmp.name) / str(pid)
            folder.mkdir()
            (folder / 'comm').write_text(name + '\n')
        return kiosk.password_prompt(tmp.name)

    def test_asked_for(self):
        for name in ('pkexec', 'polkit-agent-he', 'ksshaskpass', 'pinentry-qt'):
            self.assertTrue(self.running('bash', name), name)

    def test_what_is_always_running_does_not_count(self):
        self.assertFalse(self.running('polkitd', 'polkit-kde-auth', 'kdesud', 'bash'))
        self.assertFalse(self.running())


class AskingTest(unittest.TestCase):
    def test_the_answer_is_kept_for_a_moment(self):
        with mock.patch.object(kiosk, '_asked', (-1.0, False)), \
                mock.patch.object(kiosk, 'password_prompt', side_effect=[True, False]) as look, \
                mock.patch.object(kiosk.time, 'monotonic', side_effect=[10.0, 10.1, 11.0]):
            self.assertEqual([kiosk.asking() for _ in range(3)], [True, True, False])
            self.assertEqual(look.call_count, 2)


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
