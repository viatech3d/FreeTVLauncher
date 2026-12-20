import unittest
from types import SimpleNamespace
from unittest import mock

from modules.atv import system_settings as sysset


def device(mac, paired=False):
    return {'mac': mac, 'name': mac, 'paired': paired, 'connected': paired, 'icon': 'bluetooth', 'battery': None}


class BluetoothListTest(unittest.TestCase):
    """The list changes by itself while one is being chosen."""

    def setUp(self):
        self.B = sysset.Bluetooth
        for name, value in {'_seen': [], '_wanted': None, 'busy': {}, 'loaded': True, 'scanning': False,
                            'reload': lambda then=None: None, 'stop_scan': lambda: None}.items():
            p = mock.patch.object(self.B, name, value)
            p.start()
            self.addCleanup(p.stop)
        self.show('TV', 'WATCH', 'REMOTE', 'LAMP')
        self.launcher = SimpleNamespace(toast=mock.Mock(), panel=SimpleNamespace(is_open=False, stack=[]))
        self.page = sysset.bluetooth_page(self.launcher)

    def show(self, *macs, paired=()):
        devices = self.B.keep_order([device(m, m in paired) for m in macs])
        p = mock.patch.object(self.B, 'state', {'adapter': True, 'powered': True, 'devices': devices})
        p.start()
        self.addCleanup(p.stop)

    def focus(self, key):
        self.page.idx = next(i for i, it in enumerate(self.page.items) if it.key == key)

    def focused(self):
        return self.page.items[self.page.idx].key

    def test_the_focus_stays_on_the_device_when_others_go(self):
        self.focus('REMOTE')
        self.show('REMOTE', 'LAMP')
        self.page.refresh()
        self.assertEqual(self.focused(), 'REMOTE')

    def test_it_follows_the_device_once_paired(self):
        self.focus('REMOTE')
        self.show('TV', 'REMOTE', paired=('REMOTE',))
        self.page.refresh()
        self.assertEqual(self.focused(), 'REMOTE')

    def test_a_device_that_goes_leaves_the_focus_on_scan(self):
        self.focus('REMOTE')
        self.show('TV', 'WATCH', 'LAMP')
        self.page.refresh()
        self.assertEqual(self.focused(), 'scan')

    def test_new_devices_go_last(self):
        self.show('A', 'TV', 'WATCH', 'REMOTE', 'LAMP')
        self.assertEqual([d['mac'] for d in self.B.state['devices']], ['TV', 'WATCH', 'REMOTE', 'LAMP', 'A'])


class PairingTest(unittest.TestCase):
    def run_act(self, outputs, **kwargs):
        """Runs the steps against a fake bluetoothctl; the result and the commands run."""
        B, commands, result = sysset.Bluetooth, [], []

        def popen(cmd, **_):
            commands.append([c for c in cmd if c in ('scan', 'pair', 'connect')][0])
            out = [] if 'scan' in cmd else [outputs.pop(0)]
            return SimpleNamespace(stdout=out, poll=lambda: 0, wait=lambda timeout=None: 0, terminate=lambda: None)
        launcher = SimpleNamespace(toast=lambda text, *_: result.append(text), panel=SimpleNamespace(is_open=False, stack=[]))
        with mock.patch.object(sysset.subprocess, 'Popen', popen), mock.patch.object(sysset.time, 'sleep'), \
                mock.patch.object(sysset, '_bg', lambda work, done: done(work())), \
                mock.patch.object(B, 'reload', lambda then=None: None):
            B.act(launcher, None, 'REMOTE', 'Remote', '', [(['pair', 'REMOTE'], 30, 'Pairing successful')],
                  'ok', 'failed', **kwargs)
        return result, commands

    def test_a_failed_pairing_is_tried_again(self):
        result, commands = self.run_act(['Failed to pair: x', 'Pairing successful'], discover=True)
        self.assertEqual((result, commands), (['ok'], ['scan', 'pair', 'pair']))

    def test_other_actions_fail_at_once(self):
        result, commands = self.run_act(['Failed to connect: x'])
        self.assertEqual((result, commands), (['failed'], ['pair']))


if __name__ == '__main__':
    unittest.main()
