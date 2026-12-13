import http.server
import queue
import threading
import types
import unittest
import xml.etree.ElementTree as ET
from unittest import mock
from xml.sax.saxutils import escape

from modules.cast import dlna
from modules.cast.server import Request

URL = 'http://192.168.1.50:8080/v.mp4'
DIDL = ('<DIDL-Lite xmlns="urn:schemas-upnp-org:metadata-1-0/DIDL-Lite/" xmlns:dc="http://purl.org/dc/elements/1.1/" '
        'xmlns:upnp="urn:schemas-upnp-org:metadata-1-0/upnp/"><item id="0"><dc:title>Tú &amp; yo</dc:title>'
        '<dc:creator>Ana</dc:creator><upnp:class>object.item.videoItem.movie</upnp:class></item></DIDL-Lite>')


class _Dlna(unittest.TestCase):
    def setUp(self):
        self.orders = []
        self.transport = dlna.Transport(lambda name, value: self.orders.append((name, value)))
        self.state = types.SimpleNamespace(name='TV', accepting=True)
        self.renderer = dlna.Renderer(self.state, 'abc', self.transport)
        self.addCleanup(self.renderer.close)

    def ask(self, action, service='AVTransport', body=None, **arguments):
        """(status, {argument: value}) or (status, error code)."""
        if body is None:
            inside = ''.join(f'<{k}>{escape(str(v))}</{k}>' for k, v in arguments.items())
            body = ('<?xml version="1.0"?><s:Envelope xmlns:s="http://schemas.xmlsoap.org/soap/envelope/"><s:Body>'
                    f'<u:{action} xmlns:u="{dlna.NS.format(service)}">{inside}</u:{action}></s:Body></s:Envelope>').encode()
        answer = self.renderer.handle(Request('POST', f'/dlna/{service}/control', {
            'soapaction': f'"{dlna.NS.format(service)}#{action}"'}, body))
        root = ET.fromstring(answer.body)
        if answer.status != 200:
            return answer.status, int(next(n.text for n in root.iter() if n.tag.endswith('errorCode')))
        call = next(n for n in root.iter() if n.tag.endswith(action + 'Response'))
        return 200, {n.tag: n.text or '' for n in call}

    def load(self, url=URL, metadata=DIDL):
        return self.ask('SetAVTransportURI', InstanceID=0, CurrentURI=url, CurrentURIMetaData=metadata)

    def play(self):
        self.load()
        self.ask('Play', InstanceID=0, Speed=1)
        self.transport.taken()
        self.transport.update(dlna.PLAYING, 5, 60)


