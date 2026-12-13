import http.client
import socket
import unittest
from unittest import mock

from modules.cast import server
from modules.cast.server import Response


class Echo:
    def handle(self, request):
        self.last = request
        if request.path == '/boom':
            raise ValueError('boom')
        return Response(200, b'hi') if request.path == '/here' else None


class ServerTest(unittest.TestCase):
    def setUp(self):
        self.echo = Echo()
        self.server = server.Server([self.echo], port=0, address='127.0.0.1')
        self.server.start()
        self.addCleanup(self.server.stop)

    def ask(self, method='GET', path='/here', body=None, **headers):
        c = http.client.HTTPConnection('127.0.0.1', self.server.port, timeout=5)
        self.addCleanup(c.close)
        c.request(method, path, body, {k.replace('_', '-'): v for k, v in headers.items()})
        return c.getresponse().status

    def test_answers(self):
        self.assertEqual(self.ask(), 200)
        self.assertEqual(self.echo.last.base, f'http://127.0.0.1:{self.server.port}')
        self.assertEqual(self.ask('POST', body=b'abc'), 200)
        self.assertEqual(self.echo.last.body, b'abc')
        self.assertEqual(self.ask(path='/none'), 404)
        self.assertEqual(self.ask('PUT'), 501)

    def test_a_failure_is_not_the_end(self):
        with mock.patch('builtins.print'):
            self.assertEqual(self.ask(path='/boom'), 500)
        self.assertEqual(self.ask(), 200)

    def test_not_through_a_domain(self):
        self.assertEqual(self.ask(Host='evil.example:48010'), 403)
        self.assertEqual(self.ask(Host=''), 403)
        self.assertEqual(self.ask(Host='192.168.1.2:48010'), 200)

    def test_not_from_web_pages(self):
        for origin in ('https://evil.example', 'http://192.168.1.9', 'null', 'file://'):
            self.assertEqual(self.ask(Origin=origin), 403, origin)
        for origin in ('https://www.youtube.com', 'package:com.google.android.youtube'):
            self.assertEqual(self.ask(Origin=origin), 200, origin)

    def test_not_from_the_internet(self):
        for address, home in (('192.168.1.5', True), ('10.0.0.1', True), ('172.20.1.1', True), ('169.254.1.1', True),
                              ('8.8.8.8', False), ('172.32.0.1', False), ('::1', False), ('x', False)):
            self.assertIs(server.at_home(address), home, address)
        with mock.patch.object(server, 'at_home', return_value=False):
            self.assertEqual(self.ask(), 403)

    def test_too_much(self):
        self.assertEqual(self.ask('POST', Content_Length=str(server.MAX_BODY + 1)), 413)
        self.assertEqual(self.ask('POST', Content_Length='-1'), 411)
        self.assertEqual(self.ask('POST', Content_Length='x'), 400)

    def test_slow_clients_are_dropped(self):
        with mock.patch.object(server._Handler, 'timeout', 0.2):
            with socket.create_connection(('127.0.0.1', self.server.port), timeout=3) as s:
                s.sendall(b'GET /here HT')
                self.assertEqual(s.recv(10), b'')

    def test_not_too_many_at_once(self):
        open_ones = [socket.create_connection(('127.0.0.1', self.server.port)) for _ in range(server.MAX_CLIENTS)]
        with socket.create_connection(('127.0.0.1', self.server.port), timeout=3) as s:
            self.assertEqual(s.recv(10), b'')
        for s in open_ones:
            s.close()

    def test_the_port_is_free_after_stopping(self):
        other = server.Server([self.echo], port=0)
        other.start()
        self.assertRaises(OSError, server.Server, [], other.port)
        other.stop()
        server.Server([], other.port).server_close()


if __name__ == '__main__':
    unittest.main()
