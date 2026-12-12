import os
import socket
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from modules.atv import services

UNIT = Path(__file__).parents[1] / 'system/systemd/user/freetvlauncher.service'


class WatchdogTest(unittest.TestCase):
    """A launcher held back by the disk is not a hung one."""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir = Path(tmp.name)

    def pressure(self, avg10):
        f = self.dir / 'io'
        f.write_text(f'some avg10={avg10} avg60=0.00 avg300=0.00 total=1\nfull avg10=0.00 avg60=0.00\n')
        return services.disk_busy(f)

    def test_disk_busy(self):
        self.assertTrue(self.pressure('64.20'))
        self.assertFalse(self.pressure('0.40'))
        self.assertFalse(services.disk_busy(self.dir / 'missing'))     # a kernel without it

    def covered(self, busy, stale):
        """Messages sent in the first two rounds of the thread."""
        dog = services.Watchdog.__new__(services.Watchdog)
        sent = []
        with mock.patch.object(services, 'disk_busy', return_value=busy), \
                mock.patch.object(services, 'tell_systemd', sent.append), \
                mock.patch.object(services.time, 'monotonic', return_value=1000), \
                mock.patch.object(services.time, 'sleep', side_effect=[None, None, SystemExit]):
            dog.__dict__['last'] = 1000 - stale
            with self.assertRaises(SystemExit):
                services.Watchdog._cover(dog, 40)
        return sent

    def test_thread_covers_only_a_busy_disk(self):
        self.assertEqual(self.covered(True, 90), ['WATCHDOG=1'] * 2)
        self.assertEqual(self.covered(False, 90), [])       # hung: systemd restarts it
        self.assertEqual(self.covered(True, 10), [])        # the loop is alive

    def test_tell_systemd(self):
        with socket.socket(socket.AF_UNIX, socket.SOCK_DGRAM) as s:
            s.bind(str(self.dir / 'notify'))
            s.settimeout(2)
            with mock.patch.dict(os.environ, NOTIFY_SOCKET=str(self.dir / 'notify')):
                services.tell_systemd('READY=1')
            self.assertEqual(s.recv(64), b'READY=1')

    def test_a_slow_start_is_not_killed(self):
        self.assertIn('\nType=notify\n', UNIT.read_text())


if __name__ == '__main__':
    unittest.main()