class OrdersTest(_Dlna):
    def test_play(self):
        self.assertEqual(self.load(), (200, {}))
        self.assertEqual(self.orders, [])
        self.assertEqual(self.ask('Play', InstanceID=0, Speed=1), (200, {}))
        self.assertEqual(self.orders, [('load', {'url': URL, 'title': 'Tú & yo', 'artist': 'Ana', 'kind': 'video'})])
        self.assertEqual(self.ask('GetTransportInfo', InstanceID=0)[1]['CurrentTransportState'], 'TRANSITIONING')

    def test_the_one_before_does_not_stop_the_next(self):
        self.play()
        self.load('http://192.168.1.50/next.mp4')           # while playing: at once
        self.assertEqual(self.orders[-1][1]['url'], 'http://192.168.1.50/next.mp4')
        self.transport.update(dlna.STOPPED)
        self.assertEqual(self.transport.state, dlna.LOADING)
        self.transport.taken()
        self.transport.update(dlna.PLAYING)
        self.assertEqual(self.transport.state, dlna.PLAYING)

    def test_position_and_metadata(self):
        self.play()
        _, now = self.ask('GetPositionInfo', InstanceID=0)
        self.assertEqual((now['RelTime'], now['TrackDuration'], now['TrackURI'], now['TrackMetaData']),
                         ('0:00:05', '0:01:00', URL, DIDL))

    def test_pause_seek_and_stop(self):
        self.assertEqual(self.ask('Pause', InstanceID=0), (500, 701))
        self.play()
        self.ask('Pause', InstanceID=0)
        self.transport.update(dlna.PAUSED, 5, 60)
        self.ask('Play', InstanceID=0, Speed=1)             # goes on, does not start again
        self.ask('Seek', InstanceID=0, Unit='REL_TIME', Target='0:00:30.500')
        self.ask('Stop', InstanceID=0)
        self.assertEqual(self.orders[1:], [('pause', True), ('pause', False), ('seek', 30.5), ('stop', None)])
        self.assertEqual(self.ask('Seek', InstanceID=0, Unit='REL_TIME', Target='0:02:00'), (500, 711))
        self.assertEqual(self.ask('Seek', InstanceID=0, Unit='REL_TIME', Target='soon'), (500, 711))
        self.assertEqual(self.ask('Seek', InstanceID=0, Unit='TRACK_NR', Target='1'), (500, 710))

    def test_sound(self):
        self.transport.sound(40, False)
        self.assertEqual(self.ask('GetVolume', 'RenderingControl', InstanceID=0, Channel='Master'),
                         (200, {'CurrentVolume': '40'}))
        self.ask('SetVolume', 'RenderingControl', InstanceID=0, Channel='Master', DesiredVolume=900)
        self.ask('SetMute', 'RenderingControl', InstanceID=0, Channel='Master', DesiredMute=1)
        self.assertEqual(self.orders, [('volume', 100), ('mute', True)])
        self.assertEqual(self.ask('SetVolume', 'RenderingControl', InstanceID=0, Channel='Master', DesiredVolume='-5'),
                         (500, 402))

    def test_every_action_answers_what_it_declares(self):
        self.play()
        given = {'InstanceID': 0, 'Channel': 'Master', 'ConnectionID': 0}
        for service, actions in dlna.ACTIONS.items():
            for name, (wanted, returned) in actions.items():
                if name.startswith(('Get', 'List')):
                    status, values = self.ask(name, service, **{k: given[k] for k, _ in wanted})
                    self.assertEqual((status, list(values)), (200, [k for k, _ in returned]), name)
                self.assertTrue(callable(getattr(self.renderer, name)), name)


class RefusedTest(_Dlna):
    def test_files_of_this_computer(self):
        for url in ('file:///etc/passwd', '/etc/passwd', 'edl://%6%/etc', 'lavfi://testsrc', 'smb://x/y', 'ftp://x/y',
                    'http://', 'http://a b/', 'http://x/\ny', 'http://[', '', 'http://x/' + 'a' * 5000):
            self.assertEqual(self.load(url)[0], 500, url)
        self.assertEqual(self.transport.uri, '')

    def test_xml_that_grows(self):
        bomb = b'<?xml version="1.0"?><!DOCTYPE a [<!ENTITY x "xx">]><a>&x;</a>'
        self.assertEqual(self.ask('Play', body=bomb), (500, 402))
        self.assertEqual(dlna.describe(bomb.decode()), {'title': '', 'artist': '', 'kind': ''})
        self.assertEqual(self.ask('Play', body=bomb.decode().encode('utf-16')), (500, 402))

    def test_wrong_requests(self):
        self.assertEqual(self.ask('Play', body=b'no'), (500, 402))
        self.assertEqual(self.ask('Play'), (500, 402))
        self.assertEqual(self.ask('Play', InstanceID=3), (500, 718))
        self.assertEqual(self.ask('Explode', InstanceID=0), (500, 401))
        self.assertEqual(self.ask('Play', InstanceID=0), (500, 701))        # nothing to play
        self.assertIsNone(self.renderer.handle(Request('GET', '/dlna/Other.xml')))
        self.assertIsNone(self.renderer.handle(Request('GET', '/apps/YouTube')))

    def test_not_now(self):
        self.state.accepting = False
        self.assertEqual(self.load(), (500, 701))


