"""Sending from the phone when something goes wrong: orders in a hurry, a second phone,
clients that go away or never end, networks and programs that fail."""
import socket
import threading
import time
import types
import unittest
from unittest import mock

from PyQt6.QtCore import QEvent, Qt
from PyQt6.QtGui import QKeyEvent
from PyQt6.QtWidgets import QApplication, QWidget

from modules.atv import cast_settings, system_settings as sysset, theme
from modules.cast import dlna, firewall, player, server, ssdp
from modules.cast.server import Response

app = QApplication.instance() or QApplication([])
A, B = 'http://192.168.1.50/a.mp4', 'http://192.168.1.51/b.mp4'


def wait_for(done, seconds=5):
    until = time.monotonic() + seconds
    while not done() and time.monotonic() < until:
        time.sleep(0.01)
    return bool(done())


class TransportTest(unittest.TestCase):
    """What the phone sees is what the TV does."""

    def setUp(self):
        self.orders = []
        self.transport = dlna.Transport(lambda name, value: self.orders.append((name, value)))
        self.transport.set_uri(A, '')
        self.transport.play()
        self.transport.taken()
        self.transport.update(dlna.PLAYING, 5, 60)

    def pause_here(self):
        self.transport.pause()
        self.transport.update(dlna.PAUSED, 5, 60)
        self.orders.clear()

    def test_another_one_over_a_paused_one(self):
        self.pause_here()
        self.transport.set_uri(B, '')
        self.transport.update(dlna.PAUSED, 5, 60)           # the player still has the first
        self.transport.play()
        self.assertEqual([(n, v['url']) for n, v in self.orders], [('load', B)])

    def test_a_paused_one_is_stopped_with_the_next_ready(self):
        self.pause_here()
        self.transport.set_uri(B, '')
        self.transport.stop()
        self.assertEqual(self.orders, [('stop', None)])

    def test_pause_and_play_in_a_hurry(self):
        self.orders.clear()
        self.transport.pause()
        self.transport.play()               # before the player tells it is paused
        self.assertEqual(self.orders, [('pause', True), ('pause', False)])
        self.transport.play()
        self.assertEqual(len(self.orders), 2)

    def test_play_after_the_end_starts_again(self):
        self.transport.pause()
        self.transport.update(dlna.STOPPED)     # it ended before it could pause
        self.transport.play()
        self.assertEqual((self.orders[-1][0], self.orders[-1][1]['url']), ('load', A))

    def test_mute_is_told_at_once(self):
        renderer = dlna.Renderer(types.SimpleNamespace(name='TV', accepting=True), 'abc', self.transport)
        self.addCleanup(renderer.close)
        self.transport.sound(40, False)
        renderer.SetMute({'DesiredMute': '1'})
        self.assertEqual((self.orders[-1], renderer.GetMute({}), self.transport.volume), (('mute', True), (1,), 40))


class FakeMpv(mock.MagicMock):
    """Keeps what the player hangs from its events."""

    def event_callback(self, name):
        def keep(fn):
            self.callbacks[name] = fn
        return keep


