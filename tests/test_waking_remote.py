import unittest
from unittest import mock

from modules.atv import system_settings as sysset

REMOTE, PHONES = 'AA:AA:AA:AA:AA:AA', 'BB:BB:BB:BB:BB:BB'
INFO = {REMOTE: {'Appearance': '0x0180 (384)', 'Connected': 'no'}, PHONES: {'Connected': 'no'}}


class WakingRemoteTest(unittest.TestCase):
    def setUp(self):
        self.connected = set()
        for name, fake in {'_bt_list': lambda which=None: {m: m for m in INFO if which != 'Connected' or m in self.connected},
                           '_bt_info': lambda mac: {**INFO[mac], 'Connected': 'yes' if mac in self.connected else 'no'}}.items():
            p = mock.patch.object(sysset, name, fake)
            p.start()
            self.addCleanup(p.stop)

    def test_a_remote_still_away_after_waking(self):
        self.assertEqual(sysset.waking_remote(), REMOTE)

    def test_nothing_when_it_is_back_or_there_is_none(self):
        self.connected.add(REMOTE)
        self.assertIsNone(sysset.waking_remote())


class RemoteWakeTest(unittest.TestCase):
    """What the computer sees of a remote after waking: connections that hold or drop."""

    def setUp(self):
        from PyQt6.QtCore import QCoreApplication
        from modules import remote_wake
        self.app = QCoreApplication.instance() or QCoreApplication([])
        self.now = 100.0
        self.said = []
        self.wake = remote_wake.RemoteWake(None, lambda s: self.said.append(s), lambda: self.said.append('ready'),
                                           lambda: self.said.append('back'), clock=lambda: self.now)
        self.wake.paths = ['/org/bluez/hci0/dev_x']         # as if watching

    def attempt(self, holds):
        self.wake.connection(True)
        if holds:
            self.wake._held.stop()
            self.wake._connected()
        else:
            self.wake.connection(False)

    def wait(self, seconds):
        for _ in range(seconds):
            self.now += 1
            if self.wake._tick.isActive():
                self.wake.tick()

    def test_counts_down_says_ready_then_back(self):
        self.now += 2
        self.attempt(holds=False)                   # 2 s after waking
        self.wait(4)
        self.attempt(holds=False)
        self.wait(12)
        self.attempt(holds=True)
        self.assertEqual(self.said, [15, 14, 13, 12, 11, 11, 10, 9, 8, 7, 6, 5, 4, 3, 2, 1, 'ready', 'back'])
        self.assertEqual(self.wake.paths, [])

    def test_pressed_while_waking_the_count_goes_up(self):
        self.attempt(holds=False)
        self.wait(15)
        self.attempt(holds=False)                   # the count is over, yet it failed again
        self.assertEqual(self.said[-3:], [1, 'ready', 3])

    def test_a_remote_back_at_once_says_nothing(self):
        self.attempt(holds=True)
        self.assertEqual(self.said, [])

    def test_a_remote_that_was_not_used_says_nothing(self):
        self.wake.stop()
        self.assertEqual(self.said, [])


if __name__ == '__main__':
    unittest.main()