class EventsTest(_Dlna):
    def setUp(self):
        super().setUp()
        got = self.got = queue.Queue()

        class Phone(http.server.BaseHTTPRequestHandler):
            def do_NOTIFY(self):
                got.put((self.headers['SEQ'], self.rfile.read(int(self.headers['Content-Length'])).decode()))
                self.send_response(200)
                self.end_headers()

            def log_message(self, *args):
                pass
        phone = http.server.HTTPServer(('127.0.0.1', 0), Phone)
        threading.Thread(target=phone.serve_forever, daemon=True).start()
        self.addCleanup(phone.server_close)
        self.addCleanup(phone.shutdown)
        self.callback = f'<http://127.0.0.1:{phone.server_address[1]}/cb>'

    def subscribe(self, method='SUBSCRIBE', peer='127.0.0.1', **headers):
        return self.renderer.handle(Request(method, '/dlna/AVTransport/event', headers, peer=peer))

    def test_the_phone_is_told(self):
        answer = self.subscribe(callback=self.callback, timeout='Second-300')
        self.assertEqual((answer.status, answer.headers['TIMEOUT']), (200, 'Second-300'))
        number, first = self.got.get(timeout=3)
        self.assertEqual(number, '0')
        self.assertIn('NO_MEDIA_PRESENT', first)
        self.load()
        number, text = self.got.get(timeout=3)
        self.assertEqual(number, '1')
        change = next(n.text for n in ET.fromstring(text).iter() if n.tag == 'LastChange')
        values = {n.tag.rsplit('}', 1)[-1]: n.get('val') for n in ET.fromstring(change).iter()}
        self.assertEqual((values['TransportState'], values['AVTransportURIMetaData']), ('STOPPED', DIDL))
        sid = answer.headers['SID']
        self.assertEqual(self.subscribe(sid=sid).status, 200)
        self.assertEqual(self.subscribe('UNSUBSCRIBE', sid=sid).status, 200)
        self.assertEqual(self.subscribe(sid=sid).status, 412)

    def test_only_to_who_asks(self):
        for callback in ('<http://192.168.1.9/x>', '<file:///x>', '', '<http://127.0.0.1@evil/>'):
            self.assertEqual(self.subscribe(callback=callback).status, 412, callback)
        self.assertEqual(self.subscribe(callback=self.callback, peer='192.168.1.5').status, 412)

    def test_not_without_end(self):
        with mock.patch.object(dlna, 'MAX_SUBSCRIPTIONS', 2):
            self.assertEqual([self.subscribe(callback=self.callback).status for _ in range(3)], [200, 200, 412])

    def test_one_stop_is_told_once(self):
        self.play()
        told = mock.Mock()
        self.transport.changed = told
        self.transport.update(dlna.STOPPED, 0, 60)
        self.transport.update(dlna.STOPPED, 0, 0)
        told.assert_called_once_with('AVTransport')


class SmallTest(unittest.TestCase):
    def test_descriptions_are_xml(self):
        ET.fromstring(dlna.device_xml('<TV> & co', 'abc'))
        for service in dlna.SERVICES:
            root = ET.fromstring(dlna.service_xml(service))
            known = {n.text for v in root.iter('{urn:schemas-upnp-org:service-1-0}stateVariable')
                     for n in v if n.tag.endswith('name')}
            used = {n.text for n in root.iter('{urn:schemas-upnp-org:service-1-0}relatedStateVariable')}
            self.assertLessEqual(used, known)

    def test_times(self):
        self.assertEqual(dlna.clock(3725.9), '1:02:05')
        self.assertEqual([dlna.seconds(t) for t in ('1:02:05', '00:00:10.250', '10', '0:99:00', '')],
                         [3725, 10.25, None, None, None])


if __name__ == '__main__':
    unittest.main()