class PlayerTest(unittest.TestCase):
    def setUp(self):
        self.parent = QWidget()
        self.parent.resize(1280, 720)
        self.mpv = FakeMpv(callbacks={}, duration=60.0, video_format='h264', media_title='v', playlist=[{'id': 1}],
                           track_list=[])
        for patch in (mock.patch.object(player, 'mpv', mock.Mock(MPV=lambda **_: self.mpv)),
                      mock.patch.object(player, 'Surface', lambda _, parent: QWidget(parent)),
                      mock.patch('builtins.print')):
            patch.start()
            self.addCleanup(patch.stop)
        self.player = player.Player(self.parent, theme.Scale(1280, 720))
        self.failed = mock.Mock()
        self.player.failed.connect(self.failed)
        self.assertTrue(self.player.open(A))
        self.player._tick.stop()

    def event(self, name, **data):
        self.mpv.callbacks[name](mock.Mock(as_dict=lambda: data))
        app.processEvents()

    def ended(self, entry, reason=b'eof'):
        self.event('end-file', reason=reason, playlist_entry_id=entry)

    def jumps(self):
        return [c.args[1] for c in self.mpv.command.call_args_list if c.args[0] == 'seek']

    def test_a_jump_before_it_is_loaded(self):
        self.player.seek(12.0)
        self.assertEqual(self.jumps(), [])
        self.player._read()
        self.assertEqual(self.player.position, 12.0)
        self.event('file-loaded')
        self.assertEqual(self.jumps(), [12.0])
        self.event('file-loaded')           # the next one of a list starts at its beginning
        self.assertEqual(self.jumps(), [12.0])

    def test_a_jump_is_only_for_its_file(self):
        self.player.seek(12.0)
        self.player.open(B)
        self.player._tick.stop()
        self.event('file-loaded')
        self.assertEqual(self.jumps(), [])

    def test_a_jump_while_it_waits_for_the_network(self):
        self.event('file-loaded')
        self.player._seen.update({'time-pos': 5.0, 'paused-for-cache': True})
        self.player._read()
        self.assertEqual(self.player.state, 'loading')
        self.player.seek(30.0)
        self.assertEqual(self.jumps(), [30.0])

    def test_the_remote_does_not_pile_up_jumps(self):
        for _ in range(5):
            self.player.keyPressEvent(QKeyEvent(QEvent.Type.KeyPress, Qt.Key.Key_Right, Qt.KeyboardModifier.NoModifier))
        self.event('file-loaded')
        self.assertEqual(self.jumps(), [])

    def test_a_list_goes_on_to_its_last_one(self):
        self.mpv.playlist = [{'id': 2}, {'id': 3}]
        self.event('file-loaded')
        self.ended(2)
        self.assertNotEqual(self.player.state, 'stopped')
        self.assertFalse(self.player._leave.isActive())
        self.ended(3)
        self.assertEqual(self.player.state, 'stopped')
        self.assertTrue(self.player._leave.isActive())

    def test_a_list_skips_what_cannot_be_played(self):
        self.mpv.playlist = [{'id': 2}, {'id': 3}]
        self.ended(2, b'error')
        self.failed.assert_not_called()
        self.assertEqual(self.player.state, 'loading')
        self.ended(3, b'error')
        self.failed.assert_called_once()

    def test_the_end_of_the_one_before_is_not_of_this_one(self):
        self.mpv.playlist = [{'id': 2}]
        self.ended(1)                       # it ended by itself while this one was being opened
        self.assertEqual(self.player.state, 'loading')
        self.assertFalse(self.player._leave.isActive())

    def test_a_photo_nobody_said_it_was(self):
        self.mpv.track_list = [{'type': 'video', 'selected': True, 'image': True, 'albumart': False}]
        self.event('file-loaded')
        self.player._seen['time-pos'] = 0.0
        self.player._read()
        self.assertEqual((self.player.kind, self.player.playing), ('image', False))

    def test_music_with_a_cover_is_not_a_photo(self):
        self.mpv.track_list = [{'type': 'audio', 'selected': True},
                               {'type': 'video', 'selected': True, 'image': True, 'albumart': True}]
        self.event('file-loaded')
        self.player._seen['time-pos'] = 0.0
        self.player._read()
        self.assertNotEqual(self.player.kind, 'image')


class ServerTest(unittest.TestCase):
    def setUp(self):
        self.asked = []
        self.server = self.make()

    def make(self):
        def handle(request):
            self.asked.append(request.body)
            return Response(200)
        made = server.Server([types.SimpleNamespace(handle=handle)], port=0, address='127.0.0.1')
        made.start()
        self.addCleanup(made.stop)
        return made

    def connect(self, text=b''):
        s = socket.create_connection(('127.0.0.1', self.server.port), 5)
        self.addCleanup(s.close)
        s.sendall(text)
        return s

    POST = b'POST /apps/YouTube HTTP/1.1\r\nHost: 127.0.0.1\r\nContent-Length: 40\r\n\r\npairingCode=ab'

    def test_half_an_order_is_none(self):
        s = self.connect(self.POST)
        s.shutdown(socket.SHUT_WR)          # the phone went away
        self.assertIn(b' 400 ', s.recv(200))
        self.assertEqual(self.asked, [])

    def test_a_client_that_never_ends(self):
        with mock.patch.object(server, 'WHOLE_S', 0.5, create=True):
            s = self.connect(b'GET / HTTP/1.1\r\n')
            closed = threading.Event()

            def drip():
                try:
                    while not closed.is_set():
                        s.sendall(b'a')
                        time.sleep(0.1)
                except OSError:
                    closed.set()
            threading.Thread(target=drip, daemon=True).start()
            self.addCleanup(closed.set)
            self.assertTrue(closed.wait(4))

    def test_nothing_goes_on_after_stopping(self):
        s = self.connect(self.POST)
        self.assertTrue(wait_for(lambda: self.server._clients._value < server.MAX_CLIENTS))
        self.server.stop()
        try:
            s.sendall(b'c' * 26)            # the rest
            s.recv(200)
        except OSError:
            pass
        self.assertTrue(wait_for(lambda: self.server._clients._value == server.MAX_CLIENTS))
        self.assertEqual(self.asked, [])

    def test_starting_does_not_ask_the_network_for_names(self):
        with mock.patch.object(socket, 'getfqdn', side_effect=AssertionError('it may take seconds')):
            self.make()


