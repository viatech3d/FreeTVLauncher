import types
import unittest
import xml.etree.ElementTree as ET
from unittest import mock

from modules.cast import dial
from modules.cast.server import Request

CODE = '3f0ca8b0-eb74-4916-a6fb-fa32e415d30a'


class LaunchTest(unittest.TestCase):
    def test_what_a_phone_sends(self):
        self.assertEqual(dial.parse_launch(f'pairingCode={CODE}&theme=cl&v=aqz-KE-bpKQ&t=12.5'.encode()),
                         {'pairingCode': CODE, 'theme': 'cl', 'v': 'aqz-KE-bpKQ', 't': '12.5'})

    def test_nothing_for_the_shell_gets_through(self):
        for bad in ("';rm -rf ~'", '$(id)', '`id`', 'a b', 'a%0Ab', 'a"b', '%24%28id%29', 'a|b', 'a%00', 'a\n'):
            with mock.patch('builtins.print'):
                self.assertEqual(dial.parse_launch(f'pairingCode={bad}'.encode()), {}, bad)

    def test_unknown_parameters_are_dropped(self):
        with mock.patch('builtins.print'):
            self.assertEqual(dial.parse_launch(b'loader=http%3A%2F%2Fevil&v=abc'), {'v': 'abc'})

    def test_not_a_form(self):
        with mock.patch('builtins.print'):
            for body in (b'', b'\xff\xfe', b'&'.join([b'a=b'] * 100)):
                self.assertEqual(dial.parse_launch(body), {})

    def test_link(self):
        self.assertEqual(dial.link({'pairingCode': 'a'}), 'theme=cl&pairingCode=a')
        self.assertEqual(dial.link({'v': 'x'}), 'v=x')
        self.assertEqual(dial.link({}), '')


class DialTest(unittest.TestCase):
    def setUp(self):
        self.state = types.SimpleNamespace(name='Salón & <TV>', playing=False, accepting=True)
        self.launch, self.close = mock.Mock(), mock.Mock()
        self.dial = dial.Dial(self.state, CODE, self.launch, self.close)

    def ask(self, method, path, body=b''):
        return self.dial.handle(Request(method, path, {}, body, base='http://192.168.1.2:48010'))

    def test_description(self):
        answer = self.ask('GET', '/dd.xml')
        self.assertEqual(answer.headers['Application-URL'], 'http://192.168.1.2:48010/apps')
        names = [e.text for e in ET.fromstring(answer.body).iter() if e.tag.endswith('friendlyName')]
        self.assertEqual(names, ['Salón & <TV>'])

    def test_state(self):
        self.assertIn(b'<state>stopped</state>', self.ask('GET', '/apps/YouTube').body)
        self.state.playing = True
        self.assertIn(b'<state>running</state>', self.ask('GET', '/apps/YouTube').body)

    def test_launch(self):
        answer = self.ask('POST', '/apps/YouTube', b'v=abc')
        self.assertEqual((answer.status, answer.headers['LOCATION']),
                         (201, 'http://192.168.1.2:48010/apps/YouTube/run'))
        self.launch.assert_called_once_with({'v': 'abc'})

    def test_not_now(self):
        self.state.accepting = False
        self.assertEqual(self.ask('POST', '/apps/YouTube', b'v=abc').status, 503)
        self.launch.assert_not_called()

    def test_stop(self):
        self.assertEqual(self.ask('DELETE', '/apps/YouTube/run').status, 404)
        self.close.assert_not_called()
        self.state.playing = True
        self.assertEqual(self.ask('DELETE', '/apps/YouTube/run').status, 200)
        self.close.assert_called_once()

    def test_other_apps(self):
        self.assertIsNone(self.ask('GET', '/apps/Netflix'))
        self.assertIsNone(self.ask('POST', '/apps/Netflix'))


if __name__ == '__main__':
    unittest.main()
