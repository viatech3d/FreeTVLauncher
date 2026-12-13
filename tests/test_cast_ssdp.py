import socket
import unittest
from unittest import mock

from modules.cast import ssdp
from modules.cast.dial import TYPES

DEVICE = ssdp.Device('1234', '/dd.xml', TYPES)
SEARCH = 'M-SEARCH * HTTP/1.1\r\nHOST: 239.255.255.250:1900\r\nMan: "ssdp:discover"\r\nMX: 1\r\nST: {}\r\n\r\n'


class MessagesTest(unittest.TestCase):
    def test_searches(self):
        self.assertEqual(ssdp.parse_search(SEARCH.format(TYPES[0]).encode()), TYPES[0])
        for other in (b'', b'\xff\x00', b'NOTIFY * HTTP/1.1\r\nST: x\r\n\r\n', b'M-SEARCH * HTTP/1.1\r\nST: x\r\n\r\n'):
            self.assertIsNone(ssdp.parse_search(other))

    def test_answers_what_it_is(self):
        reply, = ssdp.answers([DEVICE], TYPES[0], 'http://192.168.1.2:48010')
        self.assertIn(b'LOCATION: http://192.168.1.2:48010/dd.xml\r\n', reply)
        self.assertIn(f'USN: uuid:1234::{TYPES[0]}\r\n'.encode(), reply)
        self.assertTrue(reply.endswith(b'\r\n\r\n'))
        self.assertEqual(ssdp.answers([DEVICE], 'urn:other', 'http://x'), [])
        self.assertEqual(len(ssdp.answers([DEVICE], 'ssdp:all', 'http://x')), 4)

    def test_coming_and_going(self):
        self.assertIn(b'NTS: ssdp:alive', ssdp.notices([DEVICE], 'http://x')[0])
        self.assertIn(b'NTS: ssdp:byebye', ssdp.notices([DEVICE], 'http://x', alive=False)[0])

    def test_virtual_networks_are_left_out(self):
        def address(a):
            return [mock.Mock(family=socket.AF_INET, address=a)]
        with mock.patch.object(ssdp.psutil, 'net_if_addrs', return_value={
                'wlan0': address('192.168.1.2'), 'virbr0': address('192.168.122.1'), 'eth0': address('10.0.0.2')}), \
                mock.patch.object(ssdp.psutil, 'net_if_stats', return_value={
                    'wlan0': mock.Mock(isup=True), 'virbr0': mock.Mock(isup=True), 'eth0': mock.Mock(isup=False)}):
            self.assertEqual(ssdp.addresses(), {'192.168.1.2'})


class AnnouncerTest(unittest.TestCase):
    def test_over_the_network(self):
        with mock.patch.object(ssdp, 'addresses', return_value={'127.0.0.1'}), mock.patch.object(ssdp, 'PORT', 0):
            try:
                announcer = ssdp.Announcer([DEVICE], 48010)
            except OSError as e:
                self.skipTest(str(e))
            self.addCleanup(announcer.stop)
            port = announcer._sock.getsockname()[1]
            with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
                s.settimeout(3)
                s.sendto(SEARCH.format('urn:other').encode(), ('127.0.0.1', port))
                s.sendto(SEARCH.format(TYPES[0]).encode(), ('127.0.0.1', port))
                self.assertIn(b'LOCATION: http://127.0.0.1:48010/dd.xml', s.recv(2048))
                s.settimeout(0.3)
                self.assertRaises(TimeoutError, s.recv, 2048)


if __name__ == '__main__':
    unittest.main()