class AnnouncerTest(unittest.TestCase):
    DEVICE = ssdp.Device('abc', '/dd.xml', ('urn:tv',))

    def setUp(self):
        self.networks = mock.Mock(return_value={'127.0.0.1'})
        for patch in (mock.patch.object(ssdp, 'addresses', self.networks), mock.patch.object(ssdp, 'PORT', 0),
                      mock.patch('builtins.print')):
            patch.start()
            self.addCleanup(patch.stop)

    def start(self):
        try:
            made = ssdp.Announcer([self.DEVICE], 48010)
        except OSError as e:
            self.skipTest(str(e))
        self.addCleanup(lambda: made._thread.is_alive() and made.stop())
        return made

    def test_still_found_after_a_failure_of_the_networks(self):
        self.networks.side_effect = [OSError('no such device'), {'127.0.0.1'}]
        with mock.patch.object(threading, 'excepthook'):
            made = self.start()
            self.assertTrue(wait_for(lambda: made.joined or not made._thread.is_alive()))
        self.networks.side_effect = None
        self.assertTrue(made._thread.is_alive())
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
            s.settimeout(3)
            s.sendto(b'M-SEARCH * HTTP/1.1\r\nMAN: "ssdp:discover"\r\nST: urn:tv\r\n\r\n',
                     ('127.0.0.1', made._sock.getsockname()[1]))
            self.assertIn(b'LOCATION: http://127.0.0.1:48010/dd.xml', s.recv(2048))

    def test_turning_it_off_does_not_stop_the_screen(self):
        made = self.start()
        self.assertTrue(wait_for(lambda: made.joined))
        time.sleep(0.05)                    # it is waiting for searches
        start = time.monotonic()
        made.stop()
        self.assertLess(time.monotonic() - start, 0.2)
        self.assertFalse(made._thread.is_alive())


class SettingsTest(unittest.TestCase):
    def setUp(self):
        self.L = mock.MagicMock(config_data={})
        self.L.cast.error, self.L.cast.active = '', True
        self.L.cast_name.return_value = 'Salón'
        self.L.parental_control.is_enabled = False
        self.jobs = []
        for where in (sysset, cast_settings):
            patch = mock.patch.object(where, '_bg', lambda fn, done=None: self.jobs.append((fn, done)))
            patch.start()
            self.addCleanup(patch.stop)

    def find(self, page, icon):
        return next((i for i in page.items if i.icon == icon), None)

    def test_videos_can_be_turned_off_without_the_player(self):
        with mock.patch.object(player, 'available', return_value=False), \
                mock.patch.object(firewall, 'on', return_value=False):
            self.assertIsNone(self.find(cast_settings.cast_page(self.L), 'photo_library'))
            self.L.config_data['cast_media'] = True
            self.find(cast_settings.cast_page(self.L), 'photo_library').on()
        self.L.set_option.assert_called_once_with('cast_media', False)

    def test_the_firewall_is_not_asked_in_the_screen(self):
        with mock.patch.object(firewall, 'on', return_value=True) as on:
            page = cast_settings.cast_page(self.L)
            on.assert_not_called()          # systemctl may take seconds
            self.assertIsNone(self.find(page, 'security'))
            self.L.panel.is_open, self.L.panel.stack = True, [page]
            self.L.panel.refresh = page.refresh
            fn, done = self.jobs.pop(0)
            done(fn())
            self.assertIsNotNone(self.find(page, 'security'))

    def test_the_password_is_asked_once(self):
        with mock.patch.object(firewall, 'on', return_value=True):
            page = cast_settings.cast_page(self.L)
            self.L.panel.is_open, self.L.panel.stack = True, [page]
            self.L.panel.refresh = page.refresh
            for fn, done in self.jobs[:]:
                done(fn())
            self.jobs.clear()
            item = self.find(page, 'security')
            item.on()
            item.on()
            asked = [done for fn, done in self.jobs if fn is firewall.allow]
            self.assertEqual(len(asked), 1)
            asked[0](False)
            self.jobs.clear()
            item.on()                       # it can be tried again
            self.assertEqual([fn for fn, _ in self.jobs if fn is firewall.allow], [firewall.allow])


if __name__ == '__main__':
    unittest.main()
